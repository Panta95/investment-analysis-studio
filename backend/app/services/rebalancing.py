"""Quanto il portafoglio reale si e' allontanato dal modello, e cosa fare per tornarci.

Il resto della app misura il passato. Questo modulo e' l'unico che dice cosa fare
adesso, e per questo non stima nulla: i pesi attuali vengono dai controvalori
gia' calcolati da RealPortfolioService.performance(), i pesi obiettivo dal
modello associato al portafoglio. E' aritmetica, non previsione.

Il modello e' quello che il portafoglio insegue, letto da target_models come fa il
confronto dei pesi: un target per categorie oppure un modello a strumenti. Cosi'
il consiglio e le barre di Pesi e target misurano sempre la stessa distanza.
"""

from __future__ import annotations

from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.db.accounts import get_account
from app.db.portfolios import require_portfolio
from app.db.transactions import list_transactions
from app.schemas.equivalents import is_group_id
from app.schemas.transactions import (
    PortfolioRebalance,
    RebalanceMode,
    RebalanceRow,
)
from app.services.broker_costs import (
    allows_fractions,
    commission,
    fee_incidence_pct,
    has_costs,
)
from app.services.entry_plan import EntryPlans
from app.services.equivalent_trades import check_choices, group_trades
from app.services.equivalents import member_map
from app.services.errors import ServiceError
from app.services.portfolio_cash import CASH_ID, cash_position, with_cash_assignment
from app.services.portfolio_organization import get_organization
from app.services.real_portfolios import RealPortfolioService
from app.services.rebalance_trades import (
    CENT,
    RebalanceError,
    RebalanceState,
    buy_only_within_budget,
    executable,
    group_legs,
)
from app.services.target_comparison import get_comparison
from app.services.target_models import portfolio_target
from app.services.target_weights import TargetWeights, card_weights


def _model_band_check(result, model, user_id, portfolio_id, model_bands):
    """Le bande del modello si leggono dal confronto dei pesi, che le misura
    gia' riga per riga: categorie sul portafoglio, strumenti sul comparto.
    Restituisce le righe fuori banda."""
    outside: list[str] = []
    if model.model_kind == "categories":
        comparison = get_comparison(user_id, portfolio_id)
        result.model_has_bands = any(row.band_pp is not None for row in comparison.rows)
        outside = [
            row.label for row in comparison.rows if row.status in ("above", "below")
        ]
    result.model_bands = model_bands and result.model_has_bands
    result.outside_band = outside if result.model_bands else []
    return outside


def _trade_row(state, card_id, delta, drift, future_total, within_band):
    total, weights, current = state.total, state.weights, state.current
    position = state.held.get(card_id)
    target_value = weights[card_id] / 100.0 * future_total
    trade = state.groups.get(card_id)
    legs = group_legs(trade, delta, state) if trade else []
    if trade is None:
        quantity, effective = executable(
            delta, position, state.account, state.whole_quantities
        )
        fee = commission(effective, state.account)
        incidence = fee_incidence_pct(effective, state.account)
    else:
        # Il gruppo si esegue sui membri: una gamba per membro toccato.
        single = legs[0] if len(legs) == 1 else None
        position = single
        quantity = single.suggested_quantity if single else None
        effective = round(sum(leg.effective_value for leg in legs), 2)
        fee = round(sum(leg.commission for leg in legs), 2)
        incidence = (
            single.fee_incidence_pct
            if single
            else round(fee / abs(effective) * 100.0, 2)
            if legs and abs(effective) > CENT and has_costs(state.account)
            else None
        )
    row = RebalanceRow(
        card_id=card_id,
        card_name=state.names.get(card_id, card_id),
        isin=position.isin if position else None,
        currency=position.currency if position else None,
        in_model=weights[card_id] > 0,
        current_value=round(current[card_id], 2),
        current_weight_pct=round(current[card_id] / total * 100.0, 2) if total else 0.0,
        target_weight_pct=round(weights[card_id], 2),
        drift_pct=round(drift, 2),
        target_value=round(target_value, 2),
        delta_value=delta,
        last_price=position.last_price if position else None,
        suggested_quantity=quantity,
        effective_value=effective,
        residual=round(delta - effective, 2),
        commission=fee,
        fee_incidence_pct=incidence,
        within_band=within_band and abs(drift) > CENT,
    )
    if trade is not None:
        row.is_group = True
        row.members = [member.option() for member in trade.members]
        row.buy_card_id = trade.buy.card_id
        row.buy_reason = trade.buy_reason
        row.sell_card_id = trade.sell_first.card_id if trade.sell_first else None
        row.legs = legs
    return row


