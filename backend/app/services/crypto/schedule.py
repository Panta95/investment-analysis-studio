"""Le cripto nella policy automatica: prezzi e saldi, una volta al giorno.

Il mercato non chiude mai, quindi niente calendario di borsa: il giro parte
ogni giorno all'ora `crypto_time` delle Automazioni, anche nel fine settimana.

- **Prezzi** (`crypto_prices`, una voce sola): serie in uso e di controllo,
  prezzo corrente CoinGecko e cambio del dollaro, per tutta l'anagrafica. La
  chiusura attesa e' l'ultimo giorno UTC chiuso all'ora del giro; se la serie
  in uso non ci arriva ancora, l'esito e' «in attesa» e si ritenta come lo
  storico dei titoli.
- **Saldi** (`crypto_balances`, una voce per utente con le cripto accese e
  almeno una venue che si legge): «Verifica saldi» di tutti i wallet ed
  exchange. Un errore che passa da solo (rete, limiti) e' «in attesa» e si
  ritenta; una chiave rifiutata resta un errore fino al giorno dopo.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.db import crypto as crypto_db
from app.schemas.automation import AutomationPolicy

PRICES = "crypto_prices"
BALANCES = "crypto_balances"
TARGETS = (PRICES, BALANCES)
PRICES_KEY = "registry"
#: Errori dei lettori che si ritentano nella stessa giornata.
_TRANSIENT = {"network", "timeout", "rate_limit", "provider_error"}


def due_at(day: date, policy: AutomationPolicy) -> datetime:
    local = datetime.combine(
        day, time.fromisoformat(policy.crypto_time), ZoneInfo(policy.timezone)
    )
    return local.astimezone(UTC).astimezone(local.tzinfo)


def cutoff(now: datetime, policy: AutomationPolicy) -> datetime:
    """L'ultimo appuntamento del giro cripto gia' arrivato."""
    local = now.astimezone(ZoneInfo(policy.timezone))
    today = due_at(local.date(), policy)
    return today if now >= today else due_at(local.date() - timedelta(days=1), policy)


def next_at(now: datetime, policy: AutomationPolicy) -> datetime:
    return cutoff(now, policy) + timedelta(days=1)


def expected_close(moment: datetime) -> date:
    """L'ultimo giorno UTC chiuso a quell'ora: la chiusura che deve esserci."""
    return moment.astimezone(UTC).date() - timedelta(days=1)


def users() -> list[dict]:
    """Chi ha le cripto accese, con quante venue si leggono da sole."""
    return crypto_db.crypto_users()


def tasks(policy: AutomationPolicy, now: datetime, make) -> list[dict]:
    """Le voci cripto di oggi; `make` e' automation.task. Nessuna senza utenti."""
    people = users()
    if not people:
        return []
    moment = cutoff(now, policy)
    day_key = moment.date().isoformat()
    result = []
    if policy.crypto_prices_enabled and any(
        a["kind"] != "fiat" for a in crypto_db.list_assets()
    ):
        expected = expected_close(moment).isoformat()
        item = make(
            PRICES,
            PRICES_KEY,
            "Prezzi delle cripto",
            expected,
            f"{expected}:{day_key}",
            expected=expected,
        )
        item["retry_from"] = moment
        result.append(item)
    if policy.crypto_balances_enabled:
        for user in people:
            if not user["readable"]:
                continue
            item = make(
                BALANCES,
                str(user["id"]),
                f"Saldi cripto di {user['name']}",
                day_key,
                day_key,
            )
            item["retry_from"] = moment
            result.append(item)
    return result


def run(item: dict) -> dict:
    if item["target"] == PRICES:
        return _prices(item)
    return _balances(item)


def _prices(item: dict) -> dict:
    from app.services.crypto import prices

    outcome = prices.refresh()
    in_use = [
        (asset["symbol"], series)
        for asset in outcome["assets"]
        for series in asset["series"]
        if series["role"] == "in_use"
    ]
    failed = [(symbol, s) for symbol, s in in_use if s["status"] == "error"]
    behind = [
        symbol
        for symbol, s in in_use
        if s["status"] != "error"
        and s["provider"] != "manual"
        and (s.get("last_date") or "") < item["expected"]
    ]
    summary = {
        "assets": len(outcome["assets"]),
        "quotes": outcome["quotes"],
        "fx": outcome["fx"],
        "results": [
            {"symbol": asset["symbol"], **series}
            for asset in outcome["assets"]
            for series in asset["series"]
        ],
    }
    if failed:
        return {
            **summary,
            "status": "error",
            "error_code": failed[0][1].get("error_code") or "provider_error",
            "provider": failed[0][1]["provider"],
            "message": "Prezzi non scaricati: "
            + ", ".join(f"{symbol} ({s.get('message')})" for symbol, s in failed[:5]),
        }
    if behind:
        return {
            **summary,
            "status": "pending",
            "message": f"Chiusura del {item['expected']} non ancora disponibile per "
            f"{', '.join(behind[:5])}; nuovo tentativo più tardi.",
        }
    updated = any(s["status"] == "updated" for _symbol, s in in_use) or (
        outcome["quotes"].get("status") == "updated"
    )
    return {
        **summary,
        "status": "updated" if updated else "unchanged",
        "message": f"Prezzi delle cripto aggiornati al {item['expected']}.",
    }


def _balances(item: dict) -> dict:
    from app.services.crypto import balances

    outcome = balances.read(item["key"])
    reads = outcome["reads"]
    failed = [r for r in reads if r["status"] == "error"]
    summary = {"ok": outcome["ok"], "failed": outcome["failed"], "reads": reads}
    if not reads:
        return {**summary, "status": "skipped", "message": "Nessuna venue da leggere."}
    if not failed:
        return {
            **summary,
            "status": "updated",
            "message": f"{outcome['ok']} letture riuscite.",
        }
    message = f"{len(failed)} letture non riuscite su {len(reads)}: " + "; ".join(
        str(r.get("message")) for r in failed[:3]
    )
    if all(r.get("error_code") in _TRANSIENT for r in failed):
        return {
            **summary,
            "status": "pending",
            "message": f"{message}. Nuovo tentativo più tardi.",
        }
    return {
        **summary,
        "status": "error",
        "error_code": next(
            r.get("error_code") for r in failed if r.get("error_code") not in _TRANSIENT
        ),
        "message": message,
    }
