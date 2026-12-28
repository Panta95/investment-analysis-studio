"""Stati del portafoglio scritti a mano e il piano per portarli al target.

E' la gestione semplificata dei profili gestiti: niente operazioni, prezzi di carico
o storico. Uno stato dice cosa c'e' a una data -- strumenti, quote e liquidita' --
e si valuta ai prezzi di oggi e a quelli della sua data. Scelto un target, il piano dice cosa vendere e cosa
comprare, e quando. Quando le cose sono andate diversamente, si scrive un nuovo
stato e si rifa' il conto da li'.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from app.core.application_warnings import diagnostic_warning
from app.db import portfolio_states as db
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import get_portfolio
from app.schemas.equivalents import EquivalentRef
from app.schemas.portfolio_organization import PortfolioOrganization
from app.schemas.portfolio_states import (
    PlanGroup,
    PlanRow,
    PlanSchedule,
    PortfolioState,
    PortfolioStateUpdate,
    PortfolioStateValues,
    StateRow,
    TransitionPlan,
)
from app.schemas.target_models import (
    CASH_CATEGORY,
    CASH_ID,
    GOVT_ID,
    GOVT_LABEL,
    TargetInstrument,
    TargetMeasure,
    TargetModel,
)
from app.services.equivalent_trades import check_choices
from app.services.equivalents import load_refs, member_map
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.exposure import CLASS_CATEGORIES, effective_allocation
from app.services.target_models import LABELS, get_target_model
from app.services.target_pooling import canonical_model, government_bond
from app.services.target_weights import card_weights
from app.services.transition_math import Holding, Schedule, plan_transition
from app.services.unit_values import UnitValue, unit_value

_CENT = 0.005


def list_states(user_id: str) -> list[PortfolioState]:
    return [get_state(user_id, state_id) for state_id in db.list_state_ids(user_id)]


def get_state(user_id: str, state_id: str) -> PortfolioState:
    return _valued(_stored(user_id, state_id))[0]


def save_state(
    user_id: str, payload: PortfolioStateValues, state_id: str | None = None
) -> PortfolioState:
    for row in payload.rows:
        card = get_instrument_card(row.card_id)
        if card is None or card.get("instrument_type") == "index":
            raise ServiceError(
                "Scegli strumenti presenti nel catalogo, esclusi gli indici."
            )
    values = {
        "as_of": payload.as_of.isoformat(),
        "note": payload.note,
        "cash": payload.cash,
        "rows": [row.model_dump() for row in payload.rows],
    }
    if state_id is not None:
        _stored(user_id, state_id)
    expected = (
        payload.expected_revision if isinstance(payload, PortfolioStateUpdate) else None
    )
    saved = db.save_state(user_id, values, state_id, expected)
    if saved is None:
        raise ConflictError(
            "Lo stato è cambiato in un’altra scheda. Ricarica i valori salvati.",
            code="state_revision",
        )
    return get_state(user_id, saved)


def delete_state(user_id: str, state_id: str, expected_revision: int) -> None:
    _stored(user_id, state_id)
    if not db.delete_state(user_id, state_id, expected_revision):
        raise ConflictError(
            "Lo stato è cambiato. Ricarica prima di eliminarlo.",
            code="state_revision",
        )


def _stored(user_id: str, state_id: str) -> dict:
    stored = db.get_state(user_id, state_id)
    if stored is None:
        raise NotFoundError("Stato del portafoglio non trovato.")
    return stored


def _amount(quantity: float, unit: UnitValue | None) -> float | None:
    return round(quantity * unit.value, 2) if unit and unit.value is not None else None


def _total(values: list[float | None]) -> float | None:
    """La somma, o None se ne manca una: un totale parziale non e' un totale."""
    if any(v is None for v in values):
        return None
    return round(sum(v for v in values if v is not None), 2)


