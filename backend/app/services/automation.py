"""Acquisizioni indipendenti dal browser, con ricevute e recupero delle scadenze.

Il coordinatore non fa rete. Un solo esecutore ricalcola la prossima attività
tra ogni download: niente coda obsoleta dopo pause o cambi di configurazione.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from threading import Event, RLock, Thread
from zoneinfo import ZoneInfo

from app.core.diagnostics import collection, diagnostic_scope, diagnostics, operation_id
from app.db import automation as store
from app.db.cache import get_earliest_price_date
from app.db.connection import get_connection
from app.db.instrument_cards import get_instrument_card
from app.schemas.automation import AutomationPolicy
from app.schemas.instrument_card import HoldingRefreshRequest
from app.services import fx
from app.services.acquisition_lock import card_lock
from app.services.automation_day import (
    MAX_MARKETS,
    day_bounds,
    day_view,
    regular_hours,
    summary,
)
from app.services.backups import AutomaticBackup, BackupService, automatic_settings
from app.services.crypto import schedule as crypto_schedule
from app.services.current_quotes import refresh_quote
from app.services.download_activity import automatic, download_activity
from app.services.holding_retention import prune_holdings
from app.services.holding_snapshots import HoldingSnapshotService
from app.services.holdings_policy import download_block
from app.services.instrument_cards import InstrumentCardService
from app.services.market_calendar import (
    calendar,
    calendar_names,
    daily_cutoff,
    daily_due,
    expected_session,
    holdings_due,
    next_history,
    next_quote,
    quote_slot,
    resolve_calendar,
)
from app.services.presence import Presence
from app.services.presence import presence as user_presence
from app.services.price_freshness import expected_price_session
from app.services.price_validation import aggregate_details, validation_details
from app.services.provider_contract import provider_error_code


def utcnow() -> datetime:
    return datetime.now(UTC)


def task(target, key, label, cycle, due_key, *, expected=None, calendar=None):
    return {
        "target": target,
        "key": key,
        "label": label,
        "cycle": cycle,
        "due_key": due_key,
        "expected": expected,
        "calendar": calendar,
    }


#: Gli strumenti con una quotazione durante la seduta (vedi price_routing.quote_route).
QUOTED_KINDS = {"stock", "etf", "certificate"}

#: Una chiusura non ancora pubblicata si ritenta prima del giro successivo.
RETRIED_TARGETS = {"history", "fx", *crypto_schedule.TARGETS}

#: L'ordine fra le voci dovute insieme.
_ORDER = {
    "quotes": 0,
    "history": 1,
    "fx": 2,
    crypto_schedule.PRICES: 3,
    crypto_schedule.BALANCES: 4,
    "holdings": 5,
}


def quote_cycle(
    listing: str,
    now: datetime,
    policy: AutomationPolicy,
    arrival: datetime | None,
    previous: dict,
) -> str | None:
    """Lo slot di quotazione dovuto adesso, contato dall'arrivo dell'utente.

    Il primo slot è l'arrivo stesso e vale anche a borsa chiusa: chi apre l'app
    la sera vede l'ultimo prezzo. I successivi, uno ogni intervallo, solo a
    borsa aperta. Senza nessuno collegato non si legge niente.
    """
    if arrival is None:
        return None
    arrival = arrival.replace(microsecond=0)
    interval = timedelta(minutes=policy.quote_interval_minutes)
    step = (now - arrival) // interval
    if step == 0:
        # Chi chiude e riapre la pagina non rilegge un prezzo appena letto.
        last = previous.get("last_success_at")
        if last and now - datetime.fromisoformat(last) < interval:
            return None
    elif quote_slot(listing, now, policy) is None:
        return None
    return (arrival + step * interval).astimezone(UTC).isoformat()


def next_quote_after_arrival(
    listing: str, now: datetime, policy: AutomationPolicy, arrival: datetime
) -> datetime | None:
    """Il prossimo slot dopo l'arrivo; a borsa chiusa, l'apertura successiva."""
    interval = timedelta(minutes=policy.quote_interval_minutes)
    following = (
        arrival.replace(microsecond=0) + ((now - arrival) // interval + 1) * interval
    )
    if quote_slot(listing, following, policy) is not None:
        return following
    return next_quote(listing, now, policy)


def due_tasks(
    policy: AutomationPolicy,
    now: datetime,
    cards: list[dict],
    states: dict,
    arrival: datetime | None = None,
    *,
    crypto: bool = False,
) -> list[dict]:
    """Le attività dovute; arrival è l'arrivo di chi è collegato, se c'è.

    `crypto` aggiunge le voci delle cripto (le chiede il coordinatore; i test
    delle schede ne fanno a meno, perché leggono il database).
    """
    if not policy.enabled:
        return []
    cutoff = daily_cutoff(now, policy)
    day_key = cutoff.date().isoformat()
    retry = timedelta(minutes=policy.history_retry_minutes)
    result = []
    expected_days = []
    default_calendar_error = None
    try:
        expected_days.append(expected_session(policy.default_calendar, cutoff))
    except (ValueError, KeyError) as exc:
        default_calendar_error = str(exc)

    def add(item):
        previous = states.get((item["target"], item["key"]), {})
        if (previous.get("completed_cycle") or "") >= item["cycle"]:
            return
        last_key = previous.get("last_due_key") or ""
        if (
            item["target"] in RETRIED_TARGETS
            and previous.get("status") == "pending"
            and last_key.startswith(item["due_key"])
            and previous.get("last_attempt_at")
        ):
            # Uno slot di ritentativo nuovo per ogni intervallo dopo il giro;
            # nello stesso intervallo la chiave resta quella già tentata. Le
            # cripto contano dal loro giro, non da quello dello storico.
            attempted = datetime.fromisoformat(previous["last_attempt_at"])
            start = item.get("retry_from") or cutoff
            slot = (now - start) // retry
            if slot > (attempted - start) // retry:
                item["due_key"] = f"{item['due_key']}:retry{slot}"
        if (
            previous.get("last_due_key") == item["due_key"]
            and previous.get("status") != "interrupted"
        ):
            return
        result.append(item)

    for card in cards:
        key, label = str(card["id"]), str(card.get("name") or card["id"])
        kind = card.get("instrument_type")
        try:
            listing = resolve_calendar(card, policy)
            expected = expected_session(listing.name, cutoff)
            expected_days.append(expected)
            maturity = card.get("maturity_date")
            matured = bool(
                maturity
                and str(maturity)
                <= now.astimezone(ZoneInfo(policy.timezone)).date().isoformat()
            )
            if policy.quotes_enabled and kind in QUOTED_KINDS and not matured:
                quote_listing = resolve_calendar(card, policy, quotes=True)
                slot = quote_cycle(
                    quote_listing.name,
                    now,
                    policy,
                    arrival,
                    states.get(("quotes", key), {}),
                )
                if slot:
                    add(
                        task(
                            "quotes",
                            key,
                            label,
                            slot,
                            slot,
                            calendar=quote_listing.name,
                        )
                    )
            if policy.history_enabled:
                # Dopo scadenza basta completare la serie fino al rimborso; non
                # aspettare per sempre una chiusura successiva alla vita del titolo.
                end = (
                    min(expected, date.fromisoformat(str(maturity)))
                    if maturity
                    else expected
                )
                if maturity and end == date.fromisoformat(str(maturity)):
                    end = (
                        calendar(listing.name, end.year)
                        .date_to_session(end.isoformat(), direction="previous")
                        .date()
                    )
                cycle = end.isoformat()
                add(
                    task(
                        "history",
                        key,
                        label,
                        cycle,
                        f"{cycle}:{day_key}",
                        expected=cycle,
                        calendar=listing.name,
                    )
                )
            if (
                policy.holdings_enabled
                and kind in {"etf", "fund"}
                and not matured
                and not download_block(card)
            ):
                cycle = holdings_due(listing.name, cutoff, policy)
                if cycle:
                    add(
                        task(
                            "holdings",
                            key,
                            label,
                            cycle.isoformat(),
                            f"{cycle}:{day_key}",
                            calendar=listing.name,
                        )
                    )
        except (ValueError, KeyError) as exc:
            for target, enabled in (
                ("history", policy.history_enabled),
                (
                    "quotes",
                    policy.quotes_enabled
                    and kind in QUOTED_KINDS
                    and arrival is not None,
                ),
                (
                    "holdings",
                    policy.holdings_enabled
                    and kind in {"etf", "fund"}
                    and not download_block(card),
                ),
            ):
                if enabled:
                    item = task(
                        target, key, label, day_key, f"calendar-error:{day_key}"
                    )
                    item["planning_error"] = f"Calendario non utilizzabile: {exc}"
                    add(item)
    if policy.fx_enabled:
        expected = max(expected_days).isoformat() if expected_days else day_key
        for currency in store.currencies():
            item = task(
                "fx",
                currency,
                f"Cambio {currency}/EUR",
                expected,
                f"{expected}:{day_key}",
                expected=expected,
            )
            if not expected_days:
                item["planning_error"] = (
                    f"Calendario non utilizzabile: {default_calendar_error}"
                )
            add(item)
    if crypto:
        for item in crypto_schedule.tasks(policy, now, task):
            add(item)
    return sorted(result, key=lambda item: _ORDER[item["target"]])


def _history(item: dict) -> dict:
    card = get_instrument_card(item["key"])
    if card is None:
        return {"status": "skipped", "message": "Scheda eliminata."}
    maturity = card.get("maturity_date")
    if (
        card.get("instrument_type") not in {"bond", "certificate"}
        and maturity
        and maturity <= date.today().isoformat()
    ):
        return {
            "status": "skipped",
            "message": "Strumento scaduto: acquisizione non disponibile.",
        }
    expected = date.fromisoformat(item["expected"])
    service = InstrumentCardService()
    service.complete_bond_terms(card)
    with expected_price_session(expected):
        response = service.refresh_prices(item["key"], end_date=expected)
    rows = [row.model_dump(mode="json") for row in response.results]
    if any(row["status"] == "error" for row in rows):
        return {
            "status": "error",
            "error_code": next(
                (
                    row.get("error_code")
                    for row in rows
                    if row["status"] == "error" and row.get("error_code")
                ),
                "operation_error",
            ),
            "validation": aggregate_details(rows),
            "provider": getattr(response, "provider", None),
            "message": " ".join(
                row.get("message") or "Acquisizione fallita."
                for row in rows
                if row["status"] == "error"
            ),
            "results": rows,
        }
    latest = max((row.get("last_date") or "" for row in rows), default="")
    if latest < item["expected"]:
        return {
            "status": "pending",
            "message": f"Chiusura del {item['expected']} non ancora disponibile; nuovo tentativo più tardi.",
            "results": rows,
        }
    status = (
        "updated"
        if any(row["status"] == "updated" for row in rows)
        else "skipped"
        if rows and all(row["status"] == "skipped" for row in rows)
        else "unchanged"
    )
    return {
        "status": status,
        "provider": getattr(response, "provider", None),
        "message": f"Storico disponibile fino al {latest}.",
        "results": rows,
    }


def _holdings(item: dict, policy: AutomationPolicy, now: datetime) -> dict:
    snapshot = HoldingSnapshotService().refresh(
        item["key"],
        HoldingRefreshRequest(source_type="morningstar"),
        automatic=True,
        reference_date=now.astimezone(ZoneInfo(policy.timezone)).date(),
    )
    if not snapshot.rows_count or snapshot.status == "error":
        return {
            "status": "error",
            "message": "Il provider non ha restituito una composizione utilizzabile.",
            "error_code": "empty_data",
            "provider": "morningstar",
        }
    removed = prune_holdings(
        item["key"], policy.retention, now.astimezone(ZoneInfo(policy.timezone)).date()
    )
    return {
        "status": "unchanged" if snapshot.unchanged else "updated",
        "message": "Composizione invariata."
        if snapshot.unchanged
        else "Nuova composizione acquisita.",
        "snapshot_id": snapshot.id,
        "as_of": snapshot.as_of,
        "rows": snapshot.rows_count,
        "provider": "morningstar",
        "removed_snapshots": removed,
    }


def _fx(item: dict) -> dict:
    with get_connection() as db:
        earliest = db.execute(
            "SELECT MIN(trade_date) FROM portfolio_transactions"
        ).fetchone()[0]
    starts = [value for value in (earliest, get_earliest_price_date()) if value]
    expected = date.fromisoformat(item["expected"])
    with expected_price_session(expected):
        rows = fx.refresh_rates(
            [item["key"]],
            start_date=date.fromisoformat(min(starts)) if starts else None,
            end_date=expected,
        )
    if any(row.get("status") == "error" for row in rows):
        return {
            "status": "error",
            "message": "Acquisizione del cambio non riuscita.",
            "results": rows,
        }
    current = fx.get_rate(item["key"])
    if not current or current.get("rate_date", "") < item["expected"]:
        return {
            "status": "pending",
            "message": "Cambio della seduta attesa non ancora disponibile.",
            "results": rows,
        }
    return {
        "status": "updated"
        if any(row.get("status") == "updated" for row in rows)
        else "unchanged",
        "message": "Cambio aggiornato.",
        "results": rows,
    }


def acquire(item: dict, policy: AutomationPolicy, now: datetime) -> dict:
    if item.get("planning_error"):
        return {
            "status": "error",
            "message": item["planning_error"],
            "error_code": "calendar_error",
        }
    if item["target"] == "history":
        return _history(item)
    if item["target"] == "holdings":
        return _holdings(item, policy, now)
    if item["target"] == "fx":
        return _fx(item)
    if item["target"] in crypto_schedule.TARGETS:
        return crypto_schedule.run(item)
    card = get_instrument_card(item["key"])
    if card is None:
        return {"status": "skipped", "message": "Scheda eliminata."}
    outcome = refresh_quote(item["key"], card)
    return {
        "status": outcome.status,
        "message": outcome.message,
        "price": outcome.price,
        "validation": outcome.validation,
        "error_code": outcome.error_code,
        "provider": outcome.route.provider if outcome.route else None,
    }


#: Il backup automatico ha una sola voce nello stato e nel registro.
BACKUP_KEY = ("backup", "database")


def backup_due_at(now: datetime, policy: AutomationPolicy, settings: AutomaticBackup):
    """L'ultimo appuntamento del backup già arrivato, nel fuso delle Automazioni."""
    zone = ZoneInfo(policy.timezone)
    local = now.astimezone(zone)
    at = time.fromisoformat(settings.time)
    due = datetime.combine(local.date(), at, zone)
    if due > local:
        due = datetime.combine(local.date() - timedelta(days=1), at, zone)
    return due


