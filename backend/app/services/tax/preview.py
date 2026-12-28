"""Read-only operation preview using the same replay as the fiscal register."""

from app.core.application_warnings import diagnostic_warning
from app.db.connection import get_connection
from app.db.instrument_cards import get_instrument_card
from app.services.errors import NotFoundError, ServiceError
from app.services.tax.engine import evaluate
from app.services.tax.profiles import get_profile
from app.services.tax.wallets import (
    baseline_snapshots,
    estimated_fiscal_date,
    today,
    wallet_for_portfolio,
    wallet_inputs,
)


def preview(user_id, portfolio_id, transactions, replace_ids=(), fiscal_dates=()):
    from app.services.real_portfolios import RealPortfolioService

    with get_connection() as c:
        portfolio = c.execute(
            "SELECT * FROM portfolios WHERE id=? AND user_id=? AND kind='real'",
            (portfolio_id, user_id),
        ).fetchone()
        if not portfolio:
            raise NotFoundError("Portafoglio non trovato.")
        wallet_id = wallet_for_portfolio(c, user_id, portfolio_id)
    if not wallet_id:
        return {
            "configured": False,
            "events": [],
            "warnings": [
                diagnostic_warning(
                    "tax_preview.associa_il_portafoglio_a_uno.32dc46",
                    "Associa il portafoglio a uno zainetto in Fiscalità.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            ],
        }
    wallet, rows, *_ = wallet_inputs(user_id, wallet_id, fingerprinted=False)
    allowed = {r["id"] for r in rows if r["portfolio_id"] == portfolio_id}
    if not {tid for tid in replace_ids if tid} <= allowed:
        raise NotFoundError("Operazione da sostituire non trovata.")
    original = {r["id"]: r for r in rows}
    rows = [r for r in rows if r["id"] not in replace_ids]
    draft_ids = []
    for i, payload in enumerate(transactions):
        card = get_instrument_card(payload.card_id)
        if not card or card["instrument_type"] == "index":
            raise ServiceError("Seleziona uno strumento acquistabile.")
        data = RealPortfolioService()._prepare_transaction_data(
            payload.model_dump(mode="json"), card
        )
        doc = get_profile(user_id, payload.card_id)
        tid = f"draft-{i}"
        draft_ids.append(tid)
        previous = original.get(replace_ids[i], {}) if i < len(replace_ids) else {}
        adjustment = previous.get("adjustment", {})
        document_date = (
            fiscal_dates[i].isoformat()
            if i < len(fiscal_dates) and fiscal_dates[i]
            else None
        )
        fiscal_date = (
            adjustment.get("fiscal_date")
            or document_date
            or (
                previous.get("fiscal_date")
                if previous.get("date_source") == "documento"
                else None
            )
            or estimated_fiscal_date(data)[0]
        )
        rows.append(
            {
                **card,
                **data,
                "id": tid,
                "portfolio_id": portfolio_id,
                "card_name": card["name"],
                "account_id": portfolio["account_id"],
                "fiscal_date": fiscal_date,
                "sequence": adjustment.get("sequence", i),
                "profile_document": doc,
                "adjustment": adjustment,
                "include_tax": True,
                "created_at": previous.get("created_at", f"draft-{i:06}"),
                "simulated": True,
                "date_source": "negoziazione (anteprima)",
                "warnings": [],
            }
        )
    # A trade entered today settles in two days: evaluating at today would
    # leave out the very operation being previewed.
    as_of = max([today(), *(r["fiscal_date"] for r in rows if r["id"] in draft_ids)])
    state, *_ = evaluate(
        rows,
        baseline_snapshots(wallet),
        as_of,
        wallet["confirmed_zero"],
    )
    return {
        "configured": True,
        "automatic": wallet["automatic"],
        "wallet_id": wallet["id"],
        "events": [e for e in state["events"] if e["id"] in draft_ids],
        "incomplete": state["incomplete"],
        "warnings": state["warnings"],
    }
