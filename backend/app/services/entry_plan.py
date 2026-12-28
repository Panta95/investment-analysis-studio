"""Il piano d'ingresso di un portafoglio reale: quanto comprare, in quante rate."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.schemas.transactions import (
    EntryPlanBuy,
    EntryPlanExcess,
    EntryPlanStep,
    PortfolioEntryPlan,
)
from app.services.broker_costs import (
    has_costs,
    total_commission,
)
from app.services.dates import shift_months
from app.services.portfolio_cash import CASH_ID
from app.services.rebalance_trades import (
    CENT,
    RebalanceError,
    RebalanceState,
    buy_only_within_budget,
)

# Tetti di buon senso sul piano di ingresso: oltre, non e' piu' un piano.
_MAX_INSTALMENTS = 60
_MAX_MONTHS = 240


class EntryPlans:
    """Il piano d'ingresso: una somma spalmata in N acquisti lungo T mesi.

    Si compone in RebalanceService, che porta lo stato del portafoglio (_state).
    """

    def entry_plan(
        self,
        user_id: str,
        portfolio_id: str,
        amount: float | None,
        instalments: int = 1,
        months: int = 0,
        buy_with: list[str] = (),
    ) -> PortfolioEntryPlan:
        """Come spalmare una somma in N acquisti lungo T mesi.

        Senza importo, la somma e' la liquidita' del conto che eccede la sua quota
        nel modello: e' cio' che separa il portafoglio di oggi da quello obiettivo.

        Ogni rata e' un riallineamento in sola aggiunta applicato allo stato lasciato
        dalla rata precedente: si compra solo cio' che e' sotto peso, quindi il
        portafoglio converge all'obiettivo anche con rate uguali, e le prime rate vanno
        naturalmente a chi e' piu' indietro.

        Il piano e' in euro, e per calcolarlo si suppone che i prezzi restino quelli di
        oggi. E' un'ipotesi di lavoro, non una previsione: serve solo a ripartire gli
        importi. Le proporzioni fra strumenti di ogni rata vanno rifatte al momento di
        eseguirla; gli importi, quelli, restano.
        """
        _check_plan_shape(amount, instalments, months)
        state = self._state(user_id, portfolio_id, buy_with)
        cash_before = state.current[CASH_ID] if state.has_cash else None
        cash_target = (
            round(state.weights[CASH_ID] / 100.0 * state.total, 2)
            if state.has_cash
            else None
        )
        source = "amount" if amount is not None else "cash"
        if amount is None:
            amount = _excess_cash(state, cash_before, cash_target)
        plan = PortfolioEntryPlan(
            portfolio_id=state.performance.portfolio_id,
            name=state.performance.name,
            model_id=state.model.model_id,
            model_name=state.model.model_name,
            model_kind=state.model.model_kind,
            amount=round(amount, 2),
            instalments=instalments,
            months=months,
            total_value=state.total,
            future_total_value=round(
                state.total if state.has_cash else state.total + amount, 2
            ),
            notes=_plan_notes(instalments, state.account),
            source=source,
            cash_before=round(cash_before, 2) if cash_before is not None else None,
            cash_target=cash_target,
        )
        if state.cash_warning:
            plan.warnings.append(state.cash_warning)
        if cash_before is not None and amount > cash_before + CENT:
            plan.warnings.append(
                diagnostic_warning(
                    "rebalancing.il_piano_supera_la_liquidita.2c6f18",
                    f"Il piano supera la liquidità del conto ({cash_before:.2f} €): "
                    "registra sul conto i versamenti in arrivo, altrimenti la liquidità "
                    "risulta negativa.",
                )
            )

        # Lo stato che il piano fa evolvere: parte dai controvalori di oggi e cresce
        # rata dopo rata. E' l'unico posto in cui la app simula qualcosa.
        values = dict(state.current)
        plan.max_drift_pct = _max_drift(values, state.weights)

        today = date.today()
        for index, rata in enumerate(_instalment_amounts(amount, instalments)):
            day = shift_months(today, _month_offset(index, instalments, months))
            plan.steps.append(_plan_step(state, values, index, rata, day))

        plan.final_drift_pct = plan.steps[-1].max_drift_pct_after if plan.steps else 0.0
        if state.has_cash:
            plan.cash_after = round(values[CASH_ID], 2)
        plan.overweight = _overweight(values, state)
        plan.total_commission = round(sum(step.commission for step in plan.steps), 2)
        plan.invested = round(
            sum(buy.amount for step in plan.steps for buy in step.buys), 2
        )
        plan.single_purchase_commission = self._single_purchase_commission(
            state, amount
        )
        _plan_warnings(plan, state)
        return plan

    def _single_purchase_commission(
        self, state: RebalanceState, amount: float
    ) -> float:
        """Quanto costerebbe entrare in una volta sola.

        E' il termine di paragone che mancava: la app diceva a parole che spalmare non
        e' gratis, e ora lo dice in euro. La differenza fra questo numero e il costo del
        piano e' il prezzo dello scaglionamento -- non quello in rendimento atteso, che
        resta una probabilita', ma quello certo, che si paga al broker.
        """
        _, executed = buy_only_within_budget(state, amount)
        return total_commission(list(executed.values()), state.account)


def _check_plan_shape(amount: float | None, instalments: int, months: int) -> None:
    if amount is not None and amount <= CENT:
        raise RebalanceError("Indica quanto vuoi investire.")
    if not 1 <= instalments <= _MAX_INSTALMENTS:
        raise RebalanceError(f"Gli acquisti devono essere fra 1 e {_MAX_INSTALMENTS}.")
    if not 0 <= months <= _MAX_MONTHS:
        raise RebalanceError(f"L'orizzonte deve essere fra 0 e {_MAX_MONTHS} mesi.")
    if instalments > 1 and months < 1:
        raise RebalanceError(
            "Per spalmare piu' acquisti serve un orizzonte di almeno un mese: "
            "altrimenti sono tutti oggi, ed e' un versamento unico."
        )


def _excess_cash(
    state: RebalanceState, cash_before: float | None, cash_target: float | None
) -> float:
    """Senza importo si investe la liquidita' che eccede la sua quota nel modello."""
    if cash_before is None or cash_target is None:
        raise RebalanceError(
            "Indica quanto vuoi investire: la liquidità del conto non entra nei "
            "pesi di questo portafoglio, quindi la somma non si ricava. "
            + (state.cash_warning or "Collega un conto al portafoglio.")
        )
    amount = round(cash_before - cash_target, 2)
    if amount <= CENT:
        raise RebalanceError(
            f"La liquidità del conto ({cash_before:.2f} €) non supera la sua "
            f"quota nel modello ({cash_target:.2f} €): non c'è niente da investire."
        )
    return amount