def backup_task(
    now: datetime, policy: AutomationPolicy, settings: AutomaticBackup, state: dict
) -> dict | None:
    """Il backup dovuto adesso, uno al giorno; un errore aspetta il giorno dopo.

    Indipendente dall'interruttore degli aggiornamenti: è un'altra cosa, con il
    suo. Un giro perso a server spento si recupera, ma non quelli di prima
    dell'accensione.
    """
    if not settings.enabled:
        return None
    due = backup_due_at(now, policy, settings)
    if settings.enabled_at and due < datetime.fromisoformat(settings.enabled_at):
        return None
    cycle = due.date().isoformat()
    if (state.get("completed_cycle") or "") >= cycle:
        return None
    if state.get("last_due_key") == cycle and state.get("status") != "interrupted":
        return None
    return task("backup", "database", "Backup del database", cycle, cycle)


def backup_next_at(
    now: datetime, policy: AutomationPolicy, settings: AutomaticBackup, state: dict
) -> datetime | None:
    if not settings.enabled:
        return None
    if backup_task(now, policy, settings, state):
        return now
    return backup_due_at(now, policy, settings) + timedelta(days=1)


def create_backup():
    return BackupService().create()


class AutomationManager:
    def __init__(
        self,
        *,
        clock=utcnow,
        downloader=acquire,
        presence: Presence = user_presence,
        backup=create_backup,
    ):
        self.clock = clock
        self.downloader = downloader
        self.presence = presence
        self.backup = backup
        self.config_lock = RLock()
        self.stop = Event()
        self.work = Event()
        self.threads: list[Thread] = []

    def startup(self):
        if self.threads:
            return
        store.recover_interrupted()
        self.stop.clear()
        self.work.set()
        self.threads = [
            Thread(target=self._coordinate, name="automation-clock", daemon=True),
            Thread(target=self._execute, name="automation-download", daemon=True),
        ]
        for thread in self.threads:
            thread.start()

    def shutdown(self):
        self.stop.set()
        self.work.set()
        for thread in self.threads:
            thread.join(timeout=5)
        # Un download già partito può completarsi. Non avviare un secondo
        # esecutore finché quello precedente non è terminato.
        self.threads = [thread for thread in self.threads if thread.is_alive()]

    def save(self, policy: AutomationPolicy):
        with self.config_lock:
            store.save_policy(policy)
        self.work.set()

    def wake(self):
        self.work.set()

    def _coordinate(self):
        while not self.stop.wait(30):
            self.work.set()

    def _execute(self):
        while not self.stop.is_set():
            self.work.wait()
            self.work.clear()
            try:
                self.run_backup()
                while not self.stop.is_set() and self.run_one():
                    pass
            except Exception as exc:  # noqa: BLE001 - il ciclo dell'automazione non deve fermarsi
                diagnostics.emit("automation.loop_failed", level="ERROR", exc=exc)

    def run_backup(self) -> bool:
        """Il backup del giorno, se è ora; True se è partito."""
        if self.stop.is_set():
            return False
        now = self.clock()
        item = backup_task(
            now,
            store.get_policy(),
            automatic_settings(),
            store.states().get(BACKUP_KEY, {}),
        )
        if item is None:
            return False
        run_id = store.claim(item, now)
        if run_id is None:
            return False
        token = operation_id.set(run_id)
        try:
            with diagnostic_scope(
                activity="backup",
                target="backup",
                entity_type="database",
                entity_id="database",
            ):
                try:
                    backup = self.backup()
                    result = {
                        "status": "updated",
                        "message": f"Backup scritto in {backup.directory}.",
                        "filename": backup.filename,
                        "directory": backup.directory,
                        "size_bytes": backup.size_bytes,
                    }
                except Exception as exc:  # noqa: BLE001 - un backup fallito va in Diagnostica
                    # Finisce fra i problemi della Diagnostica e nel "Da fare".
                    diagnostics.emit(
                        "automation.backup_failed",
                        level="ERROR",
                        exc=exc,
                        error_code="backup_failed",
                        status="error",
                    )
                    result = {
                        "status": "error",
                        "message": str(exc),
                        "error_code": "backup_failed",
                    }
                store.finish(run_id, item, result, self.clock())
        finally:
            operation_id.reset(token)
        return True

    def run_one(self) -> bool:
        policy = store.get_policy()
        if not policy.enabled or self.stop.is_set():
            download_activity.set_pending(0)
            return False
        now = self.clock()
        candidates = due_tasks(
            policy,
            now,
            store.cards(),
            store.states(),
            self.presence.arrived_at(now),
            crypto=True,
        )
        # Per la fascia "Scarico …": quante voci restano dopo quella che parte.
        download_activity.set_pending(len(candidates) - 1)
        if not candidates:
            return False
        item = candidates[0]
        with card_lock(_lock_key(item)):
            with self.config_lock:
                if self.stop.is_set():
                    return False
                policy = store.get_policy()
                now = self.clock()
                # Una richiesta manuale può aver occupato il lock; ricontrollare
                # fascia, impostazioni e scadenza prima di iniziare la rete.
                current = due_tasks(
                    policy,
                    now,
                    store.cards(),
                    store.states(),
                    self.presence.arrived_at(now),
                    crypto=True,
                )
                if item not in current:
                    return bool(current)
                run_id = store.claim(item, now)
                if run_id is None:
                    return False
            token = operation_id.set(run_id)
            try:
                with (
                    automatic(),
                    diagnostic_scope(
                        activity=item["target"],
                        target=item["target"],
                        entity_type=_entity_type(item),
                        entity_id=item["key"],
                        card_id=item["key"] if _entity_type(item) == "card" else None,
                    ),
                ):
                    try:
                        result = self.downloader(item, policy, now)
                    except Exception as exc:  # noqa: BLE001 - un elemento fallito non ferma gli altri
                        diagnostics.emit(
                            "automation.item_failed", level="ERROR", exc=exc
                        )
                        result = {
                            "status": "error",
                            "message": str(exc),
                            "error_code": provider_error_code(exc),
                            "validation": validation_details(exc),
                        }
                    failure = (collection.get() or {}).get("last_failure", {})
                    if result["status"] == "error":
                        result.setdefault(
                            "error_code", failure.get("error_code") or "operation_error"
                        )
                    store.finish(run_id, item, result, self.clock())
                    diagnostics.emit(
                        "automation.item_completed",
                        level="ERROR" if result["status"] == "error" else "INFO",
                        provider=result.get("provider") or failure.get("provider"),
                        error_code=result.get("error_code"),
                        validation=result.get("validation")
                        or {"issues": failure.get("validation_issues", [])},
                        status=result["status"],
                        removed_snapshots=result.get("removed_snapshots", 0),
                    )
            finally:
                operation_id.reset(token)
        return True


