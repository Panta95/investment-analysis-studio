"""Come sta sul mercato una scheda: prezzo, variazioni, rischio e cose da controllare.

Serve all'elenco degli strumenti (una riga per scheda, con la sparkline) e alla
Panoramica della scheda (rendimenti a piu' orizzonti, volatilita', ribasso). I
numeri vengono dalla cache dei prezzi, mai dalla rete: l'elenco deve aprirsi
subito anche con cento schede.

Le regole sono quelle che la app usa altrove, non regole nuove:

- l'ultimo prezzo e' quello della valorizzazione (resolve_latest_price: chiusura
  o quotazione di oggi);
- la serie e' quella della fonte del prezzo (listing_prices.series ristretta a
  quella rotta, senza i giorni esclusi); se quella fonte non ha storico, la prima
  rotta con dati, e allora niente variazione del giorno;
- "prezzo fermo" e' il ritardo rispetto alle altre schede (PEER_LAG_DAYS), come
  nelle posizioni del portafoglio: con i prezzi tutti vecchi non si accende;
- "composizione vecchia" usa la soglia d'allarme delle posizioni
  (alarming_age), e solo per fondi ed ETF che la scaricano.
"""

from __future__ import annotations

import itertools
import math
from datetime import date, timedelta
from statistics import pstdev
from typing import Any

from app.db.portfolios import get_selected_snapshot_age
from app.services.holdings_aggregation import SELF_EXPOSING_TYPES
from app.services.listing_prices import series as listing_series
from app.services.portfolios import (
    price_checked_at,
    price_kind,
    resolve_latest_price,
)
from app.services.price_anomalies import detect_spikes
from app.services.price_freshness import PEER_LAG_DAYS, days_between
from app.services.snapshot_freshness import alarming_age

#: Punti della sparkline dell'elenco: uno a settimana per un anno basta a
#: disegnare l'andamento in 80 pixel.
SPARK_POINTS = 52
TRADING_DAYS = 252
#: Quanta serie legge l'elenco: un anno (variazione, sparkline, prezzi sospetti)
#: piu' un margine per il prezzo del giorno prima e per un anno bisestile. La
#: Panoramica della scheda legge invece tutta la serie.
LIST_WINDOW_DAYS = 380


def _close_on_or_before(rows: list[dict[str, Any]], day: str) -> float | None:
    """La chiusura dell'ultimo giorno non successivo a `day` (ricerca binaria)."""
    lo, hi = 0, len(rows)
    while lo < hi:
        mid = (lo + hi) // 2
        if rows[mid]["trade_date"] <= day:
            lo = mid + 1
        else:
            hi = mid
    return float(rows[lo - 1]["close"]) if lo else None


def _change(now: float | None, then: float | None) -> float | None:
    if not now or not then:
        return None
    return (now / then - 1) * 100