def _valued(stored: dict) -> tuple[PortfolioState, dict[str, UnitValue]]:
    rows = []
    units = {}
    as_of = date.fromisoformat(stored["as_of"])
    # Oggi o nel futuro la data dello stato non ha prezzi diversi da quelli di oggi.
    past = as_of < date.today()
    for item in stored["rows"]:
        unit = unit_value(item["card_id"])
        dated = unit_value(item["card_id"], as_of) if past else unit
        card = unit.card if unit else {}
        units[item["card_id"]] = unit
        quantity = float(item["quantity"])
        rows.append(
            StateRow(
                card_id=item["card_id"],
                card_name=card.get("name") or item["card_id"],
                isin=card.get("isin"),
                instrument_type=card.get("instrument_type"),
                currency=card.get("currency"),
                quantity=quantity,
                category_id=item.get("category_id"),
                default_category=card.get("default_category"),
                price=unit.price if unit else None,
                price_date=unit.price_date if unit else None,
                price_is_live=bool(unit and unit.is_live),
                unit_value=unit.value if unit else None,
                market_value=_amount(quantity, unit),
                warning=unit.warning if unit else None,
                as_of_price=dated.price if dated else None,
                as_of_price_date=dated.price_date if dated else None,
                as_of_market_value=_amount(quantity, dated),
                as_of_warning=dated.warning if dated else None,
            )
        )
    complete = all(row.market_value is not None for row in rows)
    instruments = _total([row.market_value for row in rows])
    as_of_instruments = _total([row.as_of_market_value for row in rows])
    cash = float(stored["cash"])
    state = PortfolioState(
        id=stored["id"],
        as_of=stored["as_of"],
        note=stored["note"],
        cash=cash,
        revision=stored["revision"],
        created_at=stored["created_at"],
        updated_at=stored["updated_at"],
        rows=rows,
        instruments_value=instruments,
        total_value=round(instruments + cash, 2) if instruments is not None else None,
        complete=complete,
        as_of_instruments_value=as_of_instruments,
        as_of_total_value=(
            round(as_of_instruments + cash, 2)
            if as_of_instruments is not None
            else None
        ),
        as_of_complete=as_of_instruments is not None,
    )
    return state, units


def _home_category(card_id: str) -> str:
    """La categoria in cui pesa di piu' uno strumento a leva: NTSG e' azionario."""
    allocation = effective_allocation(card_id)
    if allocation is None:
        return "equity"
    shares = {
        CLASS_CATEGORIES[k]: v
        for k, v in allocation.shares.items()
        if k in CLASS_CATEGORIES and v > 0
    }
    return max(shares, key=shares.get) if shares else "equity"


def _complete_target(model: TargetModel) -> TargetModel:
    """Il target come lo vuole il piano: la quota libera della Liquidita' e' liquidita'.

    Altrove la quota libera la riempiono gli strumenti dello stato di quella categoria,
    come nella gestione classica; se non ce ne sono, lo dice card_weights.
    """
    categories = []
    for node in model.categories:
        free = 100 - sum(i.weight_pct for i in node.instruments)
        if free > 1e-6 and node.category_id == CASH_CATEGORY:
            listed = [i for i in node.instruments if i.card_id != CASH_ID]
            cash = next((i for i in node.instruments if i.card_id == CASH_ID), None)
            weight = (cash.weight_pct if cash else 0.0) + free
            node = node.model_copy(
                update={
                    "instruments": [
                        *listed,
                        TargetInstrument(card_id=CASH_ID, weight_pct=weight),
                    ]
                }
            )
        categories.append(node)
    return model.model_copy(update={"categories": categories})


@dataclass(frozen=True)
class _PlanTarget:
    """I pesi che il piano insegue, in % del totale, con la liquidita' su CASH_ID e i
    titoli di stato da comprare in euro su GOVT_ID."""

    model_id: str
    model_name: str
    kind: Literal["categories", "instruments"]
    measure: TargetMeasure
    weights: dict[str, float]
    names: dict[str, str]
    #: I titoli di stato dello stato che riempiono la voce generica.
    members: set[str] = field(default_factory=set)
    has_govt: bool = False
    #: I gruppi di strumenti equivalenti: il peso e' del gruppo, le operazioni dei membri.
    groups: list[EquivalentRef] = field(default_factory=list)
    #: La categoria di ogni chiave del target (schede, gruppi, titoli di stato).
    categories: dict[str, str] = field(default_factory=dict)


def _leveraged_cards(model: TargetModel, state: PortfolioState) -> set[str]:
    """Gli strumenti a leva: quelli del target e, misurando l'esposizione, quelli dello stato."""
    leveraged = {i.card_id for i in model.leveraged}
    if model.measure == "exposure":
        for row in state.rows:
            allocation = effective_allocation(row.card_id)
            if allocation is not None and allocation.leveraged:
                leveraged.add(row.card_id)
    return leveraged


