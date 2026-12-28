"""L'elenco dei Modelli e il "come sarebbe andato" di un modello.

Due oggetti, come nella pagina: gli **obiettivi** dei portafogli reali (i target
per categorie, con lo stato di ogni portafoglio collegato) e i **modelli per
l'analisi** (portafogli modello e benchmark, con la composizione per categoria,
un anno con la sparkline e dove sono usati).

I numeri vengono dalle regole che la app usa altrove, non da regole nuove:

- la serie di un modello e' quella che l'Analisi disegna
  (``composite_series_eur``: pesi, quote e ribilanciamento del modello, in euro);
- la fine della finestra e' il prezzo piu' recente in cache, non oggi: con i
  prezzi fermi di qualche giorno l'anno resta un anno di dati;
- lo stato di un portafoglio rispetto al suo obiettivo e' il confronto della
  Pianificazione (``get_comparison``): fuori banda e' una riga sotto o sopra.
"""

from __future__ import annotations

import itertools
import json
import math
from datetime import date, timedelta
from statistics import pstdev
from typing import Any

from app.db.accounts import list_accounts
from app.db.connection import get_connection
from app.db.portfolios import enabled_positions, list_portfolios, require_portfolio
from app.services.card_market import SPARK_POINTS, TRADING_DAYS, newest_price_date
from app.services.errors import ServiceError
from app.services.model_allocation import CATEGORY_LABELS, resolve_allocation

#: Le righe del confronto che dicono "fuori banda".
_OUT = {"below": "sotto", "above": "sopra"}


def years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 febbraio
        return day.replace(year=day.year - years, day=28)


def _end_day() -> date:
    newest = newest_price_date()
    return date.fromisoformat(newest) if newest else date.today()


def _series(
    portfolio: dict[str, Any], start: date, end: date
) -> list[tuple[date, float]]:
    from app.services.composite_series import composite_series_eur

    values = composite_series_eur(portfolio, start, end)
    return sorted((day, value) for day, value in values.items() if value and value > 0)


def _thin(values: list[float], points: int) -> list[float]:
    if len(values) <= points:
        return values
    step = (len(values) - 1) / (points - 1)
    return [values[round(i * step)] for i in range(points)]


def category_weights(user_id: str, portfolio: dict[str, Any]) -> list[dict[str, Any]]:
    """La ripartizione per categoria di un modello, in percentuale.

    Un modello per categorie la dichiara; uno per strumenti la eredita dalla
    categoria di ogni strumento nel modello (quella scelta, se no la predefinita
    della scheda). I pesi a quote si leggono dal controvalore, come nella
    composizione. Le voci senza categoria finiscono in "Da classificare".
    """
    if portfolio.get("construction_mode") == "categories":
        weights = resolve_allocation(portfolio)["category_weights"]
        roots = [
            c for c in portfolio.get("categories") or [] if c.get("parent_id") is None
        ]
        return [
            {
                "id": c["id"],
                "label": CATEGORY_LABELS.get(c["id"], c.get("name") or c["id"]),
                "weight_pct": weights.get(c["id"], 0.0),
            }
            for c in roots
            if weights.get(c["id"], 0.0) > 0
        ]

    from app.services.portfolio_organization import get_organization

    active = enabled_positions(portfolio)
    if portfolio.get("allocation_mode") == "shares":
        from app.services.portfolios import PortfolioService

        composition = PortfolioService().composition(user_id, str(portfolio["id"]))
        raw = {p.card_id: p.weight_pct or 0.0 for p in composition.positions}
    else:
        raw = {p["card_id"]: float(p.get("weight_pct") or 0) for p in active}
    total = sum(raw.values())
    if total <= 0:
        return []
    assignments = (
        get_organization(user_id, str(portfolio["id"])).effective().assignments
    )
    sums: dict[str, float] = {}
    for card_id, weight in raw.items():
        key = assignments.get(card_id) or "unclassified"
        sums[key] = sums.get(key, 0.0) + weight / total * 100
    order = list(CATEGORY_LABELS) + ["unclassified"]
    return [
        {
            "id": key,
            "label": CATEGORY_LABELS.get(key, "Da classificare"),
            "weight_pct": value,
        }
        for key, value in sorted(sums.items(), key=lambda item: order.index(item[0]))
        if value > 0
    ]