def _plan_step(
    state: RebalanceState,
    values: dict[str, float],
    index: int,
    rata: float,
    day: date,
) -> EntryPlanStep:
    """Una rata, applicata a `values` (che aggiorna): cosa compra e quanto costa.

    Ogni rata e' un versamento a se': paga le sue commissioni, e cio' che compra e'
    quel che resta. E' qui che spalmare comincia a costare.
    """
    step_state = RebalanceState(
        performance=state.performance,
        model=state.model,
        card_ids=state.card_ids,
        weights=state.weights,
        current=values,
        names=state.names,
        total=round(sum(values.values()), 2),
        account=state.account,
        held=state.held,
        has_cash=state.has_cash,
        groups=state.groups,
    )
    deltas, executed = buy_only_within_budget(step_state, rata)
    fee = total_commission(list(executed.values()), state.account)
    buys = [
        EntryPlanBuy(
            card_id=card_id,
            card_name=state.names.get(card_id, card_id),
            amount=round(delta, 2),
            buy_card_id=trade.buy.card_id if trade else None,
            buy_card_name=trade.buy.name if trade else None,
        )
        for card_id, delta in deltas.items()
        if delta > CENT
        for trade in [state.groups.get(card_id)]
    ]
    buys.sort(key=lambda buy: buy.amount, reverse=True)
    for card_id, delta in deltas.items():
        values[card_id] += delta
    if state.has_cash:
        # La rata esce dal conto: quel che compra e quel che paga al broker.
        values[CASH_ID] -= sum(deltas.values()) + fee
    return EntryPlanStep(
        index=index + 1,
        date=day,
        amount=round(rata, 2),
        buys=buys,
        commission=fee,
        max_drift_pct_after=_max_drift(values, state.weights),
    )