automation = AutomationManager()


def _entity_type(item: dict) -> str:
    if item["target"] == "fx":
        return "currency"
    if item["target"] in crypto_schedule.TARGETS:
        return "crypto"
    return "card"


def _lock_key(item: dict) -> str:
    """Una scheda alla volta; cambi e cripto hanno un lucchetto loro."""
    kind = _entity_type(item)
    return item["key"] if kind == "card" else f"__{kind}__"


def _history_retry_at(
    next_at, key, listing, now, policy, states, cutoff, ready
) -> datetime:
    """Il prossimo storico anticipato se c'e' da riprovare, o adesso se e' dovuto."""
    state = states.get(("history", key), {})
    if state.get("status") == "pending" and state.get("last_attempt_at"):
        next_at = min(
            next_at,
            datetime.fromisoformat(state["last_attempt_at"])
            + timedelta(minutes=policy.history_retry_minutes),
        )
    elif state.get("status") in {"error", "interrupted"}:
        next_at = min(
            next_at,
            daily_due(listing.name, cutoff.date() + timedelta(days=1), policy),
        )
    return now if ("history", key) in ready else next_at


def _next_holdings_at(key, listing, now, policy, states, cutoff) -> str | None:
    """Il prossimo ciclo dei sottostanti non ancora completato, nelle due settimane."""
    previous_cycle = states.get(("holdings", key), {}).get("completed_cycle") or ""
    for offset in range(15):
        future = daily_due(listing.name, cutoff.date() + timedelta(days=offset), policy)
        cycle = holdings_due(listing.name, future, policy)
        if not cycle or cycle.isoformat() <= previous_cycle:
            continue
        last = states.get(("holdings", key), {})
        if future <= now and last.get("last_due_key") == f"{cycle}:{future.date()}":
            continue
        return max(future, now).isoformat()
    return None


