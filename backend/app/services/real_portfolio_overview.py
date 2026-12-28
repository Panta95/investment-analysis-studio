"""L'elenco dei portafogli reali come card di lavoro.

La Panoramica confronta gia' i portafogli in righe; qui ogni portafoglio dice
**che cosa c'e' da fare** e quanto vale. Niente di nuovo da calcolare: i numeri
vengono dai servizi delle pagine, cosi' la card e la pagina non possono dire due
cose diverse.

- valore, carico, non realizzato e TIR: ``RealPortfolioService.performance``
  (quello delle Posizioni);
- un anno: l'indice TWR dell'Andamento (``PortfolioHistoryService.build``), che
  non si muove con i versamenti;
- le cose da fare: le cedole attese e non registrate e i prezzi fermi dei promemoria della
  testata (stesse soglie), le posizioni rimaste indietro con il prezzo, le
  categorie fuori banda del confronto con l'obiettivo (``get_comparison``),
  le bozze d'importazione con righe da lavorare e l'obiettivo mancante.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.db.accounts import list_accounts
from app.db.portfolios import list_portfolios
from app.db.transactions import list_transactions as stored_transactions
from app.services.card_market import SPARK_POINTS
from app.services.price_freshness import STALE_DAYS, days_since

#: Le righe del confronto che dicono "fuori banda".
_OUT = {"below": "sotto", "above": "sopra"}
#: Quante voci fuori banda si elencano: le altre si contano.
_OUT_SHOWN = 2


def _thin(values: list[float], points: int) -> list[float]:
    if len(values) <= points:
        return values
    step = (len(values) - 1) / (points - 1)
    return [values[round(i * step)] for i in range(points)]


def _one_year(user_id: str, portfolio_id: str, end: date) -> dict[str, Any]:
    """Il rendimento time-weighted dell'ultimo anno con la serie ridotta.

    Un portafoglio piu' giovane di un anno ha il rendimento dalla prima
    operazione: ``since`` lo dice, e la card scrive "dal ..." al posto di
    "un anno".
    """
    from app.services.model_overview import years_before
    from app.services.portfolio_history import PortfolioHistoryService

    start = years_before(end, 1)
    try:
        history = PortfolioHistoryService().build(
            user_id, portfolio_id, start_date=start, end_date=end
        )
    except Exception as error:  # noqa: BLE001 - la card resta, senza la serie
        return {"return_pct": None, "since": None, "spark": [], "error": str(error)}
    points = [(p.date, p.twr_index) for p in history.points if p.twr_index]
    if len(points) < 2:
        return {"return_pct": None, "since": None, "spark": [], "error": None}
    first_day, first = points[0]
    last = points[-1][1]
    young = date.fromisoformat(first_day) > start + timedelta(days=10)
    return {
        "return_pct": (last / first - 1) * 100,
        "since": first_day if young else None,
        "spark": [round(v, 3) for v in _thin([v for _, v in points], SPARK_POINTS)],
        "error": None,
    }


def _target(portfolio: dict[str, Any], names: dict[str, str]) -> dict[str, Any] | None:
    if portfolio.get("target_model_id"):
        identifier = str(portfolio["target_model_id"])
        return {"kind": "categories", "id": identifier, "name": names.get(identifier)}
    if portfolio.get("model_portfolio_id"):
        identifier = str(portfolio["model_portfolio_id"])
        return {"kind": "instruments", "id": identifier, "name": names.get(identifier)}
    return None


def _out_of_band(user_id: str, portfolio_id: str) -> tuple[list[dict], str | None]:
    """Le righe fuori banda del confronto della Pianificazione, prima le categorie."""
    from app.services.target_comparison import get_comparison

    try:
        comparison = get_comparison(user_id, portfolio_id)
    except Exception:  # noqa: BLE001 - lo stato resta non disponibile
        return [], None
    rows = [
        {
            "label": row.label,
            "row_kind": row.kind,
            "direction": _OUT[row.status],
            "actual_pct": row.actual_pct,
            "target_pct": row.target_pct,
            "band_pp": row.band_pp,
            "delta_value": row.delta_value,
            "denominator": row.denominator,
        }
        for row in comparison.rows
        if row.status in _OUT
    ]
    rows.sort(
        key=lambda row: (row["row_kind"] != "category", -abs(row["delta_value"] or 0))
    )
    return rows, comparison.model_name


def _import_drafts(user_id: str, portfolio_id: str) -> list[dict[str, Any]]:
    """Le bozze d'importazione con righe ancora da lavorare.

    Si contano le righe aperte (non registrate, unite o escluse) come
    l'elenco delle importazioni, senza l'anteprima: confrontare con il
    registro una bozza di qualche centinaio di righe costa secondi, e la
    pagina li pagava a ogni apertura. Le righe che l'anteprima trova già nel
    registro restano nel conto finché la bozza non si riapre.
    """
    from app.services.imports.service import BrokerImportService

    return [
        {
            "batch_id": batch["id"],
            "created_at": batch["created_at"],
            "rows_to_work": batch["open_rows"],
            "row_count": batch["row_count"],
            "document_count": int(batch["document_count"] or 0),
        }
        for batch in BrokerImportService().batches(user_id, portfolio_id)
        if batch["open_rows"]
    ]


def _todo(
    user_id: str,
    portfolio: dict[str, Any],
    performance,
    target: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    from app.services.real_portfolios import RealPortfolioService

    portfolio_id = str(portfolio["id"])
    items: list[dict[str, Any]] = []

    for draft in _import_drafts(user_id, portfolio_id):
        items.append({"kind": "import_draft", **draft})

    coupons = RealPortfolioService().coupon_suggestions(user_id, portfolio_id)
    if coupons.total:
        items.append(
            {
                "kind": "coupon",
                "count": coupons.total,
                "coupons": [
                    {
                        "card_name": c.card_name,
                        "coupon_date": c.coupon_date,
                        "gross_amount": c.gross_amount,
                    }
                    for c in coupons.results[:3]
                ],
            }
        )

    # La soglia dei promemoria: i prezzi PIU' RECENTI sono vecchi.
    positions = performance.positions
    dated = [str(p.price_date) for p in positions if p.price_date]
    stale = False
    if dated:
        newest = max(dated)
        age = days_since(newest)
        if age is not None and age > STALE_DAYS:
            stale = True
            items.append(
                {"kind": "stale_prices", "price_date": newest, "age_days": age}
            )
    # Nella card del portafoglio si dice anche chi e' rimasto indietro: e' il
    # contesto giusto, e la pagina lo segnala gia' fra gli avvisi.
    lagging = [p for p in positions if p.price_lag_days is not None]
    if lagging and not stale:
        items.append(
            {
                "kind": "lagging_prices",
                "count": len(lagging),
                "positions": [
                    {"card_name": p.card_name, "price_date": p.price_date}
                    for p in lagging[:3]
                ],
            }
        )
    holdings = sum(1 for p in positions if p.holdings_age_days is not None)
    if holdings:
        items.append({"kind": "stale_holdings", "count": holdings})

    if target is None:
        items.append({"kind": "no_target"})
    elif positions:
        rows, model_name = _out_of_band(user_id, portfolio_id)
        if model_name and not target.get("name"):
            target["name"] = model_name
        for row in rows[:_OUT_SHOWN]:
            items.append({"kind": "out_of_band", **row})
        if len(rows) > _OUT_SHOWN:
            items.append({"kind": "out_of_band_more", "count": len(rows) - _OUT_SHOWN})
    return items


def real_portfolios_overview(user_id: str) -> dict[str, Any]:
    from app.services.position_freshness import prices_as_of
    from app.services.real_portfolios import RealPortfolioService
    from app.services.target_models import list_target_models

    service = RealPortfolioService()
    portfolios = list(list_portfolios(user_id, kind="real"))
    accounts = {a["id"]: a for a in list_accounts(user_id)}
    names = {m.id: m.name for m in list_target_models(user_id)}
    names.update(
        {
            str(p["id"]): p["name"]
            for p in list_portfolios(user_id)
            if p.get("kind") != "real"
        }
    )
    end = date.today()
    items = []
    all_positions = []
    for color_index, portfolio in enumerate(portfolios):
        portfolio_id = str(portfolio["id"])
        performance = service.performance(user_id, portfolio_id)
        all_positions.extend(performance.positions)
        transactions = stored_transactions(portfolio_id)
        last = transactions[-1] if transactions else None
        target = _target(portfolio, names)
        account = accounts.get(portfolio.get("account_id"))
        totals = performance.totals
        items.append(
            {
                "id": portfolio_id,
                "name": portfolio["name"],
                # In ordine di creazione, come in tutta la app: il colore.
                "color_index": color_index,
                "description": portfolio.get("description"),
                "account_id": portfolio.get("account_id"),
                "account_name": account["name"] if account else None,
                "cash_shared": performance.cash_shared,
                "target": target,
                "start_date": transactions[0]["trade_date"] if transactions else None,
                "transaction_count": len(transactions),
                "last_transaction": {
                    "type": last["type"],
                    "card_name": last.get("card_name"),
                    "trade_date": last["trade_date"],
                }
                if last
                else None,
                "position_count": len(performance.positions),
                "market_value": totals.market_value,
                "cost_basis": totals.cost_basis,
                "unrealized_pnl": totals.unrealized_pnl,
                "unrealized_pnl_pct": totals.unrealized_pnl_pct,
                "xirr_pct": performance.xirr_pct,
                "one_year": _one_year(user_id, portfolio_id, end)
                if transactions
                else {"return_pct": None, "since": None, "spark": [], "error": None},
                "todo": _todo(user_id, portfolio, performance, target),
            }
        )
    values = [i["market_value"] for i in items if i["market_value"] is not None]
    unrealized = [i["unrealized_pnl"] for i in items if i["unrealized_pnl"] is not None]
    as_of = prices_as_of(all_positions)
    return {
        "portfolios": items,
        "account_count": len({i["account_id"] for i in items if i["account_id"]}),
        # Senza un conto in euro non si crea un portafoglio: la pagina vuota lo dice.
        "euro_account_count": sum(
            1 for a in accounts.values() if (a.get("currency") or "EUR") == "EUR"
        ),
        "market_value": sum(values) if values else None,
        "unrealized_pnl": sum(unrealized) if unrealized else None,
        "prices_as_of": as_of.model_dump() if as_of else None,
    }