def _usage(
    user_id: str, portfolios: list[dict[str, Any]]
) -> dict[str, dict[str, list]]:
    """Dove e' usato ogni modello: analisi salvate, progetti del Laboratorio,
    benchmark e obiettivo di altri portafogli."""
    usage: dict[str, dict[str, list]] = {
        str(p["id"]): {
            "analyses": [],
            "projects": [],
            "benchmark_of": [],
            "target_of": [],
        }
        for p in portfolios
        if p.get("kind") != "real"
    }
    for p in portfolios:
        ref = {"id": p["id"], "name": p["name"], "kind": p.get("kind")}
        if p.get("benchmark_portfolio_id") in usage:
            usage[p["benchmark_portfolio_id"]]["benchmark_of"].append(ref)
        if p.get("model_portfolio_id") in usage:
            usage[p["model_portfolio_id"]]["target_of"].append(ref)
    with get_connection() as connection:
        for row in connection.execute(
            "SELECT name, payload_json FROM watchlists WHERE user_id = ? ORDER BY name",
            (user_id,),
        ):
            ids = json.loads(row["payload_json"] or "{}").get("portfolioIds") or []
            for identifier in dict.fromkeys(ids):
                if identifier in usage:
                    usage[identifier]["analyses"].append(row["name"])
        for row in connection.execute(
            "SELECT id, name, configuration_json FROM construction_projects WHERE user_id = ? ORDER BY name",
            (user_id,),
        ):
            config = json.loads(row["configuration_json"] or "{}")
            found = {
                (a.get("source_snapshot") or {}).get("model_id")
                for a in config.get("allocations") or []
                if isinstance(a, dict)
            }
            for identifier in found:
                if identifier in usage:
                    usage[identifier]["projects"].append(
                        {"id": row["id"], "name": row["name"]}
                    )
    return usage


def _one_year(portfolio: dict[str, Any], end: date) -> dict[str, Any]:
    from app.services.model_allocation import require_complete

    try:
        require_complete(portfolio)
        if not enabled_positions(portfolio):
            return {
                "one_year_pct": None,
                "spark": [],
                "series_error": "Nessuna posizione attiva.",
            }
        rows = _series(portfolio, years_before(end, 1), end)
    except Exception as error:  # noqa: BLE001 - la riga resta, con il motivo
        return {"one_year_pct": None, "spark": [], "series_error": str(error)}
    if len(rows) < 2:
        return {
            "one_year_pct": None,
            "spark": [],
            "series_error": "Prezzi insufficienti nell'ultimo anno.",
        }
    values = [value for _, value in rows]
    # Un anno vero: se la serie parte dopo (uno strumento nuovo) non e' un anno.
    full = rows[0][0] <= years_before(end, 1) + timedelta(days=10)
    return {
        "one_year_pct": (values[-1] / values[0] - 1) * 100 if full else None,
        "spark": [round(v, 4) for v in _thin(values, SPARK_POINTS)],
        "series_error": None
        if full
        else f"Serie dal {rows[0][0].strftime('%d/%m/%Y')}: meno di un anno.",
    }