def _cash_row(state, result, drift, future_total):
    """La liquidita' non si compra e non si vende: cambia di quanto spendono
    gli acquisti e incassano le vendite, commissioni comprese."""
    total, weights, current = state.total, state.weights, state.current
    cash_delta = -sum(row.effective_value + row.commission for row in result.rows)
    result.cash_after = round(current[CASH_ID] + cash_delta, 2)
    return RebalanceRow(
        card_id=CASH_ID,
        card_name=state.names[CASH_ID],
        is_cash=True,
        in_model=weights[CASH_ID] > 0,
        current_value=round(current[CASH_ID], 2),
        current_weight_pct=round(current[CASH_ID] / total * 100.0, 2) if total else 0.0,
        target_weight_pct=round(weights[CASH_ID], 2),
        drift_pct=round(drift, 2),
        target_value=round(weights[CASH_ID] / 100.0 * future_total, 2),
        delta_value=round(cash_delta, 2),
    )


def _totals(result, mode, max_drift):
    # Prima chi e' piu' lontano dall'obiettivo: e' la riga su cui agire.
    result.rows.sort(key=lambda row: abs(row.drift_pct), reverse=True)
    traded = [r for r in result.rows if not r.is_cash]
    result.total_buy = round(sum(r.delta_value for r in traded if r.delta_value > 0), 2)
    result.total_sell = round(
        sum(r.delta_value for r in traded if r.delta_value < 0), 2
    )
    result.max_drift_pct = round(max_drift, 2)
    result.total_commission = round(sum(row.commission for row in result.rows), 2)
    result.invested = round(
        sum(row.effective_value for row in result.rows if row.effective_value > 0),
        2,
    )
    if mode == "buy_only":
        # Il versamento si spende in strumenti e in commissioni; se le quote non si
        # comprano a frazioni, un resto torna in cassa. I tre pezzi fanno il tutto.
        result.residual_cash = round(
            result.contribution - result.invested - result.total_commission, 2
        )


