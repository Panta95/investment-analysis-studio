"""Un aggiornamento solo, che lavora su un insieme di schede.

Prima ogni pagina ricomponeva il proprio: il portafoglio ciclava le sue
posizioni, l'analisi ciclava gli strumenti *e poi* i portafogli chiamando lo
stesso endpoint una volta per ciascuno, e Patrimonio e Gruppi non avevano
niente. Tre implementazioni della stessa idea, con tre risultati diversi da
leggere e uno stesso ETF scaricato una volta per ogni portafoglio che lo
contiene.

Qui l'unita' di lavoro non e' il portafoglio: e' la **scheda**. Un portafoglio,
un gruppo, il patrimonio intero e una selezione di analisi sono tutti modi di
dire *quali schede*, e una volta risolti in un insieme la deduplica e' gratis.

Il risultato non e' una risposta sola alla fine: e' un flusso. Un portafoglio da
dodici ETF puo' richiedere minuti, e un'attesa muta di quella durata e'
indistinguibile da una app bloccata. Il generatore emette un evento per scheda
mentre lavora, e chi guarda vede a che punto e'.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from app.core.diagnostics import diagnostics, traced
from app.db.cache import get_earliest_price_date
from app.db.instrument_cards import get_instrument_card
from app.db.portfolio_groups import get_group, get_group_member_ids
from app.db.portfolios import get_portfolio, list_portfolios
from app.db.transactions import get_earliest_trade_date
from app.schemas.market import PriceRefreshRequest
from app.schemas.refresh import RefreshItem, RefreshScope, RefreshSummary
from app.services import fx
from app.services.current_quotes import refresh_quote
from app.services.download_activity import download_activity
from app.services.errors import MarketDataError, NotFoundError, ServiceError
from app.services.holding_snapshots import refresh_holdings
from app.services.instrument_cards import InstrumentCardService
from app.services.market_data import AnalysisService
from app.services.price_validation import aggregate_details, validation_details
from app.services.provider_contract import provider_error_code

#: Cosa si puo' chiedere di aggiornare. 'history' e' la serie storica, 'quotes'
#: il prezzo di adesso, 'fx' i tassi delle valute in uso, 'holdings' il
#: sottostante dei fondi. Sono separati perche' costano cose diverse e perche'
#: non tutte le pagine li vogliono tutti.
Target = Literal["history", "quotes", "fx", "holdings"]

DEFAULT_TARGETS: frozenset[str] = frozenset({"history", "quotes", "fx"})

#: I bersagli che riguardano una scheda. Gli altri ('fx') lavorano sull'insieme
#: delle valute, non sulle singole voci, e non hanno bisogno che le schede
#: vengano nemmeno risolte.
_CARD_TARGETS: frozenset[str] = frozenset({"history", "quotes", "holdings"})

#: Il nome della riga dei cambi. In una costante perche' lo dicono in due punti
#: -- l'elenco annunciato all'inizio e la riga di esito -- e due nomi diversi
#: per la stessa riga si vedrebbero: il banner ne nominerebbe uno e la tabella
#: l'altro.
_FX_LABEL = "Cambi"


@dataclass
class _Tally:
    """Il conto di come e' andata, riga per riga, mentre va."""

    updated: int = 0
    skipped: int = 0
    unchanged: int = 0
    errors: int = 0
    messages: list[str] = field(default_factory=list)

    def add(self, item: RefreshItem) -> None:
        if item.status == "updated":
            self.updated += 1
        elif item.status == "skipped":
            self.skipped += 1
        elif item.status == "error":
            self.errors += 1
            if item.message:
                self.messages.append(f"{item.label}: {item.message}")
        else:
            self.unchanged += 1


