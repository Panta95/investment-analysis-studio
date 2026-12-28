"""Versioned, conservative evidence for selecting another listing's history."""

import itertools
import math
from datetime import date, timedelta
from statistics import median

from app.db.connection import get_connection
from app.services.price_anomalies import detect_spikes
from app.services.price_routing import read_routes
from app.services.price_validation import source_today, usable_price, valid_price_date

POLICY_VERSION = 1


def series(card, only=None, recent_days=None):
    """La prima rotta con prezzi utilizzabili, o solo `only` (provider, simbolo).

    Con `recent_days` si leggono solo le sedute degli ultimi `recent_days` giorni
    prima dell'ultima della rotta, piu' l'ultima seduta utilizzabile prima di quel
    taglio: basta a chi guarda l'ultimo anno (l'elenco degli strumenti) e
    risparmia di convalidare in Python anni di righe per ogni scheda. Il taglio
    parte dall'ultima seduta della rotta, non da oggi, cosi' anche una serie
    ferma da tempo ha il suo anno. Se nella finestra non resta niente di
    utilizzabile si legge tutta la serie, come senza `recent_days`.
    """
    today = source_today()
    with get_connection() as c:
        for route in read_routes(card["id"], card):
            if only is not None and (route.provider, route.symbol) != tuple(only):
                continue
            key = (route.provider, route.symbol)
            excluded = {
                r[0]
                for r in c.execute(
                    "SELECT trade_date FROM price_exclusions WHERE provider=? AND symbol=?",
                    key,
                )
            }

            def usable(r, route=route, excluded=excluded):
                return (
                    valid_price_date(r["trade_date"], today)
                    and usable_price(
                        r["close"],
                        r["adj_close"],
                        route.provider,
                        card.get("instrument_type"),
                    )
                    and r["trade_date"] not in excluded
                )

            rows = (
                _recent_rows(c, key, recent_days, today, usable) if recent_days else []
            )
            if not rows:
                rows = [
                    dict(r)
                    for r in c.execute(
                        "SELECT trade_date, close, adj_close FROM prices WHERE provider=? AND symbol=? ORDER BY trade_date",
                        key,
                    )
                    if usable(r)
                ]
            if rows:
                state = c.execute(
                    "SELECT price_basis FROM price_series_state WHERE provider=? AND symbol=? AND kind='history'",
                    key,
                ).fetchone()
                return dict(
                    provider=route.provider,
                    symbol=route.symbol,
                    basis=state[0] if state else None,
                    rows=rows,
                )
    return dict(provider=None, symbol=None, basis=None, rows=[])


def _recent_rows(c, key, recent_days, today, usable):
    """Le sedute utilizzabili della finestra, con davanti l'ultima prima del taglio.

    Vuoto se la finestra non ha righe utilizzabili: chi chiama legge tutto.
    """
    last = c.execute(
        "SELECT MAX(trade_date) FROM prices WHERE provider=? AND symbol=? AND trade_date <= ?",
        (*key, today.isoformat()),
    ).fetchone()[0]
    try:
        cut = (date.fromisoformat(last) - timedelta(days=recent_days)).isoformat()
    except (TypeError, ValueError):
        return []
    rows = [
        dict(r)
        for r in c.execute(
            "SELECT trade_date, close, adj_close FROM prices WHERE provider=? AND symbol=? AND trade_date >= ? ORDER BY trade_date",
            (*key, cut),
        )
        if usable(r)
    ]
    if not rows:
        return []
    earlier = next(
        (
            dict(r)
            for r in c.execute(
                "SELECT trade_date, close, adj_close FROM prices WHERE provider=? AND symbol=? AND trade_date < ? ORDER BY trade_date DESC",
                (*key, cut),
            )
            if usable(r)
        ),
        None,
    )
    return [earlier, *rows] if earlier else rows


def percentile(values, fraction=0.95):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)] if ordered else None


def _concluded(series, today):
    """Le chiusure positive delle sedute concluse, per data."""
    return {
        r["trade_date"]: r
        for r in series["rows"]
        if r["trade_date"] < today and r["close"] > 0
    }


def _return_gaps(a, b, dates, field):
    """Quanto differiscono i rendimenti fra sedute consecutive delle due serie."""
    return [
        abs(b[y][field] / b[x][field] - a[y][field] / a[x][field])
        for x, y in itertools.pairwise(dates)
    ]


def _coverage(points):
    return dict(
        start=min(points) if points else None,
        end=max(points) if points else None,
        count=len(points),
    )


def _coverage_reasons(old, new, a, b, common, required_start):
    """Perche' il nuovo storico non basta: zeri, date mancanti, base o sedute comuni."""
    reasons = []
    if any(r["close"] <= 0 for s in (old, new) for r in s["rows"]):
        reasons.append(
            "Prezzi manuali a zero: confronto dei rendimenti non disponibile."
        )
    if (
        not a
        or not b
        or not a.keys() <= b.keys()
        or (required_start and (not b or min(b) > required_start))
    ):
        reasons.append(
            "Il nuovo storico non copre tutte le date precedenti e quelle richieste dai portafogli."
        )
    if not old["basis"] or old["basis"] != new["basis"]:
        reasons.append("Basi di prezzo diverse o non documentate.")
    if len(common) < 30:
        reasons.append(
            "Meno di 30 sedute concluse in comune: coerenza non verificabile."
        )
    return reasons


def _consistency_reasons(old, a, b, common, differences, returns):
    """Perche' le due serie non raccontano lo stesso titolo: scostamenti e salti."""
    reasons = []
    if differences and (median(differences) > 0.005 or percentile(differences) > 0.02):
        reasons.append("Scostamenti delle chiusure oltre le soglie di coerenza.")
    if returns and percentile(returns) > 0.01:
        reasons.append("Differenze dei rendimenti oltre 1 punto percentuale.")
    # Adjusted levels can differ by a constant; compare returns, never levels.
    adjusted = [d for d in common if a[d].get("adj_close") and b[d].get("adj_close")]
    adjusted_returns = _return_gaps(a, b, adjusted, "adj_close")
    if old["basis"] in {"adjusted", "nav_total_return"} and (
        len(adjusted) < 30 or (adjusted_returns and percentile(adjusted_returns) > 0.01)
    ):
        reasons.append("Rendimenti rettificati non coerenti o insufficienti.")
    if any(
        detect_spikes([dict(date=d, price=r["close"]) for d, r in points.items()])
        for points in (a, b)
    ):
        reasons.append("Salti sospetti da verificare nella serie.")
    return reasons


def compare(old, new, *, required_start=None, today=None):
    today = (today or source_today("Europe/Rome")).isoformat()
    a = _concluded(old, today)
    b = _concluded(new, today)
    common = sorted(a.keys() & b.keys())
    differences = [abs(b[d]["close"] / a[d]["close"] - 1) for d in common]
    returns = _return_gaps(a, b, common, "close")
    reasons = [
        *_coverage_reasons(old, new, a, b, common, required_start),
        *_consistency_reasons(old, a, b, common, differences, returns),
    ]
    return dict(
        version=POLICY_VERSION,
        policy="keep_history" if reasons else "new_history",
        reasons=reasons,
        old=_coverage(a),
        new=_coverage(b),
        common_dates=len(common),
        median_difference_pct=100 * median(differences) if differences else None,
        p95_difference_pct=100 * percentile(differences) if differences else None,
        p95_return_difference_pp=100 * percentile(returns) if returns else None,
        effective_date=today,
    )