def _row_categories(
    state: PortfolioState,
    refs: list[EquivalentRef],
    listed: dict[str, str],
    members: set[str],
) -> dict[str, str]:
    """La categoria delle righe dello stato, con quella dei gruppi di equivalenti.

    Un gruppo sta in una categoria sola: quella del target, se lo elenca, se no
    quella su cui concordano le righe dei suoi membri.
    """
    categorized = {
        row.card_id: row.category_id or row.default_category
        for row in state.rows
        if row.category_id or row.default_category
    }
    for ref in refs:
        rows = [c for c in ref.card_ids if any(r.card_id == c for r in state.rows)]
        if ref.id in listed:
            category = listed[ref.id]
        else:
            found = sorted({categorized[c] for c in rows if c in categorized})
            if len(found) > 1:
                raise ServiceError(
                    f"Le righe del gruppo «{ref.name}» hanno categorie diverse "
                    f"({', '.join(LABELS[c] for c in found)}): allineale nello stato."
                )
            category = found[0] if found else None
        for card_id in rows:
            if category and card_id not in members:
                categorized[card_id] = category
    return categorized


def _assignments(
    categorized: dict[str, str],
    listed: dict[str, str],
    leveraged: set[str],
    owner: dict[str, EquivalentRef],
    members: set[str],
) -> dict[str, str]:
    """La categoria di ogni chiave che il target pesa, gruppi e liquidita' compresi."""
    assignments = {
        card_id: category
        for card_id, category in categorized.items()
        if card_id not in leveraged
    }
    assignments |= dict(listed)
    assignments |= {
        card_id: categorized.get(card_id) or _home_category(card_id)
        for card_id in leveraged
    }
    assignments[CASH_ID] = CASH_CATEGORY
    for card_id, category in list(assignments.items()):
        if card_id in owner and card_id not in members:
            assignments[owner[card_id].id] = category
    return assignments


def _category_target(
    user_id: str, model_id: str, state: PortfolioState, contribution: float
) -> _PlanTarget:
    refs = load_refs(user_id)
    # Un target che nomina un membro di un gruppo intende il gruppo.
    model = canonical_model(_complete_target(get_target_model(user_id, model_id)), refs)
    listed = {
        i.card_id: node.category_id
        for node in model.categories
        for i in node.instruments
    }
    has_govt = GOVT_ID in listed
    leveraged = _leveraged_cards(model, state)

    # Le posizioni che il target sa pesare: le sue, i titoli di stato della voce
    # generica, gli strumenti a leva della quota e quelli con una categoria, che ne
    # riempiono la quota libera. Il resto esce: peso zero.
    members = {
        row.card_id
        for row in state.rows
        if has_govt and row.card_id not in listed and government_bond(row.card_id)
    }
    categorized = _row_categories(state, refs, listed, members)
    owner = member_map(refs)
    positions = [
        {"card_id": r.card_id, "card_name": r.card_name, "market_value": r.market_value}
        for r in state.rows
        if r.card_id in listed
        or (r.card_id in owner and owner[r.card_id].id in listed)
        or r.card_id in members
        or r.card_id in leveraged
        or r.card_id in categorized
    ]
    positions.append(
        {
            "card_id": CASH_ID,
            "card_name": LABELS[CASH_CATEGORY],
            "market_value": state.cash + contribution,
        }
    )
    assignments = _assignments(categorized, listed, leveraged, owner, members)
    organization = PortfolioOrganization(
        portfolio_id=state.id,
        assignments={k: v for k, v in assignments.items() if k not in members},
        equivalents=refs,
    )
    target = card_weights(positions, organization, model, expand_government=False)
    weights_total = sum(target.weights.values())
    if weights_total <= _CENT:
        raise ServiceError(
            f"'{model.name}' non ha pesi impostati: completa il modello."
        )
    weights = {k: v / weights_total * 100 for k, v in target.weights.items()}
    categories = dict(assignments)
    if has_govt:
        categories |= {m: listed[GOVT_ID] for m in members}
    return _PlanTarget(
        model.id,
        model.name,
        "categories",
        model.measure,
        weights,
        dict(model.instrument_names) | target.names,
        members,
        has_govt,
        refs,
        categories,
    )