def _card_schedule(card, now, policy, states, cutoff, arrival, ready) -> dict:
    """Calendari e prossimi aggiornamenti di una scheda, come li mostra la pagina."""
    listing = resolve_calendar(card, policy)
    quotes = resolve_calendar(card, policy, quotes=True)
    key = str(card["id"])
    kind = card.get("instrument_type")
    calendar_error = None
    next_at = quote_at = next_holdings = None
    try:
        next_at = next_history(listing.name, now, policy)
        next_at = _history_retry_at(
            next_at, key, listing, now, policy, states, cutoff, ready
        )
        maturity = card.get("maturity_date")
        matured = bool(
            maturity
            and maturity <= now.astimezone(ZoneInfo(policy.timezone)).date().isoformat()
        )
        if (
            policy.enabled
            and policy.quotes_enabled
            and kind in QUOTED_KINDS
            and not matured
            and arrival is not None
        ):
            quote_at = (
                now
                if ("quotes", key) in ready
                else next_quote_after_arrival(quotes.name, now, policy, arrival)
            )
        if (
            policy.holdings_enabled
            and not download_block(card)
            and kind in {"etf", "fund"}
            and not matured
        ):
            next_holdings = _next_holdings_at(key, listing, now, policy, states, cutoff)
    except (ValueError, KeyError) as exc:
        calendar_error = f"Calendario non utilizzabile: {exc}"
    return {
        "card_id": key,
        "name": card.get("name"),
        "instrument_type": kind,
        "holdings_download_policy": card.get("holdings_download_policy", "enabled"),
        "history_calendar": listing.name,
        "quote_calendar": quotes.name,
        "fallback": listing.fallback or (kind in QUOTED_KINDS and quotes.fallback),
        "calendar_error": calendar_error,
        "next_history_at": next_at.isoformat()
        if policy.enabled and policy.history_enabled and next_at
        else None,
        "next_quote_at": quote_at.isoformat() if quote_at else None,
        "next_holdings_at": next_holdings if policy.enabled else None,
        "activities": [
            state for (_target, item_key), state in states.items() if item_key == key
        ],
    }


