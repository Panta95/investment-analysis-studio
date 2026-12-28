"""I pesi che un target chiede a ogni strumento, e la quota a leva di un target in esposizione."""

from dataclasses import dataclass, field
from typing import Literal

from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import enabled_positions
from app.schemas.portfolio_organization import GROUP_ORDER
from app.schemas.target_models import (
    GOVT_ID,
    PLACEHOLDER_IDS,
)
from app.services.errors import ServiceError
from app.services.exposure import (
    category_shares,
    effective_allocation,
    financing_ratio,
)
from app.services.target_models import LABELS
from app.services.target_pooling import (
    canonical_model,
    canonical_weights,
    pool_equivalents,
    pool_government_bonds,
)


def flatten(model):
    """Instrument targets are local to their category, with a derived global weight."""
    nodes = {}
    targets = {}
    for node in model.categories if model else []:
        nodes[node.category_id] = node
        for item in node.instruments:
            targets[item.card_id] = (
                item.weight_pct,
                node.weight_pct * item.weight_pct / 100,
                (item.tolerance_pp, item.tolerance_rel_pct),
                node.category_id,
            )
    return nodes, targets


#: Sotto il centesimo di punto non e' leva: e' arrotondamento.
_EPS = 0.000001


@dataclass
class LeveragePlan:
    """Come un target in esposizione si traduce in capitale.

    Il finanziamento obiettivo F e' cio' che le categorie chiedono oltre il 100%.
    Lo porta la quota a leva: S = F / somma(r_m * l_m), con r_m il peso di ogni
    strumento nella quota e l_m il suo finanziamento per euro di capitale (0,5 per
    NTSG). Cio' che la quota espone si toglie dalle categorie, e il resto -- il
    residuo -- lo riempiono gli strumenti senza leva, come in un target in
    capitale. Per costruzione i residui sommano a 100 - S.
    """

    #: Finanziamento obiettivo, in percentuale del portafoglio.
    financing: float = 0.0
    #: Capitale della quota a leva (S), in percentuale del portafoglio.
    sleeve_pct: float = 0.0
    #: Peso di ogni strumento a leva sul portafoglio (W_m) e dentro la quota.
    weights: dict[str, float] = field(default_factory=dict)
    local: dict[str, float] = field(default_factory=dict)
    #: Quanto resta da riempire in ogni categoria, sul portafoglio.
    residual: dict[str, float] = field(default_factory=dict)
    #: Le schede a leva, possedute o previste: nelle categorie non contano.
    leveraged_cards: set[str] = field(default_factory=set)
    #: Quote per categoria degli strumenti a leva, in frazione del capitale.
    shares: dict[str, dict[str, float]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def card_name(card_id, names):
    return (
        names.get(card_id)
        or (get_instrument_card(card_id) or {}).get("name")
        or card_id
    )


def leverage_plan(model, positions, assignments) -> LeveragePlan:
    plan = LeveragePlan()
    targets = {c.category_id: c.weight_pct for c in model.categories}
    plan.financing = max(0.0, sum(targets.values()) - 100)
    values = {
        p["card_id"]: float(p["market_value"] or 0)
        for p in positions
        if p["card_id"] not in PLACEHOLDER_IDS
    }
    names = dict(model.instrument_names) | {
        p["card_id"]: p.get("card_name") or p["card_id"] for p in positions
    }
    allocations = _leveraged_allocations(plan, model, values)
    mix = _sleeve_mix(plan, model, values)
    _leveraged_shares(plan, allocations, assignments, names)

    plan.residual = {c: targets.get(c, 0.0) for c in GROUP_ORDER}
    if plan.financing <= _EPS:
        plan.weights = {c: 0.0 for c in plan.leveraged_cards}
        return plan
    if not mix:
        leverage = f"{plan.financing:.2f}".replace(".", ",")
        plan.problems.append(
            f"Il target chiede un finanziamento del {leverage}% ma non c'è uno "
            "strumento a leva: indicalo nella quota a leva, oppure acquistane uno."
        )
        return plan
    if not _size_sleeve(plan, mix, allocations):
        return plan
    _subtract_sleeve(plan, targets)
    return plan


def _leveraged_allocations(plan, model, values):
    """Le ripartizioni degli strumenti della quota e dei posseduti; segna quelli a leva."""
    allocations = {}
    for card_id in dict.fromkeys([*(i.card_id for i in model.leveraged), *values]):
        allocation = effective_allocation(card_id)
        allocations[card_id] = allocation
        if allocation is not None and allocation.leveraged:
            plan.leveraged_cards.add(card_id)
    return allocations


def _sleeve_mix(plan, model, values):
    """Come si divide la quota a leva: quella del target, o il valore dei posseduti."""
    listed = {i.card_id: i.weight_pct / 100 for i in model.leveraged}
    plan.leveraged_cards |= set(listed)
    if listed:
        return listed
    held = {c: values[c] for c in plan.leveraged_cards if values.get(c, 0) > 0}
    subtotal = sum(held.values())
    return {c: v / subtotal for c, v in held.items()} if subtotal > 0 else {}


def _leveraged_shares(plan, allocations, assignments, names):
    """Le quote per categoria di ogni strumento a leva, o il motivo per cui mancano."""
    for card_id in plan.leveraged_cards:
        allocation = allocations.get(card_id)
        if allocation is None or not allocation.leveraged:
            plan.problems.append(
                f"{card_name(card_id, names)}: manca una ripartizione con il "
                "finanziamento. Aggiorna le holdings o scrivila sulla scheda."
            )
            continue
        home = assignments.get(card_id, "unclassified")
        shares = category_shares(allocation, home)
        if "unclassified" in shares:
            plan.problems.append(
                f"{card_name(card_id, names)}: classifica lo strumento, perché la "
                "quota 'Altro' della sua ripartizione va nella sua categoria."
            )
        plan.shares[card_id] = shares


def _size_sleeve(plan, mix, allocations) -> bool:
    """S = F / somma(r_m * l_m) e i pesi W_m; False se il mix non finanzia nulla."""
    denominator = sum(
        r * financing_ratio(allocations[c])
        for c, r in mix.items()
        if allocations.get(c) is not None
    )
    if denominator <= _EPS:
        return False
    plan.sleeve_pct = plan.financing / denominator
    if plan.sleeve_pct > 100 + _EPS:
        share = f"{plan.sleeve_pct:.1f}".replace(".", ",")
        plan.problems.append(
            f"Per questa leva servirebbe il {share}% del capitale negli strumenti "
            "a leva: più dell'intero portafoglio. Abbassa le categorie."
        )
    plan.local = {c: r * 100 for c, r in mix.items()}
    plan.weights = {c: 0.0 for c in plan.leveraged_cards} | {
        c: plan.sleeve_pct * r for c, r in mix.items()
    }
    return True


def _subtract_sleeve(plan, targets):
    """Toglie dalle categorie cio' che la quota a leva espone; avvisa se le supera."""
    for card_id, weight in plan.weights.items():
        for category, share in plan.shares.get(card_id, {}).items():
            if category in plan.residual:
                plan.residual[category] -= weight * share
    for category, residual in plan.residual.items():
        if residual < -0.01:
            reached = targets.get(category, 0.0) - residual
            plan.problems.append(
                f"La quota a leva porta {LABELS[category]} al {reached:.1f}%".replace(
                    ".", ","
                )
                + f", oltre il target del {targets.get(category, 0.0):g}%: "
                "alza la categoria, o scegli strumenti a leva diversi."
            )


def active_model_weights(instrument_model):
    """Active instrument weights of a traditional model, normalised to 100."""
    active = enabled_positions(instrument_model)
    weight_sum = sum(p.get("weight_pct") or 0 for p in active)
    if weight_sum <= 0:
        return {}
    return {
        str(p["card_id"]): (p.get("weight_pct") or 0) / weight_sum * 100 for p in active
    }


def is_member(assignments, category, card_id):
    return assignments.get(card_id, "unclassified") == category


@dataclass
class TargetWeights:
    """Per-instrument target weights on the whole portfolio, summing to 100."""

    model_id: str
    model_name: str
    model_kind: Literal["categories", "instruments"]
    weights: dict[str, float]
    names: dict[str, str]


def card_weights(
    positions, organization, model=None, instrument_model=None, expand_government=True
) -> TargetWeights:
    """Turn the associated target into one weight per instrument, ready to act on.

    A traditional model already has them. A categories model has them only for the
    instruments it lists: the free share of a final category goes to the instruments
    held there and not listed, in proportion to their current value. Their mix is the
    user's choice, and the rebalance keeps it instead of inventing another one.

    Where the model cannot say how much to hold, there is no advice: a free share with
    nothing held to fill it, or a holding without a category. A wrong weight leads to
    buying the wrong thing, which is worse than no advice. Valuations must be complete.

    The Titoli di stato entry is filled by the government bonds held, like a free
    share; with expand_government=False its weight stays on GOVT_ID, for whoever
    plans the purchase in euro.
    """
    refs = organization.equivalents if organization is not None else []
    if instrument_model is not None:
        return _instrument_model_card_weights(instrument_model, refs)
    if model is None:
        raise ServiceError(
            "Il portafoglio non ha un modello obiettivo: sceglilo in Posizioni, "
            "nel pannello Pesi e target."
        )

    held_names = {p["card_id"]: p.get("card_name") or p["card_id"] for p in positions}
    model = canonical_model(model, refs)
    positions, _ = pool_equivalents(positions, organization)
    positions, organization, government = pool_government_bonds(
        positions, organization, model
    )
    assignments = organization.assignments
    nodes, targets = flatten(model)
    weights = {card_id: target[1] for card_id, target in targets.items()}
    values = {p["card_id"]: float(p["market_value"] or 0) for p in positions}
    # In capitale ogni categoria si riempie per il suo target; in esposizione per
    # cio' che resta dopo la quota a leva.
    base = {category: node.weight_pct for category, node in nodes.items()}
    leveraged: set[str] = set()
    if model.measure == "exposure":
        plan = leverage_plan(model, positions, assignments)
        if plan.problems:
            raise ServiceError(" ".join(plan.problems))
        leveraged = plan.leveraged_cards
        base = {category: plan.residual.get(category, 0.0) for category in nodes}
        weights = {
            card_id: base[target[3]] * target[0] / 100
            for card_id, target in targets.items()
        } | plan.weights

    _require_classified(model, positions, targets, assignments, leveraged)
    free_members = {
        card_id: value
        for card_id, value in values.items()
        if card_id not in targets and card_id not in leveraged
    }
    weights |= _free_share_weights(model, nodes, base, free_members, assignments)
    if expand_government and GOVT_ID in weights:
        weights |= _government_weights(model, weights.pop(GOVT_ID), government)

    names = dict(model.instrument_names) | held_names | {r.id: r.name for r in refs}
    return TargetWeights(model.id, model.name, "categories", weights, names)


def _require_classified(model, positions, targets, assignments, leveraged):
    """Una posizione senza categoria ne' peso proprio non ha un peso obiettivo."""
    unclassified = [
        p.get("card_name") or p["card_id"]
        for p in positions
        if p["card_id"] not in targets
        and p["card_id"] not in assignments
        and p["card_id"] not in leveraged
    ]
    if unclassified:
        raise ServiceError(
            f"Da classificare: {', '.join(sorted(unclassified))}. Senza una categoria "
            f"il target '{model.name}' non dice quanto tenerne: assegnala in Posizioni."
        )


def _free_share_weights(model, nodes, base, free_members, assignments):
    """La quota libera di ogni categoria, divisa fra i posseduti non elencati."""
    weights = {}
    empty = []
    for category, node in nodes.items():
        free = base[category] * max(
            0, 100 - sum(i.weight_pct for i in node.instruments)
        )
        free /= 100
        if free <= 1e-9:
            continue
        members = {
            card_id: value
            for card_id, value in free_members.items()
            if is_member(assignments, category, card_id)
        }
        subtotal = sum(members.values())
        if subtotal <= 0:
            share = f"{free:.2f}".replace(".", ",")
            empty.append(f"{LABELS[category]} ({share}%)")
            continue
        for card_id, value in members.items():
            weights[card_id] = free * value / subtotal
    if empty:
        raise ServiceError(
            f"Il target '{model.name}' lascia libera una quota senza strumenti da "
            f"comprare: {', '.join(empty)}. Indica gli strumenti nel target, oppure "
            "acquistane uno della categoria: la quota libera si divide fra quelli "
            "posseduti."
        )
    return weights


def _government_weights(model, weight, government):
    """La voce Titoli di stato, divisa fra quelli posseduti in proporzione al valore."""
    held = {c: v for c, v in government.items() if v and v > 0}
    subtotal = sum(held.values())
    if weight > 1e-9 and subtotal <= 0:
        share = f"{weight:.2f}".replace(".", ",")
        raise ServiceError(
            f"Il target '{model.name}' prevede titoli di stato ({share}%), ma il "
            "portafoglio non ne possiede: acquistane uno, e la voce si dividerà "
            "fra quelli posseduti."
        )
    return {card_id: weight * value / subtotal for card_id, value in held.items()}


def _instrument_model_card_weights(instrument_model, refs=()) -> TargetWeights:
    name = instrument_model.get("name")
    if str(instrument_model.get("kind")) == "real":
        raise ServiceError(
            "Un portafoglio reale non puo' fare da modello: e' fatto di operazioni, "
            "non di pesi obiettivo."
        )
    if str(instrument_model.get("allocation_mode")) != "weight":
        raise ServiceError(
            f"'{name}' e' definito a quote, non a pesi: non ha "
            "un'allocazione obiettivo da cui ricavare un riallineamento."
        )
    weights = active_model_weights(instrument_model)
    if not weights:
        if instrument_model.get("positions") and not enabled_positions(
            instrument_model
        ):
            raise ServiceError(
                f"'{name}' ha tutte le posizioni spente: riaccendine almeno una."
            )
        raise ServiceError(f"'{name}' non ha pesi impostati: completa il modello.")
    names = {
        str(p["card_id"]): str(p.get("card_name") or p["card_id"])
        for p in enabled_positions(instrument_model)
    } | {ref.id: ref.name for ref in refs}
    return TargetWeights(
        str(instrument_model["id"]),
        str(name),
        "instruments",
        canonical_weights(weights, refs),
        names,
    )
