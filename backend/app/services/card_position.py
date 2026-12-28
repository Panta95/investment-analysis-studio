"""La tua posizione in uno strumento, sommata su tutti i tuoi portafogli reali.

E' la card "La tua posizione" della Panoramica di una scheda: lo stesso estratto
conto del Patrimonio (non realizzato in evidenza, realizzato netto diviso in
vendite, cedole e dividendi), ma per uno strumento solo. I numeri vengono dalla
performance di ogni portafoglio, non da un calcolo nuovo: la stessa posizione
deve valere lo stesso qui e nella pagina del portafoglio.
"""

from __future__ import annotations

from typing import Any

from app.db.connection import get_connection
from app.services.real_portfolios import RealPortfolioService

_SUMMED = (
    "quantity",
    "cost_basis",
    "realized_pnl",
    "dividends",
    "coupons",
    "accrued_interest",
    "taxes_paid",
)


def card_position(user_id: str, card_id: str) -> dict[str, Any]:
    """Posizione aperta e chiusa dello strumento nei portafogli reali dell'utente."""
    with get_connection() as connection:
        portfolios = connection.execute(
            """
            SELECT DISTINCT p.id, p.name
            FROM portfolios p
            JOIN portfolio_transactions t ON t.portfolio_id = p.id
            WHERE p.user_id = ? AND p.kind = 'real' AND t.card_id = ?
            ORDER BY p.name
            """,
            (user_id, card_id),
        ).fetchall()
    service = RealPortfolioService()
    parts: list[dict[str, Any]] = []
    for portfolio in portfolios:
        performance = service.performance(user_id, portfolio["id"])
        for position in [*performance.positions, *performance.closed_positions]:
            if position.card_id != card_id:
                continue
            parts.append(
                dict(
                    portfolio_id=portfolio["id"],
                    portfolio_name=portfolio["name"],
                    open=position.quantity > 0,
                    **position.model_dump(),
                )
            )
    total: dict[str, Any] = {key: 0.0 for key in _SUMMED}
    for part in parts:
        for key in _SUMMED:
            total[key] += float(part.get(key) or 0)
    open_parts = [part for part in parts if part["open"]]
    values = [part.get("market_value") for part in open_parts]
    total["market_value"] = (
        None if any(value is None for value in values) else sum(values)
    )
    total["unrealized_pnl"] = (
        None
        if total["market_value"] is None
        else total["market_value"] - total["cost_basis"]
    )
    total["unrealized_pnl_pct"] = (
        total["unrealized_pnl"] / total["cost_basis"] * 100
        if total["unrealized_pnl"] is not None and total["cost_basis"]
        else None
    )
    # Il prezzo medio (nella valuta e nell'unita' del prezzo) pesato sulle quote:
    # le parti hanno la stessa scheda, quindi la stessa valuta.
    weighted = [
        (part["quantity"], part["avg_price"])
        for part in open_parts
        if part.get("avg_price") is not None and part["quantity"]
    ]
    quantity = sum(q for q, _ in weighted)
    total["avg_price"] = (
        sum(q * p for q, p in weighted) / quantity if quantity else None
    )
    total = {
        key: round(value, 6 if key in {"quantity", "avg_price"} else 2)
        if isinstance(value, float)
        else value
        for key, value in total.items()
    }
    return dict(
        card_id=card_id,
        held=bool(open_parts),
        traded=bool(parts),
        total=total,
        portfolios=[
            dict(
                portfolio_id=part["portfolio_id"],
                portfolio_name=part["portfolio_name"],
                open=part["open"],
                quantity=part["quantity"],
                market_value=part.get("market_value"),
            )
            for part in parts
        ],
    )