def _model_target(user_id: str, portfolio_id: str) -> _PlanTarget:
    """Un modello di Modelli: i suoi pesi, e nient'altro. La liquidita' dello stato
    si investe tutta e cio' che il modello non elenca si vende."""
    portfolio = get_portfolio(portfolio_id, user_id)
    if portfolio is None:
        raise NotFoundError("Modello non trovato.")
    if portfolio.get("allocation_complete") is False:
        raise ServiceError(
            f"'{portfolio['name']}' e' incompleto: completa i pesi del modello."
        )
    refs = load_refs(user_id)
    target = card_weights(
        [],
        PortfolioOrganization(portfolio_id=portfolio_id, equivalents=refs),
        instrument_model=portfolio,
    )
    return _PlanTarget(
        target.model_id,
        target.model_name,
        "instruments",
        "capital",
        target.weights,
        target.names,
        groups=refs,
    )


def _plan_target(
    user_id: str,
    state: PortfolioState,
    target_model_id: str | None,
    model_portfolio_id: str | None,
    contribution: float,
) -> _PlanTarget:
    if target_model_id is not None and model_portfolio_id is None:
        return _category_target(user_id, target_model_id, state, contribution)
    if model_portfolio_id is not None and target_model_id is None:
        return _model_target(user_id, model_portfolio_id)
    raise ServiceError("Scegli un obiettivo o un modello a pesi.")


def _government_weights(
    weights: dict[str, float],
    held: dict[str, StateRow],
    members: set[str],
    govt_weight: float,
    total: float,
) -> Holding | None:
    """Il peso della voce generica dei titoli di stato passa a quelli dello stato.

    Se il target ne chiede di piu', i titoli che ci sono restano e la differenza si
    compra in euro su GOVT_ID: la riga segnaposto che ne risulta e' restituita. Se ne
    chiede di meno, si vendono tutti nella stessa proporzione.
    """
    pool = sum(held[m].market_value or 0.0 for m in members)
    govt_target = govt_weight / 100 * total
    if govt_target < pool - _CENT:
        for m in members:
            weights[m] = govt_weight * (held[m].market_value or 0.0) / pool
        return None
    for m in members:
        weights[m] = (held[m].market_value or 0.0) / total * 100
    if govt_target - pool <= _CENT:
        return None
    weights[GOVT_ID] = (govt_target - pool) / total * 100
    return Holding(GOVT_ID, GOVT_LABEL, 0.0, placeholder=True)


def _plan_holdings(
    state: PortfolioState,
    units: dict[str, UnitValue | None],
    weights: dict[str, float],
    names: dict[str, str],
) -> list[Holding]:
    """Le righe dello stato, poi gli strumenti del target che lo stato non ha.

    Il valore unitario di questi ultimi si legge qui e resta in ``units``.
    """
    held = {row.card_id for row in state.rows}
    holdings = []
    for row in state.rows:
        unit = units.get(row.card_id)
        holdings.append(
            Holding(
                row.card_id,
                row.card_name,
                row.market_value or 0.0,
                quantity=row.quantity,
                unit_value=row.unit_value,
                step=unit.step if unit else None,
            )
        )
    for card_id in weights:
        if card_id in held or card_id == GOVT_ID:
            continue
        unit = unit_value(card_id)
        card = unit.card if unit else {}
        units[card_id] = unit
        holdings.append(
            Holding(
                card_id,
                card.get("name") or names.get(card_id, card_id),
                0.0,
                quantity=0.0,
                unit_value=unit.value if unit else None,
                step=unit.step if unit else None,
            )
        )
    return holdings