def _instalment_amounts(amount: float, instalments: int) -> list[float]:
    """Rate uguali, ma la somma deve tornare al centesimo.

    Dividendo 1.000 in 3 verrebbero tre rate da 333,33 e ne mancherebbe una di un
    centesimo: l'ultima rata si prende il resto. Un piano che non somma alla cifra che
    si voleva investire non e' un piano.
    """
    rata = round(amount / instalments, 2)
    amounts = [rata] * (instalments - 1)
    return [*amounts, round(amount - sum(amounts), 2)]


def _month_offset(index: int, instalments: int, months: int) -> int:
    """Rate equidistanti nell'orizzonte: la prima oggi, l'ultima all'ultimo mese.

    Con tante rate quanti mesi e' una rata al mese, la prima oggi: sei acquisti in
    sei mesi spalmati su sette scadenze salterebbero un mese per arrotondamento.
    """
    if instalments <= 1:
        return 0
    if instalments == months:
        return index
    return round(index * months / (instalments - 1))


def _max_drift(values: dict[str, float], weights: dict[str, float]) -> float:
    """Il peso piu' lontano dal suo obiettivo: dice quanto manca all'allineamento."""
    total = sum(values.values())
    if total <= CENT:
        return 0.0
    return round(
        max(
            abs(value / total * 100.0 - weights.get(card_id, 0.0))
            for card_id, value in values.items()
        ),
        2,
    )


def _plan_notes(instalments: int, account: Any | None = None) -> list[str]:
    notes = [
        (
            "Gli importi sono in euro, non in quantita': il prezzo del giorno dell'acquisto "
            "non lo conosciamo. La divisione fra strumenti di ogni rata va rifatta al "
            "momento (riapri lo scostamento dal modello): gli importi restano, le "
            "proporzioni no."
        ),
        (
            "Ogni rata compra solo cio' che e' sotto peso, non un po' di tutto: comprare in "
            "proporzione all'obiettivo non riallineerebbe niente, e moltiplicherebbe le "
            "commissioni."
        ),
    ]
    if instalments > 1:
        notes.append(
            "Entrare tutto subito, in media, rende di piu': i mercati salgono piu' "
            "spesso di quanto scendano, e la liquidita' che aspetta non rende. Spalmare "
            "non e' gratis, si paga in rendimento atteso cio' che si compra in "
            "tranquillita' -- il rimpianto di aver investito tutto il giorno prima di un "
            "crollo."
        )
        if has_costs(account):
            notes.append(
                "E non si paga solo in rendimento atteso: ogni rata paga la sua "
                "commissione, e quello e' un costo certo. Qui sopra c'e' quanto costa "
                "spalmare, in euro."
            )
    return notes


def _overweight(
    values: dict[str, float], state: RebalanceState
) -> list[EntryPlanExcess]:
    """Cio' che a fine piano resta sopra il suo obiettivo, e quanto ne andrebbe venduto.

    Comprando non si scende: queste sono le righe che un piano di soli acquisti non
    puo' riportare al target. La liquidita' non c'e', perche' e' cio' che il piano
    spende, non qualcosa da vendere.
    """
    total = sum(values.values())
    excess = []
    for card_id, value in values.items():
        if card_id == CASH_ID or total <= CENT:
            continue
        surplus = value - state.weights.get(card_id, 0.0) / 100.0 * total
        if surplus > max(1.0, total * 0.001):
            excess.append(
                EntryPlanExcess(
                    card_id=card_id,
                    card_name=state.names.get(card_id, card_id),
                    excess_value=round(surplus, 2),
                )
            )
    return sorted(excess, key=lambda item: item.excess_value, reverse=True)


def _plan_warnings(plan: PortfolioEntryPlan, state: RebalanceState) -> None:
    overweight = [
        state.names.get(card_id, card_id)
        for card_id, value in state.current.items()
        if card_id != CASH_ID
        and state.total > CENT
        and value / state.total * 100.0 - state.weights.get(card_id, 0.0) > 1.0
    ]
    if plan.final_drift_pct > 1.0 and overweight:
        # Comprando non si scende: se qualcosa e' sopra peso, il suo peso cala solo
        # perche' il resto cresce. Con una somma troppo piccola non basta.
        names = ", ".join(sorted(overweight))
        plan.warnings.append(
            diagnostic_warning(
                "rebalancing.alla_fine_del_piano_resta.51b418",
                f"Alla fine del piano resta uno scostamento del {plan.final_drift_pct:.2f}%: "
                f"comprando non si scende, e {names} e' sopra peso. Per azzerarlo servirebbe "
                "una somma piu' grande, oppure vendere (riallineamento completo).",
            )
        )
