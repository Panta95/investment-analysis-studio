"""Un obiettivo proposto dalle posizioni di oggi di un portafoglio reale.

Le categorie sono quelle del portafoglio (la scelta, se no la predefinita della
scheda), le voci sono le posizioni come le vede il confronto: un gruppo di
equivalenti e' una voce sola, la liquidita' del conto entra se conta nei pesi.
I pesi sono in decimi di punto e sommano a 100 a ogni livello; nessuna banda.
"""

import math

from app.db.connection import transaction
from app.db.portfolios import require_portfolio
from app.schemas.portfolio_organization import GROUP_ORDER
from app.schemas.target_models import (
    CASH_ID,
    ProposalExclusion,
    TargetCategory,
    TargetInstrument,
    TargetProposal,
)
from app.services.errors import ServiceError
from app.services.portfolio_cash import cash_position, with_cash_assignment
from app.services.portfolio_organization import get_organization
from app.services.target_pooling import pool_equivalents


def tenths(values: list[float]) -> list[float]:
    """Le quote di ogni valore in decimi di punto, che sommano esattamente a 100.

    Il resto dell'arrotondamento va alle quote che ne hanno perso di piu'.
    """
    total = sum(values)
    if total <= 0:
        return [0.0 for _ in values]
    raw = [value / total * 1000 for value in values]
    base = [math.floor(share) for share in raw]
    order = sorted(range(len(raw)), key=lambda i: raw[i] - base[i], reverse=True)
    for index in order[: 1000 - sum(base)]:
        base[index] += 1
    return [share / 10 for share in base]


def propose_categories(positions: list[dict], organization):
    """Calcolo puro: (categorie, valore, nomi, esclusi) dalle posizioni."""
    pooled, _ = pool_equivalents(positions, organization)
    assignments = organization.assignments
    excluded: list[ProposalExclusion] = []
    by_category: dict[str, list[dict]] = {}
    for position in pooled:
        value = position.get("market_value")
        label = position.get("card_name") or position["card_id"]
        if value is None:
            excluded.append(ProposalExclusion(label=label, reason="unvalued"))
            continue
        if value <= 0:
            continue
        category = assignments.get(position["card_id"])
        if category not in GROUP_ORDER:
            excluded.append(ProposalExclusion(label=label, reason="unclassified"))
            continue
        by_category.setdefault(category, []).append(position)
    totals = {
        category: sum(p["market_value"] for p in members)
        for category, members in by_category.items()
    }
    weights = dict(zip(totals, tenths(list(totals.values()))))
    categories = []
    for category in GROUP_ORDER:
        members = sorted(
            by_category.get(category, []), key=lambda p: -p["market_value"]
        )
        shares = tenths([p["market_value"] for p in members])
        categories.append(
            TargetCategory(
                category_id=category,
                weight_pct=weights.get(category, 0.0),
                instruments=[
                    TargetInstrument(card_id=p["card_id"], weight_pct=share)
                    for p, share in zip(members, shares)
                ],
            )
        )
    names = {
        p["card_id"]: p.get("card_name") or p["card_id"]
        for members in by_category.values()
        for p in members
    }
    return categories, sum(totals.values()), names, excluded


def propose_target(user_id: str, portfolio_id: str) -> TargetProposal:
    from app.services.real_portfolios import RealPortfolioService

    with transaction():
        portfolio = require_portfolio(portfolio_id, user_id)
        if portfolio["kind"] != "real":
            raise ServiceError(
                "Un obiettivo dalle posizioni parte da un portafoglio reale."
            )
        performance = RealPortfolioService().performance(user_id, portfolio_id)
        cash = cash_position(user_id, portfolio)
        organization = with_cash_assignment(
            get_organization(user_id, portfolio_id).effective(), cash
        )
        positions = [p.model_dump() for p in performance.positions]
        if cash and cash.included:
            positions.append(cash.as_position())
    categories, value, names, excluded = propose_categories(positions, organization)
    if value <= 0:
        raise ServiceError(
            f"{portfolio['name']} non ha posizioni valorizzate da cui partire."
        )
    if CASH_ID in names and cash:
        names[CASH_ID] = cash.label
    return TargetProposal(
        portfolio_id=portfolio_id,
        portfolio_name=portfolio["name"],
        market_value=round(value, 2),
        categories=categories,
        instrument_names=names,
        excluded=excluded,
    )