@dataclass(frozen=True)
class _RowContext:
    """Cio' che serve a scrivere le righe del piano oltre alla singola operazione."""

    target: _PlanTarget
    held: dict[str, StateRow]
    units: dict[str, UnitValue | None]
    weights: dict[str, float]
    owner: dict[str, str]
    total: float

    def category_of(self, key: str) -> str | None:
        """Quella del target, poi del gruppo, poi la scelta dello stato o della scheda."""
        found = self.target.categories.get(key)
        if found is None and key in self.owner:
            found = self.target.categories.get(self.owner[key])
        if found is None and key in self.held:
            found = self.held[key].category_id or self.held[key].default_category
        if found is None and self.units.get(key) is not None:
            found = self.units[key].card.get("default_category")
        return found

    def row(self, trade) -> PlanRow:
        holding = trade.holding
        unit = self.units.get(holding.key)
        weight = self.weights.get(holding.key, 0.0)
        return PlanRow(
            card_id=holding.key,
            label=holding.label,
            isin=(unit.card.get("isin") if unit else None),
            is_placeholder=holding.placeholder,
            in_target=weight > 0,
            current_quantity=holding.quantity,
            current_value=round(holding.value, 2),
            current_pct=holding.value / self.total * 100,
            target_pct=weight,
            target_value=round(trade.target_value, 2),
            delta_value=round(trade.delta, 2),
            side=trade.side,
            quantity=trade.quantity,
            unit_value=holding.unit_value,
            trade_value=round(trade.amount, 2),
            residual=round(trade.residual, 2),
            full_exit=trade.full_exit,
            final_quantity=trade.final_quantity,
            final_value=round(trade.final_value, 2),
            final_pct=trade.final_value / self.total * 100,
            group_id=self.owner.get(holding.key),
            category_id=self.category_of(holding.key),
        )


def _plan_warnings(transition, state: PortfolioState) -> list[str]:
    """Acquisti senza prezzo, uscite complete, liquidita' negativa e avvisi dello stato."""
    warnings = [
        diagnostic_warning(
            "portfolio_states.acquisto_senza_prezzo",
            f"{trade.holding.label}: senza un prezzo l'acquisto resta in euro, "
            "senza quote. Aggiorna i prezzi della scheda.",
            entity_type="card",
            entity_id=trade.holding.key,
        )
        for trade in transition.trades
        if trade.side == "buy"
        and trade.quantity is None
        and not trade.holding.placeholder
    ]
    exits = sorted(t.holding.label for t in transition.trades if t.full_exit)
    if exits:
        warnings.append(
            diagnostic_warning(
                "portfolio_states.fuori_dal_target",
                f"Fuori dall'obiettivo, da vendere per intero: {', '.join(exits)}.",
            )
        )
    if transition.min_cash < -_CENT and transition.min_cash_date is not None:
        amount = f"{transition.min_cash:,.2f}".replace(",", "X").replace(".", ",")
        amount = amount.replace("X", ".")
        warnings.append(
            diagnostic_warning(
                "portfolio_states.liquidita_negativa",
                f"Il {transition.min_cash_date.strftime('%d/%m/%Y')} la liquidità "
                f"scende a {amount} €: gli acquisti arrivano prima delle vendite che "
                "li pagano. Anticipa le vendite, allunga gli acquisti o aggiungi un "
                "versamento.",
            )
        )
    warnings.extend(row.warning for row in state.rows if row.warning)
    return warnings


def plan(
    user_id: str,
    state_id: str,
    target_model_id: str | None = None,
    *,
    model_portfolio_id: str | None = None,
    contribution: float = 0.0,
    start_date: date | None = None,
    buys: PlanSchedule,
    sells: PlanSchedule,
    buy_with: list[str] = (),
    sell_with: list[str] = (),
) -> TransitionPlan:
    if contribution < 0:
        raise ServiceError("Il versamento non può essere negativo.")
    start = start_date or date.today()
    state, units = _valued(_stored(user_id, state_id))
    if not state.complete:
        missing = ", ".join(r.card_name for r in state.rows if r.market_value is None)
        raise ServiceError(
            f"Manca la valorizzazione di: {missing}. Aggiorna prezzi e cambi prima "
            "di calcolare il piano."
        )
    target = _plan_target(
        user_id, state, target_model_id, model_portfolio_id, contribution
    )
    weights = dict(target.weights)

    held = {row.card_id: row for row in state.rows}
    cash_target_pct = weights.get(CASH_ID, 0.0)
    instruments_value = state.instruments_value or 0.0
    total = instruments_value + state.cash + contribution
    if total <= _CENT:
        raise ServiceError(
            "Lo stato non ha niente da investire: aggiungi strumenti o liquidità."
        )
    weights.pop(CASH_ID, None)
    govt_weight = weights.pop(GOVT_ID, 0.0)
    placeholder = (
        _government_weights(weights, held, target.members, govt_weight, total)
        if target.has_govt
        else None
    )

    check_choices(target.groups, list(buy_with), list(sell_with))
    groups = _expand_groups(
        target.groups, weights, held, total, list(buy_with), list(sell_with)
    )
    owner = {card_id: group.id for group in groups for card_id in group.card_ids}
    holdings = [
        *([placeholder] if placeholder else []),
        *_plan_holdings(state, units, weights, target.names),
    ]

    transition = plan_transition(
        holdings,
        state.cash,
        contribution,
        weights,
        start,
        Schedule(buys.months, buys.cadence),
        Schedule(sells.months, sells.cadence),
    )
    context = _RowContext(target, held, units, weights, owner, total)
    rows = [context.row(trade) for trade in transition.trades]
    order = {"sell": 0, "buy": 1, "hold": 2}
    rows.sort(key=lambda r: (order[r.side], -abs(r.delta_value), r.label.casefold()))
    return TransitionPlan(
        state_id=state.id,
        as_of=state.as_of,
        model_id=target.model_id,
        model_name=target.model_name,
        model_kind=target.kind,
        measure=target.measure,
        start_date=start.isoformat(),
        contribution=contribution,
        buys=buys,
        sells=sells,
        instruments_value=round(instruments_value, 2),
        cash_before=state.cash,
        total=round(total, 2),
        rows=rows,
        steps=transition.steps,
        total_sell=round(
            sum(t.amount for t in transition.trades if t.side == "sell"), 2
        ),
        total_buy=round(sum(t.amount for t in transition.trades if t.side == "buy"), 2),
        cash_after=round(transition.cash_after, 2),
        cash_target_pct=cash_target_pct,
        min_cash=round(transition.min_cash, 2),
        min_cash_date=(
            transition.min_cash_date.isoformat() if transition.min_cash_date else None
        ),
        groups=groups,
        warnings=_plan_warnings(transition, state),
    )