def resolve_cards(scope: RefreshScope, user_id: str) -> list[tuple[str, str]]:
    """Le schede da aggiornare, dedotte da cio' che l'utente sta guardando.

    Restituisce coppie (card_id, nome) senza ripetizioni e nell'ordine in cui
    sono state incontrate: lo stesso ETF presente in tre portafogli si scarica
    una volta sola, ed e' il motivo per cui questa funzione lavora su un insieme
    invece che su un portafoglio alla volta.

    Ogni portafoglio e ogni gruppo passano dal proprio proprietario: uno scope
    che nomina roba di un altro utente non trova niente, e non e' un caso
    speciale da gestire ma la conseguenza di come si leggono.
    """
    seen: dict[str, str] = {}

    def add_portfolio(portfolio_id: str) -> None:
        portfolio = get_portfolio(portfolio_id, user_id=user_id)
        if portfolio is None:
            return
        for position in portfolio.get("positions") or []:
            card_id = str(position["card_id"])
            seen.setdefault(card_id, str(position.get("card_name") or card_id))

    portfolio_ids = list(scope.portfolio_ids)
    if scope.wealth:
        # Il patrimonio e' "tutti i miei portafogli reali": non c'e' un elenco
        # da tenere allineato, c'e' una domanda da fare al database. Reali e
        # basta, come la vista che il pulsante accompagna: un modello non entra
        # nel patrimonio, e scaricarne i prezzi da qui sarebbe lavoro che
        # nessuno ha chiesto.
        portfolio_ids.extend(
            str(row["id"])
            for row in list_portfolios(user_id, kind="real")
            if row.get("id")
        )
    for group_id in scope.group_ids:
        if get_group(group_id, user_id=user_id) is None:
            continue
        portfolio_ids.extend(get_group_member_ids(group_id))

    for portfolio_id in portfolio_ids:
        add_portfolio(portfolio_id)

    for card_id in scope.card_ids:
        card = get_instrument_card(card_id)
        if card is not None:
            seen.setdefault(card_id, str(card.get("name") or card_id))

    return list(seen.items())


def refresh(
    scope: RefreshScope,
    *,
    user_id: str,
    targets: frozenset[str] = DEFAULT_TARGETS,
    force: bool = False,
) -> Iterator[dict[str, Any]]:
    """Aggiorna cio' che lo scope descrive, raccontandolo mentre lo fa.

    Emette dizionari gia' pronti da serializzare, uno per riga: 'start' con
    quante voci ci sono da fare e come si chiamano, un 'item' per ognuna appena
    e' finita, e 'done' con l'elenco completo e il riepilogo. Chi legge puo'
    fermarsi al 'done' e comportarsi come se fosse una risposta normale.

    I nomi viaggiano nel 'start' e non solo negli 'item' perche' servono *prima*
    che il lavoro sia fatto: un 'item' arriva quando la sua voce e' finita,
    quindi chi disegna l'attesa, avendo solo quelli, puo' nominare al massimo la
    riga precedente -- e per la prima non ha niente da dire. L'elenco qui e'
    gia' pronto: risolverlo e' la prima cosa che si fa.
    """
    # Una scheda entra nell'elenco solo se c'e' qualcosa da farle: chiedendo i
    # soli cambi, prima, ogni posizione produceva lo stesso una riga "nessuna
    # novita'" senza che nessuno le avesse chiesto niente -- e il conteggio
    # annunciato prometteva dodici voci per un lavoro solo.
    started = time.monotonic()
    cards = resolve_cards(scope, user_id) if targets & _CARD_TARGETS else []
    # I simboli sciolti hanno solo la serie storica: senza quella non c'e'
    # niente da chiedere loro.
    loose = list(scope.symbols) if "history" in targets else []

    labels = [name for _, name in cards]
    labels += [str(symbol.symbol) for symbol in loose]
    if "fx" in targets:
        labels.append(_FX_LABEL)

    yield {"event": "start", "total": len(labels), "labels": labels}

    # Il lotto resta aperto mentre si raccontano le voci: la fascia "Scarico …"
    # ne legge il "2 di 5", anche da un'altra scheda del browser.
    with download_activity.batch(len(labels)) as step:
        tally = _Tally()
        items: list[RefreshItem] = []
        index = 0

        for card_id, card_name in cards:
            index += 1
            item = _refresh_card(card_id, card_name, targets=targets, force=force)
            items.append(item)
            tally.add(item)
            step()
            yield {"event": "item", "index": index, **item.model_dump()}

        for symbol in loose:
            index += 1
            item = _refresh_loose_symbol(symbol, force=force)
            items.append(item)
            tally.add(item)
            step()
            yield {"event": "item", "index": index, **item.model_dump()}

        if "fx" in targets:
            index += 1
            item = _refresh_fx(user_id, force=force)
            items.append(item)
            tally.add(item)
            step()
            yield {"event": "item", "index": index, **item.model_dump()}

    diagnostics.emit(
        "refresh.completed",
        total=len(items),
        errors=sum(item.error_count for item in items),
        updated=tally.updated,
        skipped=tally.skipped,
        unchanged=tally.unchanged,
        duration_ms=round((time.monotonic() - started) * 1000),
    )
    yield {
        "event": "done",
        "results": [item.model_dump() for item in items],
        "summary": RefreshSummary(
            total=len(items),
            updated=tally.updated,
            skipped=tally.skipped,
            unchanged=tally.unchanged,
            errors=tally.errors,
        ).model_dump(),
    }


