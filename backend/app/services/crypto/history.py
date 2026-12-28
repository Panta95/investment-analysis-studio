"""L'andamento del valore dalle fotografie giornaliere dei saldi (docs/technical/dati-e-calcoli.md, Andamento).

- La curva parte dal giorno della prima fotografia, non prima: la storia
  precedente arriva con il registro delle operazioni (giro C5). Chi la mostra
  lo dice.
- Ogni giorno vale l'ultima fotografia nota di ogni saldo (venue, indirizzo,
  rete, asset, comparto): una lettura saltata non e' un saldo a zero, come
  nella Panoramica.
- Il prezzo del giorno D e' la chiusura della serie in uso, cioe' il prezzo
  alle 24:00 UTC di D, riportata in avanti se manca; il cambio e' quello del
  giorno, riportato in avanti nei festivi. Oggi vale il prezzo della
  Panoramica (``valuation.price_of``): l'ultimo punto e' il suo totale.
- Un asset senza prezzo o senza cambio quel giorno resta fuori, mai stimato,
  e il punto e' parziale.
- Le venue archiviate restano fuori anche dal passato: e' la Panoramica di
  ogni giorno, e la Panoramica non le conta.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.db import crypto as crypto_db
from app.services import fx
from app.services.crypto.prices import (
    daily_usd_closes,
    utc_today,
)
from app.services.crypto.valuation import price_of

#: Chiave di un saldo: ogni fotografia sostituisce la precedente con la stessa.
_Key = tuple[str, str, str, str, str]


def _key(row: dict[str, Any]) -> _Key:
    return (
        str(row["venue_id"]),
        str(row.get("address_id") or ""),
        str(row.get("network") or ""),
        str(row["asset_id"]),
        str(row["compartment"]),
    )


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def _usd_closes(asset: dict[str, Any], start: date, end: date) -> dict[date, float]:
    """La chiusura in dollari della serie in uso, giorno per giorno."""
    return daily_usd_closes(asset, start, end)


def _eur_price(
    asset: dict[str, Any],
    day: date,
    closes: dict[date, float],
    usd_rate: float | None,
) -> float | None:
    if asset["kind"] == "fiat":
        currency = asset.get("fiat_currency")
        return 1.0 if currency == "EUR" else usd_rate if currency == "USD" else None
    close = closes.get(day)
    return close * usd_rate if close is not None and usd_rate else None


def _daily_values(
    begin: date,
    end: date,
    today: date,
    asset_ids: set[str],
    quantities_on: Callable[[date], dict[str, Decimal]],
) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    """Un punto al giorno: le quantita' di quel giorno per la chiusura in euro.

    `quantities_on(day)` da' le quantita' per asset alla fine del giorno (dalle
    fotografie o dal registro). Oggi vale il prezzo della Panoramica, cosi'
    l'ultimo punto e' il suo totale. Un asset senza prezzo o cambio resta fuori
    dal giorno, che e' parziale; il secondo valore dice quali e quando.
    """
    registry = {a["id"]: a for a in crypto_db.list_assets()}
    closes = {
        asset_id: _usd_closes(registry[asset_id], begin, end)
        for asset_id in asset_ids
        if asset_id in registry
    }
    rates = fx.get_rate_series("USD", begin, end)
    current_rate = fx.get_rate("USD")
    current_usd = float(current_rate["rate"]) if current_rate else None

    points: list[dict[str, Any]] = []
    missing: dict[str, list[str]] = defaultdict(list)
    for day in _days(begin, end):
        value = 0.0
        complete = True
        for asset_id, quantity in quantities_on(day).items():
            if quantity == 0 or asset_id not in registry:
                continue
            asset = registry[asset_id]
            if day == today:
                price = price_of(asset, current_usd)["price_eur"]
            else:
                price = _eur_price(asset, day, closes[asset_id], rates.get(day))
            if price is None:
                complete = False
                missing[asset["symbol"]].append(day.isoformat())
                continue
            value += float(quantity) * price
        points.append(
            {
                "date": day.isoformat(),
                "value_eur": round(value, 2),
                "complete": complete,
            }
        )
    return points, missing


def _missing_warning(symbol: str, days: list[str]) -> str:
    when = (
        f"il {days[0]}"
        if len(days) == 1
        else f"in {len(days)} giorni, dal {days[0]} al {days[-1]}"
    )
    return f"{symbol} senza prezzo o senza cambio {when}: resta fuori dal valore di quei giorni."


def build(
    user_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """I punti giornalieri del valore, dal primo giorno con una fotografia."""
    today = utc_today()
    end = min(end or today, today)
    venues = {v["id"] for v in crypto_db.list_venues(user_id) if not v["archived"]}
    rows = [
        row for row in crypto_db.balance_history(user_id) if row["venue_id"] in venues
    ]
    empty = {
        "points": [],
        "first_day": None,
        "start_date": None,
        "end_date": None,
        "complete": True,
        "warnings": [],
    }
    if not rows:
        return empty
    first_day = date.fromisoformat(str(rows[0]["snapshot_day"]))
    begin = max(start or first_day, first_day)
    if begin > end:
        return {**empty, "first_day": first_day.isoformat()}

    changes: dict[date, list[dict[str, Any]]] = defaultdict(list)
    state: dict[_Key, Decimal] = {}
    for row in rows:
        day = date.fromisoformat(str(row["snapshot_day"]))
        if day < begin:
            state[_key(row)] = Decimal(str(row["quantity"]))
        elif day <= end:
            changes[day].append(row)

    def quantities_on(day: date) -> dict[str, Decimal]:
        for row in changes.get(day, []):
            state[_key(row)] = Decimal(str(row["quantity"]))
        quantities: dict[str, Decimal] = defaultdict(Decimal)
        for (_, _, _, asset_id, _), quantity in state.items():
            quantities[asset_id] += quantity
        return quantities

    used = {str(row["asset_id"]) for row in rows}
    points, missing = _daily_values(begin, end, today, used, quantities_on)
    warnings = [
        _missing_warning(symbol, days) for symbol, days in sorted(missing.items())
    ]
    return {
        "points": points,
        "first_day": first_day.isoformat(),
        "start_date": points[0]["date"] if points else None,
        "end_date": points[-1]["date"] if points else None,
        "complete": all(point["complete"] for point in points),
        "warnings": warnings,
    }


def build_from_registry(
    user_id: str, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """L'andamento dal registro: quantita' rigiocate dalle operazioni.

    Copre tutta la storia, dalla prima operazione. Ogni giorno vale la somma
    delle gambe fino alle 24:00 UTC di quel giorno, venue archiviate comprese
    (nel passato c'erano), per il prezzo di chiusura dello stesso giorno. Da
    qui le fotografie diventano la controprova: l'ultimo punto coincide con la
    Panoramica solo quando il registro torna con i saldi letti.
    """
    from app.db import crypto_registry

    today = utc_today()
    end = min(end or today, today)
    legs = crypto_registry.registry_legs(user_id)
    empty = {
        "points": [],
        "first_day": None,
        "start_date": None,
        "end_date": None,
        "complete": True,
        "warnings": [],
        "source": "registry",
    }
    if not legs:
        return empty
    first_day = date.fromisoformat(str(legs[0]["at"])[:10])
    begin = max(start or first_day, first_day)
    if begin > end:
        return {**empty, "first_day": first_day.isoformat()}

    changes: dict[date, list[dict[str, Any]]] = defaultdict(list)
    quantities: dict[str, Decimal] = defaultdict(Decimal)
    for leg in legs:
        day = date.fromisoformat(str(leg["at"])[:10])
        if day < begin:
            quantities[str(leg["asset_id"])] += Decimal(str(leg["quantity"]))
        elif day <= end:
            changes[day].append(leg)

    def quantities_on(day: date) -> dict[str, Decimal]:
        for leg in changes.get(day, []):
            quantities[str(leg["asset_id"])] += Decimal(str(leg["quantity"]))
        return quantities

    used = {str(leg["asset_id"]) for leg in legs}
    points, missing = _daily_values(begin, end, today, used, quantities_on)
    # Nella storia intera gli asset senza prezzo sono tanti, quasi tutti polvere
    # o token senza id CoinGecko: un avviso per i pochi, un elenco per gli altri.
    ranked = sorted(missing.items(), key=lambda item: (-len(item[1]), item[0]))
    warnings = [_missing_warning(symbol, days) for symbol, days in ranked[:3]]
    if len(ranked) > 3:
        rest = [symbol for symbol, _ in ranked[3:]]
        shown = ", ".join(rest[:15])
        more = f" e altri {len(rest) - 15}" if len(rest) > 15 else ""
        warnings.append(
            f"Senza prezzo in qualche giorno anche {shown}{more}: di solito polvere o "
            "token senza id CoinGecko. Restano fuori dal valore di quei giorni."
        )
    return {
        "points": points,
        "first_day": first_day.isoformat(),
        "start_date": points[0]["date"] if points else None,
        "end_date": points[-1]["date"] if points else None,
        "complete": all(point["complete"] for point in points),
        "warnings": warnings,
        "source": "registry",
    }