def _expand_groups(refs, weights, held, total, buy_with, sell_with) -> list[PlanGroup]:
    """Il peso di ogni gruppo passa ai suoi membri, come quello dei titoli di stato.

    Se il target chiede piu' di quanto i membri valgono, restano dove sono e la
    differenza si compra su un membro solo: quello scelto, se no il piu' posseduto,
    se no il primo. Se chiede meno, si vende prima il membro scelto e il resto in
    proporzione: uno stato non ha prezzi di carico, quindi non sa quale membro e'
    tassato meno.
    """
    groups = []
    for ref in refs:
        weight = weights.pop(ref.id, None)
        if weight is None or not ref.card_ids:
            continue
        values = {
            c: held[c].market_value or 0.0
            for c in ref.card_ids
            if c in held and (held[c].market_value or 0.0) > _CENT
        }
        pool = sum(values.values())
        group_target = weight / 100 * total
        chosen_buy = next((c for c in buy_with if c in ref.card_ids), None)
        buy = chosen_buy or (max(values, key=values.get) if values else ref.card_ids[0])
        sell = next((c for c in sell_with if c in values), None)
        if group_target >= pool - _CENT:
            side = _grow_group(weights, values, buy, group_target - pool, total)
        else:
            side = "sell"
            _shrink_group(weights, ref, held, values, sell, pool - group_target, total)
        groups.append(
            PlanGroup(
                id=ref.id,
                name=ref.name,
                card_ids=ref.card_ids,
                card_names=[
                    held[c].card_name
                    if c in held
                    else (get_instrument_card(c) or {}).get("name") or c
                    for c in ref.card_ids
                ],
                side=side,
                buy_card_id=buy if side == "buy" else None,
                sell_card_id=sell if side == "sell" else None,
            )
        )
    return groups


def _grow_group(weights, values, buy, missing, total) -> str:
    """I membri restano dove sono; cio' che manca si compra su `buy`."""
    side = "buy" if missing > _CENT else "hold"
    for card_id, value in values.items():
        weights[card_id] = value / total * 100
    if side == "buy":
        weights[buy] = weights.get(buy, 0.0) + missing / total * 100
    return side


def _shrink_group(weights, ref, held, values, sell, excess, total) -> None:
    """Si vende prima il membro scelto, poi il resto in proporzione."""
    if sell is not None:
        taken = min(excess, values[sell])
        values[sell] -= taken
        excess -= taken
    rest = sum(values.values())
    factor = (rest - excess) / rest if rest > _CENT else 0.0
    for card_id, value in values.items():
        weights[card_id] = value * factor / total * 100
    for card_id in ref.card_ids:
        if card_id in held and card_id not in weights:
            weights[card_id] = 0.0