@traced()
def _refresh_card(
    card_id: str,
    card_name: str,
    *,
    targets: frozenset[str],
    force: bool,
) -> RefreshItem:
    """Una scheda: la serie storica, poi il prezzo di adesso, poi il sottostante.

    Le tre cose non hanno lo stesso peso, e la riga lo riflette. Se lo storico
    fallisce la scheda e' in errore, e lo si dice. Se fallisce solo la
    quotazione no: la posizione si valorizza all'ultima chiusura, che e' quello
    che faceva anche prima, e trasformarlo in un errore rosso vorrebbe dire
    allarmare per una cosa che funziona.

    Il sottostante e' un pulsante a parte, quindi arriva quasi sempre da solo:
    quando la storia non e' stata chiesta, e' lui a dire com'e' andata la riga.
    Chiederli insieme e' legittimo -- l'API lo permette -- e allora comanda la
    storia, che e' la piu' pesante delle due.
    """
    card = get_instrument_card(card_id)
    if card is None:
        return RefreshItem(
            kind="card",
            key=card_id,
            label=card_name,
            status="error",
            message="Scheda strumento non trovata.",
        )

    row = _CardRow()
    if "history" in targets:
        try:
            response = InstrumentCardService().refresh_prices(card_id, force=force)
        except ServiceError as exc:
            return RefreshItem(
                kind="card",
                key=card_id,
                label=card_name,
                status="error",
                message=str(exc),
                error_code=provider_error_code(exc),
                **validation_details(exc),
            )
        row.add_history(response.results)
    if "quotes" in targets:
        row.add_quote(refresh_quote(card_id, card))
    if "holdings" in targets:
        row.add_holdings(
            refresh_holdings(card_id, card, force=force),
            describes_row="history" not in targets,
        )
    return RefreshItem(
        kind="card",
        key=card_id,
        label=card_name,
        error_count=row.error_count,
        status=row.status,  # type: ignore[arg-type]
        rows_received=row.rows_received,
        **row.validation,
        new_rows=row.new_rows,
        last_date=row.last_date,
        dormant=row.dormant,
        quote_status=row.quote_status,  # type: ignore[arg-type]
        quote_price=row.quote_price,
        quote_validation=row.quote_validation,
        message=" ".join(row.parts) or None,
    )


@dataclass
class _CardRow:
    """La riga di una scheda, costruita parte per parte: storia, prezzo, sottostante."""

    error_count: int = 0
    status: str = "unchanged"
    parts: list[str] = field(default_factory=list)
    validation: dict[str, Any] = field(default_factory=dict)
    rows_received: int = 0
    new_rows: int = 0
    last_date: str | None = None
    dormant: bool = False
    quote_status: str = "off"
    quote_price: float | None = None
    quote_validation: Any = None

    def add_history(self, results) -> None:
        self.validation = aggregate_details([r.model_dump() for r in results])
        self.validation.pop("rows_received", None)
        self.error_count += sum(result.status == "error" for result in results)
        for result in results:
            if result.status == "error":
                diagnostics.emit(
                    "refresh.history_failed",
                    level="ERROR",
                    error_code=result.error_code,
                )
        self.rows_received = sum(result.rows_received for result in results)
        self.new_rows = sum(result.new_rows for result in results)
        updated = [result for result in results if result.status == "updated"]
        # 'skipped' vale per la scheda solo se vale per ogni suo simbolo: se uno
        # e' stato saltato e l'altro no, la scheda e' stata aggiornata.
        all_skipped = bool(results) and all(r.status == "skipped" for r in results)
        stalest = max(
            results,
            key=lambda result: (
                result.stale_days if result.stale_days is not None else -1
            ),
            default=None,
        )
        source = (
            updated[0] if updated else (stalest or (results[0] if results else None))
        )
        if updated:
            self.status = "updated"
        elif all_skipped:
            self.status = "skipped"
        if source is not None:
            self.last_date = source.last_date
            self.dormant = not updated and source.dormant
            if source.message:
                self.parts.append(source.message)

    def add_quote(self, outcome) -> None:
        self.quote_status = outcome.status
        self.quote_validation = getattr(outcome, "validation", None) or None
        self.quote_price = outcome.price
        # Non tocca 'status', che parla della serie storica: sommarli dava righe
        # che si contraddicevano da sole ("aggiornato" accanto a "gia'
        # aggiornato, nessuna seduta nuova"). Sono due fatti, e vanno in due
        # colonne. Nemmeno un errore qui e' un errore della scheda: la posizione
        # ha comunque un prezzo, e' solo di ieri invece che di adesso.
        if outcome.status == "error":
            self.error_count += 1
            diagnostics.emit(
                "refresh.quote_failed",
                level="ERROR",
                activity="quotes",
                error_code=getattr(outcome, "error_code", None),
                provider=outcome.route.provider
                if getattr(outcome, "route", None)
                else None,
            )
            self.parts.append(f"Prezzo corrente non letto: {outcome.message}")

    def add_holdings(self, outcome, *, describes_row: bool) -> None:
        if outcome.status == "error":
            self.error_count += 1
            diagnostics.emit(
                "refresh.holdings_failed",
                level="ERROR",
                activity="holdings",
                provider="morningstar",
                error_code=getattr(outcome, "error_code", None),
            )
        if outcome.message:
            self.parts.append(outcome.message)
        if describes_row:
            self.status = outcome.status
            self.new_rows = outcome.rows
            self.last_date = outcome.as_of