def _target_status(
    user_id: str, real: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    from app.services.target_comparison import get_comparison

    accounts = {a["id"]: a["name"] for a in list_accounts(user_id)}
    out: dict[str, dict[str, Any]] = {}
    for portfolio in real:
        if not (
            portfolio.get("target_model_id") or portfolio.get("model_portfolio_id")
        ):
            continue
        entry = {
            "portfolio_id": portfolio["id"],
            "name": portfolio["name"],
            "account_name": accounts.get(portfolio.get("account_id")),
            "target_model_id": portfolio.get("target_model_id"),
            "model_portfolio_id": portfolio.get("model_portfolio_id"),
            "status": "unavailable",
            "out_of_band": [],
            "market_value": None,
        }
        try:
            comparison = get_comparison(user_id, str(portfolio["id"]))
        except Exception:  # noqa: BLE001 - lo stato resta "non disponibile"
            out[str(portfolio["id"])] = entry
            continue
        rows = comparison.rows
        outside = [
            {
                "label": row.label,
                "kind": row.kind,
                "direction": _OUT[row.status],
                "drift_pp": row.drift_pp,
            }
            for row in rows
            if row.status in _OUT
        ]
        has_band = any(row.status in ("within", "below", "above") for row in rows)
        entry["out_of_band"] = outside
        entry["status"] = "out" if outside else "within" if has_band else "no_band"
        entry["market_value"] = comparison.total_market_value
        out[str(portfolio["id"])] = entry
    return out


def models_overview(user_id: str) -> dict[str, Any]:
    portfolios = list_portfolios(user_id)
    real = [p for p in portfolios if p.get("kind") == "real"]
    models = [p for p in portfolios if p.get("kind") != "real"]
    end = _end_day()
    usage = _usage(user_id, portfolios)
    items = []
    for summary in models:
        portfolio = require_portfolio(str(summary["id"]), user_id)
        allocation = (
            resolve_allocation(portfolio)
            if portfolio.get("construction_mode") == "categories"
            else {"complete": True, "issues": []}
        )
        try:
            categories = category_weights(user_id, portfolio)
        except Exception:  # noqa: BLE001 - senza prezzi la composizione a quote manca
            categories = []
        items.append(
            {
                "id": portfolio["id"],
                "name": portfolio["name"],
                "description": portfolio.get("description"),
                "kind": portfolio.get("kind"),
                "construction_mode": portfolio.get("construction_mode")
                or "instruments",
                "allocation_mode": portfolio.get("allocation_mode") or "shares",
                "rebalancing": portfolio.get("rebalancing") or "daily",
                "target_amount": portfolio.get("target_amount"),
                # enabled_positions rifiuta un modello per categorie incompleto: i
                # conteggi vengono dall'elenco, che non lo valuta.
                "position_count": int(summary.get("position_count") or 0),
                "enabled_position_count": int(
                    summary.get("enabled_position_count") or 0
                ),
                "complete": allocation["complete"],
                "issues": allocation["issues"],
                "categories": categories,
                "usage": usage.get(str(portfolio["id"]), {}),
                **_one_year(portfolio, end),
            }
        )
    return {
        "end_date": end.isoformat(),
        "models": items,
        "target_status": list(_target_status(user_id, real).values()),
        "unassigned": [
            {"id": p["id"], "name": p["name"]}
            for p in real
            if not (p.get("target_model_id") or p.get("model_portfolio_id"))
        ],
    }


def model_backtest(user_id: str, portfolio_id: str, years: int = 5) -> dict[str, Any]:
    """Come sarebbe andato il modello negli ultimi anni: rendimento annuo,
    volatilita', massimo ribasso con la data e la serie in base 100.

    La serie parte dalla prima data comune ai suoi strumenti se e' piu' recente:
    il periodo lo dice, insieme al numero di anni davvero coperti.
    """
    from app.services.model_allocation import require_complete

    portfolio = require_portfolio(portfolio_id, user_id)
    if portfolio.get("kind") == "real":
        raise ServiceError(
            "Il come sarebbe andato e' dei modelli, non dei portafogli reali."
        )
    require_complete(portfolio)
    if not enabled_positions(portfolio):
        raise ServiceError("Il modello non ha posizioni attive.")
    end = _end_day()
    start = years_before(end, years)
    from app.services.market_data import AnalysisService

    earliest = AnalysisService()._composite_min_start(portfolio)
    rows = _series(portfolio, max(start, earliest), end)
    if len(rows) < 2:
        raise ServiceError("Prezzi insufficienti per ricostruire il modello.")
    first_day, first = rows[0]
    last_day, last = rows[-1]
    span_years = (last_day - first_day).days / 365.25
    values = [value for _, value in rows]
    returns = [b / a - 1 for a, b in itertools.pairwise(values) if a > 0]
    peak = values[0]
    peak_day = first_day
    worst, worst_day, worst_peak_day = 0.0, None, None
    for day, value in rows:
        if value > peak:
            peak, peak_day = value, day
        drawdown = value / peak - 1
        if drawdown < worst:
            worst, worst_day, worst_peak_day = drawdown, day, peak_day
    total = last / first - 1
    points = _thin(list(range(len(rows))), 260)
    return {
        "start_date": first_day.isoformat(),
        "end_date": last_day.isoformat(),
        "years": round(span_years, 2),
        "requested_years": years,
        "total_return_pct": total * 100,
        "annual_return_pct": ((1 + total) ** (1 / span_years) - 1) * 100
        if span_years >= 1
        else None,
        "volatility_pct": pstdev(returns) * math.sqrt(TRADING_DAYS) * 100
        if len(returns) > 20
        else None,
        "max_drawdown_pct": worst * 100,
        "max_drawdown_date": worst_day.isoformat() if worst_day else None,
        "max_drawdown_peak_date": worst_peak_day.isoformat()
        if worst_peak_day
        else None,
        "series": [
            {
                "date": rows[i][0].isoformat(),
                "value": round(rows[i][1] / first * 100, 3),
            }
            for i in points
        ],
    }


def model_usage(user_id: str, portfolio_id: str) -> dict[str, list]:
    """Dove e' usato un modello: analisi salvate, progetti del Laboratorio,
    benchmark e obiettivo di altri portafogli. La testata e l'eliminazione lo
    dicono senza ricalcolare l'elenco intero."""
    portfolio = require_portfolio(portfolio_id, user_id)
    if portfolio.get("kind") == "real":
        raise ServiceError("Gli usi sono dei modelli, non dei portafogli reali.")
    return _usage(user_id, list_portfolios(user_id))[str(portfolio["id"])]