class RebalanceService(EntryPlans):
    def build(
        self,
        user_id: str,
        portfolio_id: str,
        contribution: float = 0.0,
        mode: RebalanceMode = "full",
        tolerance_pct: float = 0.0,
        whole_quantities: bool = False,
        model_bands: bool = False,
        buy_with: list[str] = (),
        sell_with: list[str] = (),
    ) -> PortfolioRebalance:
        if contribution < 0:
            raise RebalanceError(
                "Il versamento non puo' essere negativo: per prelevare, usa il "
                "riallineamento completo, che vende cio' che e' sopra peso."
            )
        if tolerance_pct < 0:
            raise RebalanceError("La banda di tolleranza non puo' essere negativa.")

        state = self._state(user_id, portfolio_id, buy_with, sell_with)
        state.whole_quantities = whole_quantities
        performance, model = state.performance, state.model
        total = state.total
        # Con la liquidita' nel portafoglio, investire e' spostare denaro dal conto
        # agli strumenti: il totale resta quello.
        future_total = round(total if state.has_cash else total + contribution, 2)
        result = PortfolioRebalance(
            portfolio_id=performance.portfolio_id,
            name=performance.name,
            model_id=model.model_id,
            model_name=model.model_name,
            model_kind=model.model_kind,
            mode=mode,
            contribution=round(contribution, 2),
            total_value=total,
            future_total_value=future_total,
            tolerance_pct=round(tolerance_pct, 2),
            whole_quantities=whole_quantities,
            cash_included=state.has_cash,
            cash_value=round(state.current[CASH_ID], 2) if state.has_cash else None,
            notes=_notes(
                mode,
                state.account,
                _holds_type(state, "bond"),
                whole_quantities,
                _holds_type(state, "certificate"),
                state.has_cash,
                bool(state.groups),
            ),
        )
        if state.cash_warning:
            result.warnings.append(state.cash_warning)
        outside = _model_band_check(result, model, user_id, portfolio_id, model_bands)
        if future_total <= CENT:
            result.warnings.append(
                diagnostic_warning(
                    "rebalancing.il_portafoglio_non_ha_ancora.06c1ea",
                    "Il portafoglio non ha ancora un controvalore: registra un acquisto, "
                    "oppure indica quanto vuoi versare.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            )
            return result

        card_ids, weights, current = state.card_ids, state.weights, state.current
        drifts = {
            card_id: (current[card_id] / total * 100.0 if total else 0.0)
            - weights[card_id]
            for card_id in card_ids
        }
        max_drift = max((abs(drift) for drift in drifts.values()), default=0.0)

        # La banda e' un innesco, non un filtro riga per riga: se il portafoglio e' gia'
        # dentro, il consiglio giusto e' non toccare niente. Un versamento pero' va
        # investito comunque -- i soldi in cassa non aspettano che lo scostamento cresca --
        # e quindi la banda vale solo a versamento zero.
        if result.model_bands:
            # Stesso innesco, con le bande che il modello da' a ciascuna riga.
            result.within_band = contribution <= CENT and not outside
        else:
            result.within_band = (
                tolerance_pct > 0 and contribution <= CENT and max_drift < tolerance_pct
            )

        if result.within_band:
            deltas = {card_id: 0.0 for card_id in card_ids}
            fees: dict[str, float] = {}
        elif mode == "buy_only":
            deltas, fees = buy_only_within_budget(state, contribution)
        else:
            deltas = {
                card_id: weights[card_id] / 100.0 * future_total - current[card_id]
                for card_id in card_ids
                if card_id != CASH_ID
            }
            fees = {}

        for card_id in card_ids:
            if card_id != CASH_ID:
                result.rows.append(
                    _trade_row(
                        state,
                        card_id,
                        round(deltas[card_id], 2),
                        drifts[card_id],
                        future_total,
                        result.within_band,
                    )
                )
        if state.has_cash:
            result.rows.append(_cash_row(state, result, drifts[CASH_ID], future_total))
        _totals(result, mode, max_drift)
        _rebalance_warnings(result, state, fees)
        return result

    def _state(
        self,
        user_id: str,
        portfolio_id: str,
        buy_with: list[str] = (),
        sell_with: list[str] = (),
    ) -> RebalanceState:
        performance = RealPortfolioService().performance(user_id, portfolio_id)
        _require_valued(performance.positions)
        held = {position.card_id: position for position in performance.positions}

        portfolio = require_portfolio(portfolio_id, user_id=user_id)
        # La liquidita' del conto e' una riga in piu', con la sua categoria: i pesi
        # obiettivo la vedono come vede gli strumenti, e la misurano allo stesso modo.
        cash = cash_position(user_id, portfolio)
        included = cash if cash is not None and cash.included else None
        positions = [position.model_dump() for position in performance.positions]
        if included is not None:
            positions.append(included.as_position())

        organization = with_cash_assignment(
            get_organization(user_id, portfolio_id).effective(), cash
        )
        refs = organization.equivalents
        check_choices(refs, list(buy_with), list(sell_with))
        model = self._model_targets(user_id, portfolio, positions, organization, cash)
        targets = model.weights
        current, names = _current_values(held, refs, included)
        card_ids = list(dict.fromkeys([*targets, *current]))
        group_ids = {card_id for card_id in card_ids if is_group_id(card_id)}
        groups = group_trades(
            refs,
            group_ids,
            held,
            list_transactions(portfolio_id) if group_ids else [],
            list(buy_with),
            list(sell_with),
        )
        # Una scheda prevista dal modello ma non ancora posseduta non ha una posizione
        # da cui leggere il nome: lo si prende dal modello.
        model_names = model.names
        # L'intermediario: e' lui a dire quanto costa un eseguito e se vende frazioni.
        # Un portafoglio senza conto collegato non ha costi noti, e allora non se ne
        # inventano: il consiglio resta quello di prima.
        account = (
            get_account(str(performance.account_id), user_id=user_id)
            if performance.account_id
            else None
        )
        return RebalanceState(
            performance=performance,
            model=model,
            account=account,
            held=held,
            card_ids=card_ids,
            weights={card_id: targets.get(card_id, 0.0) for card_id in card_ids},
            current={card_id: current.get(card_id, 0.0) for card_id in card_ids},
            names={
                card_id: names.get(card_id) or model_names.get(card_id, card_id)
                for card_id in card_ids
            },
            total=round(sum(current.values()), 2),
            has_cash=included is not None,
            cash_warning=cash.warning if cash is not None else None,
            groups=groups,
        )

    def _model_targets(self, user_id, portfolio, positions, organization, cash):
        try:
            return self._targets(user_id, portfolio, positions, organization)
        except RebalanceError:
            raise
        except ServiceError as error:
            # Una quota di Liquidita' senza niente da riempire, quando il conto c'e'
            # ma resta fuori: il perche' e' la parte utile del messaggio.
            if cash is not None and cash.warning:
                raise ServiceError(f"{error} {cash.warning}") from error
            raise

    def _targets(
        self, user_id: str, portfolio: dict, positions: list[dict], organization: Any
    ) -> TargetWeights:
        """Pesi obiettivo del modello associato, normalizzati a 100."""
        model, instrument_model = portfolio_target(user_id, portfolio)
        target = card_weights(positions, organization, model, instrument_model)
        total = sum(target.weights.values())
        if total <= CENT:
            raise RebalanceError(
                f"'{target.model_name}' non ha pesi impostati: completa il modello."
            )
        # I pesi di un modello non sempre fanno 100 in punto: si normalizzano, cosi'
        # il consiglio non dipende da un arrotondamento fatto altrove.
        target.weights = {
            card_id: weight / total * 100.0
            for card_id, weight in target.weights.items()
        }
        return target


def _require_valued(positions) -> None:
    """Escludere una posizione falserebbe *tutti* i pesi, non solo il suo: un peso
    sbagliato porta a comprare la cosa sbagliata, ed e' peggio di nessun consiglio.
    Qui, a differenza dell'andamento, si rifiuta."""
    unvalued = [p for p in positions if p.market_value is None]
    if unvalued:
        names = ", ".join(sorted(p.card_name or p.card_id for p in unvalued))
        raise RebalanceError(
            f"Non tutte le posizioni hanno un controvalore ({names}): i pesi "
            "sarebbero falsati e con essi il consiglio. Aggiorna prezzi e cambi."
        )


def _current_values(held, refs, included):
    """Controvalore e nome di ogni riga. I membri di un gruppo di equivalenti sono
    una posizione sola: il loro controvalore si somma sotto l'id del gruppo, come nei
    pesi obiettivo."""
    owner = member_map(refs)
    current: dict[str, float] = {}
    names: dict[str, str] = {}
    for card_id, position in held.items():
        ref = owner.get(card_id)
        key = ref.id if ref else card_id
        current[key] = current.get(key, 0.0) + float(position.market_value or 0.0)
        names[key] = ref.name if ref else str(position.card_name or card_id)
    if included is not None:
        current[CASH_ID] = float(included.value or 0.0)
        names[CASH_ID] = included.label
    return current, names


def _holds_type(state: RebalanceState, instrument_type: str) -> bool:
    return any(
        str(getattr(position, "instrument_type", "") or "") == instrument_type
        for position in state.held.values()
    )


def _rebalance_warnings(
    result: PortfolioRebalance,
    state: RebalanceState,
    fees: dict[str, float],
) -> None:
    for row in result.rows:
        if row.is_group and len(row.legs) > 1:
            result.warnings.append(
                diagnostic_warning(
                    "rebalancing.vendita_divisa_su_piu_strumenti",
                    f"La vendita di {row.card_name} si divide su {len(row.legs)} "
                    "strumenti: ogni eseguito ha la sua commissione.",
                )
            )
    _outside_model_warning(result)
    if (
        state.has_cash
        and result.cash_value is not None
        and result.contribution > result.cash_value + CENT
    ):
        result.warnings.append(
            diagnostic_warning(
                "rebalancing.il_versamento_supera_la_liquidita.7a1e44",
                f"Il versamento supera la liquidità del conto ({result.cash_value:.2f} €): "
                "registra prima sul conto il denaro in arrivo, altrimenti la liquidità "
                "dopo le operazioni risulta negativa.",
            )
        )
    if result.within_band:
        _within_band_warning(result)
        return
    _residual_cash_warning(result, state)
    if has_costs(state.account):
        _cost_warnings(result, fees)


def _outside_model_warning(result: PortfolioRebalance) -> None:
    outside = [
        row
        for row in result.rows
        if not row.in_model and row.current_value > CENT and not row.is_cash
    ]
    if outside and result.mode == "buy_only":
        names = ", ".join(sorted(str(row.card_name) for row in outside))
        result.warnings.append(
            diagnostic_warning(
                "rebalancing.fuori_dal_modello_in_sola.45826c",
                f"Fuori dal modello: {names}. In sola aggiunta non si vende, quindi il "
                "loro peso puo' solo scendere col tempo, man mano che il resto cresce.",
            )
        )


def _within_band_warning(result: PortfolioRebalance) -> None:
    if result.model_bands:
        result.warnings.append(
            diagnostic_warning(
                "rebalancing.ogni_riga_e_dentro_le.4b9d27",
                "Ogni categoria e strumento con una banda è dentro le bande del modello: "
                "non c'è niente da fare. Ogni operazione costa, e inseguire l'obiettivo "
                "al decimale costa più di quanto renda.",
            )
        )
        return
    result.warnings.append(
        diagnostic_warning(
            "rebalancing.lo_scostamento_massimo_e_dentro.52e1f0",
            f"Lo scostamento massimo e' {result.max_drift_pct:.2f}%, dentro la banda del "
            f"{result.tolerance_pct:.0f}%: non c'e' niente da fare. Ogni operazione costa, "
            "e inseguire l'obiettivo al decimale costa piu' di quanto renda.",
        )
    )


def _residual_cash_warning(result: PortfolioRebalance, state: RebalanceState) -> None:
    """Il resto in cassa non dipende dalle commissioni ma dalle frazioni: un broker puo'
    non venderle pur non costando niente. In modalita' PAC le quote intere sono una
    scelta, non un vincolo del broker, e il resto e' parte del gioco: si somma alla
    rata del mese dopo."""
    if result.residual_cash <= CENT or result.mode != "buy_only":
        return
    if state.whole_quantities:
        result.warnings.append(
            diagnostic_warning(
                "rebalancing.della_rata_restano_in_cassa.aeec99",
                f"Della rata restano {result.residual_cash:.2f} € in cassa: le quote "
                "si comprano intere, arrotondate per difetto. Non e' denaro perso: "
                "si somma alla rata del mese prossimo.",
            )
        )
    else:
        result.warnings.append(
            diagnostic_warning(
                "rebalancing.restano_in_cassa_l_intermediario.49e5dd",
                f"Restano {result.residual_cash:.2f} € in cassa: l'intermediario non "
                "vende frazioni di quota, quindi le quantita' sono arrotondate per "
                "difetto.",
            )
        )


def _cost_warnings(result: PortfolioRebalance, fees: dict[str, float]) -> None:
    # Chi e' rimasto fuori dal livellamento perche' comprarne cosi' poco non conveniva.
    if result.mode == "buy_only":
        skipped = [
            row.card_name
            for row in result.rows
            if row.in_model and row.delta_value <= CENT and row.card_id not in fees
        ]
        if skipped and fees:
            names = ", ".join(sorted(str(name) for name in skipped))
            result.warnings.append(
                diagnostic_warning(
                    "rebalancing.niente_da_comprare_su_con.f2e127",
                    f"Niente da comprare su {names}: con questo versamento l'acquisto sarebbe "
                    "cosi' piccolo che la commissione se ne mangerebbe piu' del cinque per "
                    "cento. Quei soldi vanno a chi e' piu' indietro; li si comprera' la "
                    "prossima volta, con una cifra che vale il costo.",
                )
            )

    heavy = [
        row
        for row in result.rows
        if row.fee_incidence_pct is not None and row.fee_incidence_pct > 1.0
    ]
    if heavy:
        worst = max(heavy, key=lambda row: row.fee_incidence_pct or 0)
        result.warnings.append(
            diagnostic_warning(
                "rebalancing.su_la_commissione_e_il.1e0082",
                f"Su {worst.card_name} la commissione e' il {worst.fee_incidence_pct:.2f}% "
                "dell'operazione: e' un costo certo contro un rendimento che non lo e'.",
            )
        )


def _notes(
    mode: RebalanceMode,
    account: Any | None = None,
    has_bonds: bool = False,
    whole_quantities: bool = False,
    has_certificates: bool = False,
    has_cash: bool = False,
    has_groups: bool = False,
) -> list[str]:
    if whole_quantities:
        notes = [
            (
                "Modalita' PAC: si investe la rata comprando solo cio' che e' sotto peso, "
                "a quote intere qualunque cosa ammetta l'intermediario. Cio' che investi "
                "davvero e' quel che le quote intere permettono: il resto torna in cassa "
                "e si somma alla rata del mese prossimo."
            ),
        ]
    elif mode == "buy_only":
        notes = [
            (
                "Sola aggiunta: non si vende niente, si distribuisce il versamento fra cio' "
                "che e' sotto peso. Vendere realizzerebbe plusvalenze, e quindi imposte: "
                "riallineare comprando costa meno, anche se avvicina un po' meno all'obiettivo."
            ),
        ]
    else:
        notes = [
            (
                "Riallineamento completo: si compra e si vende per riportare ogni peso al suo "
                "obiettivo. Le vendite realizzano plusvalenze, su cui si pagano imposte: se il "
                "punto e' investire un versamento, la sola aggiunta di solito conviene."
            ),
        ]

    if has_costs(account):
        if mode == "buy_only":
            notes.append(
                "Il versamento si spende in strumenti *e* in commissioni: cio' che compri e' "
                "quel che resta dopo averle pagate. Diversamente il consiglio non si potrebbe "
                "eseguire -- in cassa servirebbe piu' di quanto hai versato."
            )
        if not allows_fractions(account):
            notes.append(
                "L'intermediario non vende frazioni di quota: le quantita' sono arrotondate "
                "per difetto, e il resto torna in cassa."
            )
    if has_bonds:
        notes.append(
            "Le obbligazioni si comprano a multipli del loro taglio minimo. Dove la scheda "
            "lo dichiara, la quantita' consigliata e' gia' un multiplo; dove non lo "
            "dichiara, resta indicativa -- la app non indovina un taglio che non le hai "
            "detto."
        )
    if has_certificates:
        notes.append(
            "I certificati si comprano a pezzi interi: le quantita' consigliate sono "
            "arrotondate per difetto al pezzo, o al lotto minimo dove la scheda lo "
            "dichiara, e la differenza torna in cassa."
        )
    # Un 'else' qui sarebbe (ed e' stato) un bug: la nota sui costi assenti
    # finiva su ogni portafoglio senza obbligazioni, anche col broker
    # configurato -- con la commissione calcolata due righe sopra.
    if not has_costs(account):
        notes.append(
            "Le commissioni non entrano nel conto: il conto collegato non dichiara quanto "
            "costa un eseguito. Impostale sul conto e i consigli terranno conto del costo."
        )

    if has_cash:
        notes.append(
            "La liquidita' del conto e' una riga del portafoglio: il versamento si prende "
            "da li', quindi il controvalore totale non cambia, e cio' che non si investe "
            "resta liquidita'. Il suo obiettivo e' la quota di Liquidita' del modello."
        )
    if has_groups:
        notes.append(
            "Gli strumenti equivalenti contano come una posizione sola. Si compra lo "
            "strumento proposto, l'ultimo acquistato, o quello che scegli nella riga; "
            "si vende prima quello che scegli, poi il meno tassato, cioe' quello con "
            "la plusvalenza latente piu' bassa. Una minusvalenza su un ETF non compensa "
            "le plusvalenze di altri ETF: resta credito solo per altri redditi diversi."
        )
    notes.append(
        "Le quantita' sono indicative, calcolate all'ultimo prezzo in cache: il prezzo "
        "di domani sara' un altro."
    )
    return notes