def _years_ago(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 febbraio
        return day.replace(year=day.year - years, day=28)


def _spark(rows: list[dict[str, Any]], start: str) -> list[float]:
    window = [float(r["close"]) for r in rows if r["trade_date"] >= start]
    if len(window) <= SPARK_POINTS:
        return window
    step = (len(window) - 1) / (SPARK_POINTS - 1)
    return [window[round(i * step)] for i in range(SPARK_POINTS)]


def _risk(rows: list[dict[str, Any]], start: str) -> dict[str, float | None]:
    """Volatilita' annua e massimo ribasso nel periodo, in percentuale."""
    closes = [float(r["close"]) for r in rows if r["trade_date"] >= start]
    returns = [b / a - 1 for a, b in itertools.pairwise(closes) if a > 0]
    volatility = (
        pstdev(returns) * math.sqrt(TRADING_DAYS) * 100 if len(returns) > 20 else None
    )
    peak, drawdown = None, 0.0
    for close in closes:
        peak = close if peak is None else max(peak, close)
        drawdown = min(drawdown, close / peak - 1)
    return dict(
        volatility_pct=volatility,
        max_drawdown_pct=drawdown * 100 if len(closes) > 20 else None,
        low=min(closes) if closes else None,
        high=max(closes) if closes else None,
    )


def _latest(card: dict[str, Any]) -> dict[str, Any] | None:
    return resolve_latest_price({**card, "card_id": card["id"]})


def _base(
    card: dict[str, Any], recent_days: int | None = None
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Ultimo prezzo, variazione del giorno e la serie da cui derivano gli altri numeri.

    La serie e' quella della fonte del prezzo, se ha uno storico: variazione
    del giorno e rendimenti confrontano un prezzo Yahoo con chiusure Yahoo, non
    con il NAV Morningstar del giorno prima. Se la fonte del prezzo non ha
    storico (una quotazione senza serie) si usa la prima rotta con dati, ma
    allora la variazione del giorno non si calcola: mescolerebbe due fonti.
    'anchor' e' il punto da cui misurare i rendimenti sulla serie: il prezzo, o
    l'ultima chiusura della serie quando la fonte e' un'altra. Non esce
    dall'API (vedi _public).
    """
    latest = _latest(card)
    history, same_route = valuation_series(card, latest, recent_days)
    rows = history["rows"]
    price = float(latest["price"]) if latest and latest.get("price") else None
    price_date = str(latest["trade_date"]) if latest else None
    if price is None and rows:
        price, price_date = float(rows[-1]["close"]), rows[-1]["trade_date"]
        same_route = True
    previous = None
    if price_date and same_route:
        before = (date.fromisoformat(price_date) - timedelta(days=1)).isoformat()
        previous = _close_on_or_before(rows, before)
    anchor = None
    if same_route and price is not None and price_date:
        anchor = (price, price_date)
    elif rows:
        anchor = (float(rows[-1]["close"]), str(rows[-1]["trade_date"]))
    source = (latest or {}).get("provider") or history["provider"]
    return dict(
        price=price,
        price_date=price_date,
        is_live=bool(latest and latest.get("is_live")),
        quoted_at=(latest or {}).get("quoted_at") or (latest or {}).get("fetched_at"),
        source=source,
        kind=(latest or {}).get("kind") or price_kind(source),
        checked_at=price_checked_at(latest) if latest else None,
        day_change_pct=_change(price, previous),
        anchor=anchor,
    ), rows


def valuation_series(
    card: dict[str, Any],
    latest: dict[str, Any] | None,
    recent_days: int | None = None,
) -> tuple[dict[str, Any], bool]:
    """La serie della fonte che valorizza la scheda, e se e' proprio quella.

    E' la rotta dell'ultimo prezzo (resolve_latest_price) quando ha uno storico;
    altrimenti la prima rotta con dati, e il secondo valore e' False.
    """
    if latest and latest.get("provider") and latest.get("symbol"):
        history = listing_series(
            card, only=(latest["provider"], latest["symbol"]), recent_days=recent_days
        )
        if history["rows"]:
            return history, True
    return listing_series(card, recent_days=recent_days), False


def _public(base: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in base.items() if key != "anchor"}


def _checks(
    card: dict[str, Any],
    rows: list[dict[str, Any]],
    price_date: str | None,
    newest: str | None,
) -> list[dict[str, Any]]:
    """Le cose da controllare di una scheda, dalla piu' importante."""
    checks: list[dict[str, Any]] = []
    if card.get("status") == "needs_review":
        checks.append(dict(kind="card_review"))
    spikes = detect_spikes([dict(date=r["trade_date"], price=r["close"]) for r in rows])
    if spikes:
        checks.append(
            dict(kind="suspect_prices", count=len(spikes), date=spikes[-1]["date"])
        )
    matured = str(card.get("maturity_date") or "9999") < date.today().isoformat()
    if (
        price_date
        and newest
        and not matured
        and days_between(price_date, newest) > PEER_LAG_DAYS
    ):
        checks.append(dict(kind="stale_price", date=price_date))
    if (
        card.get("instrument_type") not in SELF_EXPOSING_TYPES
        and card.get("instrument_type") != "index"
        and card.get("holdings_download_policy") != "not_applicable"
    ):
        snapshot = get_selected_snapshot_age(card["id"])
        if alarming_age(snapshot) is not None:
            as_of = str(snapshot.get("as_of") or snapshot.get("fetched_at") or "")
            checks.append(dict(kind="stale_holdings", date=as_of[:10]))
    if not rows and price_date is None and card.get("instrument_type") != "bond":
        checks.append(dict(kind="no_prices"))
    return checks


def list_market(cards: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per ogni scheda: prezzo, giorno, un anno con la sparkline e le cose da controllare.

    Legge solo l'ultimo anno di ogni serie (LIST_WINDOW_DAYS): anche i prezzi
    sospetti si cercano li', mentre la Panoramica della scheda guarda tutto.
    """
    computed = {}
    for card in cards:
        base, rows = _base(card, LIST_WINDOW_DAYS)
        computed[card["id"]] = (base, rows)
    dated = [
        base["price_date"]
        for card in cards
        if card.get("status") != "archived"
        for base, _ in [computed[card["id"]]]
        if base["price_date"]
    ]
    newest = max(dated, default=None)
    result = {}
    for card in cards:
        base, rows = computed[card["id"]]
        year_start = None
        one_year = None
        anchor = base["anchor"]
        if anchor:
            year_start = _years_ago(date.fromisoformat(anchor[1]), 1)
            one_year = _change(
                anchor[0], _close_on_or_before(rows, year_start.isoformat())
            )
            if rows and rows[0]["trade_date"] > year_start.isoformat():
                one_year = None
        result[card["id"]] = dict(
            **_public(base),
            one_year_pct=one_year,
            spark=_spark(rows, year_start.isoformat()) if year_start else [],
            checks=_checks(card, rows, base["price_date"], newest),
        )
    return result


def card_market(card: dict[str, Any], newest: str | None = None) -> dict[str, Any]:
    """La Panoramica: rendimenti a 1 mese, da inizio anno, 1, 3 e 5 anni (annui
    oltre l'anno), volatilita' e massimo ribasso a un anno, minimo e massimo a 52
    settimane, e le stesse cose da controllare dell'elenco."""
    base, rows = _base(card)
    out: dict[str, Any] = dict(**_public(base), returns={}, risk={}, checks=[])
    anchor = base["anchor"]
    if not base["price_date"] or not rows or not anchor:
        out["checks"] = _checks(card, rows, base["price_date"], newest)
        return out
    # Rendimenti e rischio sulla stessa serie: dal prezzo, o dall'ultima
    # chiusura della serie se il prezzo viene da un'altra fonte (vedi _base).
    price, end = anchor[0], date.fromisoformat(anchor[1])
    first = rows[0]["trade_date"]

    def since(day: date, years: float | None = None) -> float | None:
        if first > day.isoformat():
            return None
        total = _change(price, _close_on_or_before(rows, day.isoformat()))
        if total is None or years is None or years <= 1:
            return total
        return ((1 + total / 100) ** (1 / years) - 1) * 100

    month = end - timedelta(days=30)
    out["returns"] = {
        "1m": since(month),
        "ytd": since(date(end.year - 1, 12, 31)),
        "1y": since(_years_ago(end, 1)),
        "3y": since(_years_ago(end, 3), 3),
        "5y": since(_years_ago(end, 5), 5),
    }
    out["risk"] = _risk(rows, _years_ago(end, 1).isoformat())
    out["first_date"] = first
    out["checks"] = _checks(card, rows, base["price_date"], newest)
    return out


def newest_price_date() -> str | None:
    """Il giorno del prezzo piu' recente in cache: il riferimento del "prezzo fermo"
    nella scheda singola, dove non ci sono le altre schede da confrontare."""
    from app.db.connection import get_connection

    with get_connection() as connection:
        # I cambi stanno nella stessa tabella ("USDEUR=X") ma non sono schede.
        row = connection.execute(
            "SELECT MAX(trade_date) FROM prices WHERE symbol NOT LIKE '%=X'"
        ).fetchone()
    return row[0] if row else None


def bond_market(card: dict[str, Any], price: float | None, user_id: str) -> dict | None:
    """Rendimento a scadenza lordo e netto comprando oggi, rateo e cedole future.

    Il netto usa l'aliquota del profilo fiscale dell'utente per questa scheda
    (12,5 % per i titoli di Stato, 26 % per gli altri), come la sezione delle
    obbligazioni nel portafoglio. Le cedole sono per 100 di nominale: la
    Panoramica le moltiplica per il nominale che possiedi.
    """
    from app.services.accrued import settlement_date
    from app.services.bond_math import accrued_at, coupon_dates, redemption, yields
    from app.services.bond_positions import profile_rate

    today = date.today()
    maturity = card.get("maturity_date")
    try:
        rate = profile_rate(user_id, card["id"], today)
    except Exception:  # noqa: BLE001 - profilo mancante o illeggibile: niente netto, il resto si'
        rate = None
    result = yields(card, price, today, rate) if price else None
    coupon_rate = float(card.get("coupon_rate") or 0)
    dates = coupon_dates(card, today)
    per_coupon = coupon_rate / len_per_year(card) if dates else 0.0
    return dict(
        maturity_date=maturity,
        tax_rate=rate,
        gross_yield=result.gross if result else None,
        net_yield=result.net if result else None,
        accrued=accrued_at(card, settlement_date(today)),
        redemption=redemption(card),
        coupon_per_100=per_coupon,
        coupons=[day.isoformat() for day in dates],
    )


def len_per_year(card: dict[str, Any]) -> int:
    """Quante cedole l'anno: 12 diviso i mesi fra due stacchi."""
    from app.services.accrued import COUPON_STEP_MONTHS

    step = COUPON_STEP_MONTHS.get(str(card.get("coupon_frequency") or "")) or 12
    return 12 // step