def overview(now: datetime | None = None) -> dict:
    now = now or utcnow()
    policy = store.get_policy()
    cards = store.cards()
    states = store.states()
    cutoff = daily_cutoff(now, policy)
    arrival = user_presence.arrived_at(now)
    crypto_users = crypto_schedule.users()
    pending = due_tasks(policy, now, cards, states, arrival, crypto=True)
    ready = {(item["target"], item["key"]) for item in pending}
    resolved = [
        _card_schedule(card, now, policy, states, cutoff, arrival, ready)
        for card in cards
    ]
    used = Counter(
        name
        for item in resolved
        for name in {item["history_calendar"], item["quote_calendar"]}
    )
    markets = [name for name, _count in used.most_common(MAX_MARKETS)]
    if not markets:
        markets = [policy.default_calendar]
    start, _end = day_bounds(now, policy)
    quote_times = [item["next_quote_at"] for item in resolved if item["next_quote_at"]]
    return {
        "policy": policy.model_dump(),
        "users_present": arrival is not None,
        "day": day_view(
            now, policy, markets, states, user_presence.periods(start, now)
        ),
        "summary": summary(
            states,
            cards,
            store.currencies(),
            [str(user["id"]) for user in crypto_users],
        ),
        "market_hours": regular_hours(
            sorted({*used, *policy.market_windows, policy.default_calendar}), now
        ),
        "next_quote_at": min(quote_times) if quote_times else None,
        "backup": backup_overview(now, policy, states),
        "crypto": crypto_overview(now, policy, states, crypto_users),
        "calendars": calendar_names(),
        "cards": resolved,
        "pending_count": len(pending),
        "running_count": sum(
            state["status"] == "running"
            for key, state in states.items()
            if key != BACKUP_KEY
        ),
        "fx": [state for (target, _key), state in states.items() if target == "fx"],
    }


