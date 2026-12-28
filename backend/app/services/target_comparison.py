"""Il confronto fra un portafoglio reale e il suo target: righe, bande e avvisi."""

from app.core.application_warnings import diagnostic_warning
from app.db.connection import transaction
from app.db.portfolios import require_portfolio
from app.schemas.portfolio_organization import GROUP_ORDER
from app.schemas.target_models import (
    CASH_ID,
    LEVERAGED_ID,
    ComparisonRow,
    TargetComparison,
)
from app.services.errors import ServiceError
from app.services.exposure import (
    effective_allocation,
    financing_ratio,
)
from app.services.portfolio_cash import (
    cash_position,
    with_cash_assignment,
)
from app.services.portfolio_organization import get_organization
from app.services.target_models import LABELS, effective_band, portfolio_target
from app.services.target_pooling import (
    canonical_model,
    canonical_weights,
    pool_equivalents,
    pool_government_bonds,
)
from app.services.target_weights import (
    active_model_weights,
    card_name,
    flatten,
    is_member,
    leverage_plan,
)


def build_comparison(
    portfolio_id, positions, organization, model=None, instrument_model=None
):
    """Pure calculation. Unknown valuations never become zero or an in-band signal."""
    refs = organization.equivalents
    model = canonical_model(model, refs)
    member_names = {p["card_id"]: p.get("card_name") for p in positions}
    positions, _ = pool_equivalents(positions, organization)
    positions, organization, _ = pool_government_bonds(positions, organization, model)
    warnings = []
    nodes, targets = flatten(model)
    instrument_model_weights = {}
    if instrument_model:
        instrument_model_weights = canonical_weights(
            active_model_weights(instrument_model), refs
        )
        if instrument_model_weights:
            targets = _instrument_targets(instrument_model_weights, positions)
        else:
            warnings.append(
                diagnostic_warning(
                    "target_models.il_modello_a_strumenti_non.d3e27d",
                    "Il modello a strumenti non ha pesi attivi: confronto non disponibile.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            )

    exposure = bool(model and model.measure == "exposure")
    plan = (
        leverage_plan(model, positions, organization.assignments) if exposure else None
    )
    for problem in plan.problems if plan else []:
        warnings.append(
            diagnostic_warning(
                "target_models.quota_a_leva_non_realizzabile",
                problem,
                entity_type="portfolio",
                entity_id=portfolio_id,
            )
        )
    context = _Comparison(positions, organization.assignments, plan)
    rows = []
    if plan:
        rows.append(_leveraged_sleeve(context, model, nodes, targets))
    for category in [*organization.group_order, "unclassified"]:
        rows.append(
            _category_row(context, category, model, nodes, instrument_model_weights)
        )
    names = (
        (model.instrument_names if model else {})
        | {
            p["card_id"]: p.get("card_name") or p["card_id"]
            for p in (instrument_model or {}).get("positions", [])
        }
        | {ref.id: ref.name for ref in refs}
    )
    groups = {ref.id: ref for ref in refs}
    for card_id in dict.fromkeys([*context.held, *targets]):
        rows.append(
            _instrument_row(
                context,
                portfolio_id,
                card_id,
                targets.get(card_id, (None, None, None, None)),
                bool(instrument_model),
                names.get(card_id, card_id),
                [
                    member_names.get(c) or card_name(c, {})
                    for c in groups[card_id].card_ids
                ]
                if card_id in groups
                else None,
            )
        )
    warnings += _comparison_warnings(context, portfolio_id)
    total = context.total
    return TargetComparison(
        portfolio_id=portfolio_id,
        model_id=model.id if model else (instrument_model or {}).get("id"),
        model_name=model.name if model else (instrument_model or {}).get("name"),
        model_kind="categories"
        if model
        else "instruments"
        if instrument_model
        else None,
        model_revision=model.revision if model else None,
        **(
            _exposure_summary(plan, context.held, total, model)
            if plan and context.evaluable
            else {}
        ),
        measure="exposure" if exposure else "capital",
        total_market_value=total,
        complete=context.complete,
        rows=_ordered_rows(rows, organization, plan),
        warnings=warnings,
    )


def _instrument_targets(weights, positions):
    """Un modello a strumenti: ogni peso vale sul portafoglio, i non previsti a zero."""
    held = [p["card_id"] for p in positions]
    return {
        key: (weights.get(key, 0.0), weights.get(key, 0.0), None, None)
        for key in dict.fromkeys([*weights, *held])
    }


class _Comparison:
    """Valori del portafoglio e regole di appartenenza di un confronto."""

    def __init__(self, positions, assignments, plan):
        self.positions = positions
        self.held = {p["card_id"]: p for p in positions}
        self.assignments = assignments
        self.plan = plan
        self.leveraged = plan.leveraged_cards if plan else set()
        self.total = sum(p["market_value"] or 0 for p in positions)
        self.complete = all(p["market_value"] is not None for p in positions)
        self.evaluable = self.complete and self.total > 0

    def member(self, category, card_id):
        if category == LEVERAGED_ID:
            return card_id in self.leveraged
        return card_id not in self.leveraged and is_member(
            self.assignments, category, card_id
        )

    def members_value(self, category):
        members = [p for p in self.positions if self.member(category, p["card_id"])]
        known = [p["market_value"] for p in members if p["market_value"] is not None]
        return (sum(known) if known or not members else None), len(known) != len(
            members
        )

    def category_value(self, category):
        value, partial = self.members_value(category)
        if not self.plan or category == LEVERAGED_ID:
            return value, partial
        # In esposizione la categoria conta anche cio' che vi portano gli
        # strumenti a leva: NTSG mette il 90% del suo valore nell'azionario e il
        # 60% nell'obbligazionario.
        for card_id in self.leveraged:
            position = self.held.get(card_id)
            share = self.plan.shares.get(card_id, {}).get(category, 0.0)
            if position is None or share <= 0:
                continue
            if position["market_value"] is None:
                partial = True
                continue
            value = (value or 0.0) + position["market_value"] * share
        return value, partial

    def category_row(self, category, **extra):
        value, partial = self.category_value(category)
        return ComparisonRow(
            id=category,
            kind="category",
            label=LABELS[category],
            category_id=category,
            market_value=value,
            portfolio_pct=_percentage(value, self.total),
            actual_pct=_percentage(value, self.total),
            partial=partial,
            **extra,
        )

    def decorate(self, row, target, global_target, tolerances, valid=True):
        row.target_pct = target
        row.target_portfolio_pct = global_target
        row.tolerance_pp, row.tolerance_rel_pct = tolerances or (None, None)
        if target is None:
            return row
        tolerance, row.band_source = effective_band(
            target, row.tolerance_pp, row.tolerance_rel_pct
        )
        row.band_pp = tolerance
        row.lower_pct = max(0, target - tolerance) if tolerance is not None else None
        row.upper_pct = min(100, target + tolerance) if tolerance is not None else None
        if self.evaluable and valid:
            row.delta_value = self.total * global_target / 100 - (row.market_value or 0)
        if not self.evaluable or row.actual_pct is None or not valid:
            row.status = "unavailable" if valid else "mismatch"
            return row
        row.drift_pp = row.actual_pct - target
        if tolerance is None:
            row.status = "no_band"
        elif row.actual_pct < row.lower_pct - 1e-9:
            row.status = "below"
        elif row.actual_pct > row.upper_pct + 1e-9:
            row.status = "above"
        else:
            row.status = "within"
        return row


def _percentage(value, denominator):
    return (
        value / denominator * 100
        if value is not None and denominator and denominator > 0
        else None
    )


def _leveraged_sleeve(context, model, nodes, targets):
    """Riga della quota a leva; porta i target degli strumenti sul portafoglio."""
    plan = context.plan
    row = context.category_row(LEVERAGED_ID)
    for card_id, local in plan.local.items():
        targets[card_id] = (local, plan.weights.get(card_id, 0.0), None, LEVERAGED_ID)
    for item in model.leveraged:
        targets[item.card_id] = (
            item.weight_pct,
            plan.weights.get(item.card_id, 0.0),
            (item.tolerance_pp, item.tolerance_rel_pct),
            LEVERAGED_ID,
        )
    for card_id, (local, _, tolerance, category) in list(targets.items()):
        if category in nodes:
            residual = plan.residual.get(category, 0.0)
            targets[card_id] = (local, residual * local / 100, tolerance, category)
    return context.decorate(row, plan.sleeve_pct, plan.sleeve_pct, None)


def _category_row(context, category, model, nodes, instrument_model_weights):
    node = nodes.get(category)
    # Omitted categories have a zero target.
    target = 0.0 if model and category in GROUP_ORDER else None
    tolerance = free = None
    if node:
        target = node.weight_pct
        tolerance = (node.tolerance_pp, node.tolerance_rel_pct)
        free = max(0, 100 - sum(i.weight_pct for i in node.instruments))
    elif instrument_model_weights:
        target = sum(
            w
            for key, w in instrument_model_weights.items()
            if context.member(category, key)
        )
    row = context.category_row(category, free_pct=free)
    return context.decorate(row, target, target, tolerance)


def _instrument_row(
    context, portfolio_id, card_id, target_entry, on_portfolio, name, members
):
    position = context.held.get(card_id)
    value = position["market_value"] if position else 0
    actual_category = (
        LEVERAGED_ID
        if card_id in context.leveraged
        else context.assignments.get(card_id, "unclassified")
    )
    target, global_target, tolerance, target_category = target_entry
    category = actual_category if position else target_category or actual_category
    local_category = target_category or category
    # Legacy targets refer directly to the portfolio; category targets are
    # conditional. In esposizione il denominatore e' la parte della categoria
    # senza leva: e' quella che gli strumenti della categoria riempiono.
    denominator = (
        context.total if on_portfolio else context.members_value(local_category)[0]
    )
    mismatch = bool(
        position and target_category and not context.member(target_category, card_id)
    )
    row = ComparisonRow(
        id=card_id,
        kind="instrument",
        label=(position or {}).get("card_name") or name,
        parent_id=category,
        category_id=category,
        is_cash=card_id == CASH_ID,
        is_group=members is not None,
        members=members or [],
        market_value=value,
        portfolio_pct=_percentage(value, context.total),
        actual_pct=None if mismatch else _percentage(value, denominator),
        denominator="Portafoglio" if on_portfolio else LABELS[local_category],
        partial=value is None,
        warning=diagnostic_warning(
            "target_models.il_modello_prevede_ma_lo.2266b7",
            f"Il modello prevede {LABELS[target_category]}, ma lo strumento è in {LABELS[actual_category]}. Correggi la classificazione o il modello.",
            entity_type="portfolio",
            entity_id=portfolio_id,
        )
        if mismatch
        else None,
    )
    return context.decorate(row, target, global_target, tolerance, not mismatch)


def _ordered_rows(rows, organization, plan):
    """Categorie prima degli strumenti, ciascuno nell'ordine scelto dall'utente."""
    category_rows = [r for r in rows if r.kind == "category"]
    if plan:
        sleeve = [r for r in category_rows if r.id == LEVERAGED_ID]
        if not sleeve[0].market_value and not plan.sleeve_pct:
            category_rows.remove(sleeve[0])
            sleeve = []
        category_rows = sleeve + [r for r in category_rows if r.id != LEVERAGED_ID]
    instrument_rows = [r for r in rows if r.kind == "instrument"]
    if organization.category_sort == "weight":
        category_rows = (
            [r for r in category_rows if r.id == LEVERAGED_ID]
            + sorted(
                (
                    r
                    for r in category_rows
                    if r.id not in ("unclassified", LEVERAGED_ID)
                ),
                key=lambda r: -(r.portfolio_pct or 0),
            )
            + [r for r in category_rows if r.id == "unclassified"]
        )
    if organization.position_sort == "name":
        instrument_rows.sort(key=lambda r: (r.label.casefold(), r.id))
    else:
        instrument_rows.sort(
            key=lambda r: (
                r.market_value is None,
                (r.market_value or 0)
                * (1 if organization.position_sort == "asc" else -1),
                r.label.casefold(),
                r.id,
            )
        )
    return category_rows + instrument_rows


def _comparison_warnings(context, portfolio_id):
    warnings = []
    if not context.complete:
        warnings.append(
            diagnostic_warning(
                "target_models.valorizzazione_parziale_barre_sui_soli.a265ed",
                "Valorizzazione parziale: barre sui soli valori disponibili. Scostamenti e bande non valutabili finché mancano prezzi o cambi.",
                entity_type="portfolio",
                entity_id=portfolio_id,
            )
        )
    elif context.total <= 0:
        warnings.append(
            diagnostic_warning(
                "target_models.il_totale_degli_strumenti_zero.bddf86",
                "Il totale degli strumenti è zero: pesi e bande non valutabili.",
                entity_type="portfolio",
                entity_id=portfolio_id,
            )
        )
    if any(
        p["card_id"] not in context.assignments
        and p["card_id"] not in context.leveraged
        for p in context.positions
    ):
        warnings.append(
            diagnostic_warning(
                "target_models.sono_presenti_strumenti_da_classificare.7e3620",
                "Sono presenti strumenti da classificare: assegnali alle categorie per confrontare correttamente il target.",
                entity_type="portfolio",
                entity_id=portfolio_id,
            )
        )
    return warnings


def _exposure_summary(plan, held, total, model) -> dict:
    """Leva attuale e obiettivo, come esposizione e finanziamento sul portafoglio."""
    financing = 0.0
    for card_id in plan.leveraged_cards:
        position = held.get(card_id)
        allocation = effective_allocation(card_id)
        if position is None or allocation is None:
            continue
        financing += (position["market_value"] or 0.0) * financing_ratio(allocation)
    financing_pct = financing / total * 100
    target_exposure = sum(c.weight_pct for c in model.categories)
    return {
        "financing_pct": financing_pct,
        "target_financing_pct": plan.financing,
        "exposure_pct": 100 + financing_pct,
        "target_exposure_pct": target_exposure,
    }


def get_comparison(user_id: str, portfolio_id: str) -> TargetComparison:
    from app.services.real_portfolios import RealPortfolioService

    with transaction():
        portfolio = require_portfolio(portfolio_id, user_id)
        if portfolio["kind"] != "real":
            raise ServiceError("Il confronto target richiede un portafoglio reale.")
        performance = RealPortfolioService().performance(user_id, portfolio_id)
        cash = cash_position(user_id, portfolio)
        organization = with_cash_assignment(
            get_organization(user_id, portfolio_id).effective(), cash
        )
        model, instrument_model = portfolio_target(user_id, portfolio)
        positions = [p.model_dump() for p in performance.positions]
        if cash and cash.included:
            positions.append(cash.as_position())
        comparison = build_comparison(
            portfolio_id, positions, organization, model, instrument_model
        )
        if cash:
            comparison.cash_value = cash.value
            comparison.cash_included = cash.included
            if cash.warning:
                comparison.warnings.append(cash.warning)
        return comparison