@traced()
def _refresh_loose_symbol(symbol: Any, *, force: bool) -> RefreshItem:
    """Uno strumento dell'analisi che non ha una scheda dietro.

    Nell'analisi si possono scrivere simboli a mano, e quelli non hanno un
    card_id da cui ricavare tipo e fonte: si prende cio' che il client dichiara.
    """
    label = f"{symbol.symbol}"
    try:
        with download_activity.track("history", label=label):
            response = AnalysisService().refresh_history(
                PriceRefreshRequest(
                    provider=symbol.provider,
                    symbol=symbol.symbol,
                    start_date=date(1900, 1, 1),
                    end_date=date.today(),
                    item_range=symbol.item_range,
                    force=force,
                )
            )
    except MarketDataError as exc:
        return RefreshItem(
            kind="symbol",
            key=label,
            label=label,
            status="error",
            message=str(exc),
            error_code=provider_error_code(exc),
            **validation_details(exc),
        )

    result = response.results[0]
    return RefreshItem(
        kind="symbol",
        key=label,
        label=label,
        status=result.status,
        **aggregate_details([result.model_dump()]),
        new_rows=result.new_rows,
        last_date=result.last_date,
        dormant=result.dormant,
        message=result.message,
        error_code=result.error_code,
    )


@traced()
def _refresh_fx(user_id: str, *, force: bool = False) -> RefreshItem:
    """I cambi delle valute in uso.

    Sta qui, e non in un pulsante suo su un'altra pagina, per la ragione che il
    documento chiamava «il punto 1»: senza il tasso una posizione in dollari
    resta esclusa dal controvalore *dopo* aver premuto un pulsante che dichiara
    di aver aggiornato i prezzi.
    """
    currencies = fx.currencies_in_use(user_id)
    if not currencies:
        return RefreshItem(
            kind="fx",
            key="fx",
            label=_FX_LABEL,
            status="skipped",
            message="Nessuna valuta estera da aggiornare.",
        )

    # Lo storico dei cambi deve coprire tutto cio' che l'app converte in euro:
    # le operazioni e la cache prezzi. Si parte dalla piu' vecchia delle due.
    candidates = [
        value
        for value in (get_earliest_trade_date(user_id), get_earliest_price_date())
        if value
    ]
    start = date.fromisoformat(min(candidates)) if candidates else None

    try:
        results = fx.refresh_rates(currencies, start_date=start, force=force)
    except ServiceError as exc:
        return RefreshItem(
            kind="fx",
            key="fx",
            label=_FX_LABEL,
            status="error",
            message=str(exc),
            error_code=provider_error_code(exc),
            **validation_details(exc),
        )

    error_count = sum(row.get("status") == "error" for row in results)
    updated = [row for row in results if row.get("status") == "updated"]
    if updated:
        return RefreshItem(
            kind="fx",
            key="fx",
            label=_FX_LABEL,
            status="updated",
            error_count=error_count,
            **aggregate_details(results),
            message="Aggiornati: " + ", ".join(str(row["currency"]) for row in updated),
        )

    # Nessun tasso nuovo: resta da dire se e' perche' non si e' chiesto o
    # perche' non c'era niente. E' la stessa distinzione delle righe sopra, e la
    # riga dei cambi non ha ragione di raccontarla diversamente.
    all_skipped = bool(results) and all(
        row.get("status") == "skipped" for row in results
    )
    return RefreshItem(
        kind="fx",
        key="fx",
        label=_FX_LABEL,
        status="skipped" if all_skipped else "unchanged",
        error_count=error_count,
        **aggregate_details(results),
        message=(
            "Tassi già all'ultima seduta." if all_skipped else "Nessun tasso nuovo."
        ),
    )


__all__ = [
    "DEFAULT_TARGETS",
    "NotFoundError",
    "Target",
    "refresh",
    "resolve_cards",
]