def backup_overview(now: datetime, policy: AutomationPolicy, states: dict) -> dict:
    settings = automatic_settings()
    state = states.get(BACKUP_KEY, {})
    next_at = backup_next_at(now, policy, settings, state)
    return {
        "enabled": settings.enabled,
        "time": settings.time,
        "timezone": policy.timezone,
        "next_at": next_at.isoformat() if next_at else None,
        "last_at": state.get("last_attempt_at"),
        "last_status": state.get("status"),
        "last_message": state.get("message"),
    }


def crypto_overview(
    now: datetime, policy: AutomationPolicy, states: dict, users: list[dict]
) -> dict | None:
    """Il giro delle cripto per la pagina: nessuno se nessuno usa la sezione."""
    if not users:
        return None
    on = policy.enabled and (
        policy.crypto_prices_enabled or policy.crypto_balances_enabled
    )
    keys = {str(user["id"]) for user in users}
    return {
        "users": len(users),
        "time": policy.crypto_time,
        "next_at": crypto_schedule.next_at(now, policy).isoformat() if on else None,
        "prices": states.get((crypto_schedule.PRICES, crypto_schedule.PRICES_KEY)),
        "balances": [
            state
            for (target, key), state in states.items()
            if target == crypto_schedule.BALANCES and key in keys
        ],
    }
