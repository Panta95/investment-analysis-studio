"""Da euro a operazioni eseguibili: livellamento dei versamenti, quantita' e tagli.

Lo stato del portafoglio messo a confronto col modello (RebalanceState) e le regole
che trasformano un importo in quote che il broker accetta. Lo usano il
riallineamento, il piano d'ingresso e i valori unitari degli stati.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from app.schemas.transactions import (
    RebalanceLeg,
)
from app.services.broker_costs import (
    allows_fractions,
    commission,
    fee_incidence_pct,
    is_worth_executing,
    total_commission,
)
from app.services.equivalent_trades import GroupTrade
from app.services.errors import ServiceError
from app.services.portfolio_cash import CASH_ID
from app.services.target_weights import TargetWeights

# Sotto il centesimo non e' un'operazione, e' rumore di arrotondamento.
CENT = 0.005

# Quante volte rigirare il punto fisso fra importo investibile e commissioni. Ne
# bastano due o tre: ogni giro cambia il numero di operazioni al piu' di una.
_FIXED_POINT_PASSES = 8


class RebalanceError(ServiceError):
    pass


@dataclass
class RebalanceState:
    """Il portafoglio e il suo modello, messi a confronto sui controvalori."""

    performance: Any
    model: TargetWeights
    card_ids: list[str]
    #: Peso obiettivo di ciascuna scheda (0 per chi il modello non prevede).
    weights: dict[str, float]
    #: Controvalore attuale di ciascuna scheda.
    current: dict[str, float]
    names: dict[str, str]
    total: float
    #: L'intermediario presso cui si eseguirebbero le operazioni: e' lui che dice
    #: quanto costano e se vende frazioni. None (o non configurato) = costo zero, e
    #: allora tutto si comporta come prima.
    account: Any | None = None
    #: Le posizioni possedute, per scheda: servono a tradurre gli euro in quantita'.
    held: dict[str, Any] = field(default_factory=dict)
    #: Quote intere per scelta (modalita' PAC), qualunque cosa ammetta il broker:
    #: la rata e' fissa, e cio' che si investe davvero e' quel che le quote intere
    #: permettono. Il resto torna in cassa e si somma alla rata dopo.
    whole_quantities: bool = False
    #: La liquidita' del conto e' una riga del portafoglio (CASH_ID in card_ids):
    #: allora il versamento si prende da li', e il totale non cresce.
    has_cash: bool = False
    #: Il perche', quando il conto c'e' ma la sua liquidita' resta fuori.
    cash_warning: str | None = None
    #: I gruppi di strumenti equivalenti, che il riallineamento vede come una
    #: posizione: qui c'e' quale membro comprare e in che ordine vendere.
    groups: dict[str, GroupTrade] = field(default_factory=dict)


def position_of(state: RebalanceState, card_id: str) -> Any:
    """La posizione con cui tradurre gli euro in quote: per un gruppo, il membro
    da comprare."""
    trade = state.groups.get(card_id)
    return trade.buy_position() if trade else state.held.get(card_id)


def buy_only_within_budget(
    state: RebalanceState,
    contribution: float,
) -> tuple[dict[str, float], dict[str, float]]:
    """Come distribuire il versamento sapendo che ogni eseguito costa.

    Il punto: con le commissioni, "verso 5.000 €" non puo' piu' voler dire "compra
    5.000 € di strumenti", perche' in cassa ne servirebbero 5.008,85. Il versamento
    si spende in strumenti *e* in commissioni, e cio' che finisce in strumenti e'
    quel che resta.

    Ma quanto resta dipende da quante operazioni si fanno, che dipende da come si
    livella, che dipende da quanto resta: e' un punto fisso. Lo si gira qualche volta
    e converge subito, perche' ogni giro cambia il numero di operazioni al piu' di una.
    """
    investable = float(contribution)
    deltas = {card_id: 0.0 for card_id in state.current}
    fees: dict[str, float] = {}

    for _ in range(_FIXED_POINT_PASSES):
        deltas, fees = _worthwhile_buys(state, investable)
        spent = total_commission(list(fees.values()), state.account)
        next_investable = round(contribution - spent, 2)
        if abs(next_investable - investable) <= CENT:
            break
        investable = max(next_investable, 0.0)

    return deltas, fees


def _worthwhile_buys(
    state: RebalanceState,
    investable: float,
) -> tuple[dict[str, float], dict[str, float]]:
    """Livella il versamento, ma senza acquisti che non ripagano la commissione.

    Comprare 40 € di un ETF da un broker che ne chiede 2,95 significa perdere il 7%
    appena si preme il tasto. Quell'importo va speso meglio: si toglie lo strumento
    dal livellamento e i suoi soldi vanno a chi e' piu' indietro. Si toglie *uno alla
    volta*, dal piu' piccolo, perche' togliendone uno tutti gli altri crescono e
    possono tornare a valere la pena da soli.

    Vale anche per cio' che non si puo' proprio comprare: un'obbligazione col taglio
    minimo a 1.000 e un acquisto da 400 euro non e' un'operazione piccola, e' un'
    operazione impossibile -- e lasciarla nel consiglio significherebbe non spendere
    quei soldi da nessuna parte.

    Se alla fine resta un solo acquisto lo si fa comunque, anche se caro: il
    versamento va investito, e non comprare niente non e' un'alternativa migliore.
    """
    # La liquidita' e' da dove vengono i soldi, non una cosa da comprare.
    active = {
        card_id: weight
        for card_id, weight in state.weights.items()
        if weight > 0 and card_id != CASH_ID
    }

    while True:
        weights = {card_id: active.get(card_id, 0.0) for card_id in state.weights}
        deltas = _buy_only_deltas(state.current, weights, investable)
        buys = {card_id: value for card_id, value in deltas.items() if value > CENT}
        if len(buys) <= 1:
            return deltas, buys

        unworthy = [
            card_id
            for card_id, value in buys.items()
            if not is_worth_executing(value, state.account)
            or not _is_executable(
                value,
                position_of(state, card_id),
                state.account,
                state.whole_quantities,
            )
        ]
        if not unworthy:
            return deltas, buys

        smallest = min(unworthy, key=lambda card_id: buys[card_id])
        active.pop(smallest, None)


def _buy_only_deltas(
    current: dict[str, float],
    weights: dict[str, float],
    contribution: float,
) -> dict[str, float]:
    """Come distribuire il versamento senza vendere nulla.

    Non e' una proporzione ai pesi obiettivo: comprare in proporzione lascerebbe
    intatto lo scostamento. Si compra invece *solo cio' che e' sotto peso*, e nella
    misura che lo riporta il piu' vicino possibile all'obiettivo.

    Formalmente si cerca il livello T (il controvalore che il portafoglio avrebbe
    se ogni posizione fosse al suo peso) tale che

        acquisto_i = max(0, w_i * T - valore_i)     e   somma(acquisto_i) = versamento

    Il primo termine e' zero per chi e' gia' sopra quel livello: quelli non si
    toccano, ed e' proprio il vincolo "non vendere". La somma cresce con T, quindi
    il T giusto esiste ed e' unico; lo si trova esattamente provando gli insiemi
    di posizioni "sotto il livello" in ordine, invece che per tentativi.
    """
    deltas = {card_id: 0.0 for card_id in current}
    if contribution <= CENT:
        return deltas

    # Chi non e' nel modello non si compra: il suo peso obiettivo e' zero.
    candidates = [card_id for card_id, weight in weights.items() if weight > 0]
    if not candidates:
        return deltas

    # Livello a cui ciascuno diventa "sotto peso": sotto questo T non lo si compra.
    breakpoints = sorted(
        candidates, key=lambda card_id: current[card_id] / (weights[card_id] / 100.0)
    )

    weight_sum = 0.0
    value_sum = 0.0
    level = 0.0
    for index, card_id in enumerate(breakpoints):
        weight_sum += weights[card_id] / 100.0
        value_sum += current[card_id]
        level = (contribution + value_sum) / weight_sum
        # Il livello e' quello giusto se comprende esattamente le posizioni fin qui:
        # la prossima deve restare fuori, cioe' essere gia' sopra il livello.
        if index + 1 < len(breakpoints):
            following = breakpoints[index + 1]
            if level > current[following] / (weights[following] / 100.0):
                continue
        break

    for card_id in candidates:
        target = weights[card_id] / 100.0 * level
        if target > current[card_id]:
            deltas[card_id] = target - current[card_id]
    return deltas


def executable(
    delta: float,
    position: Any,
    account: Any | None,
    whole_quantities: bool = False,
) -> tuple[float | None, float]:
    """La quantita' che si puo' davvero eseguire, e quanto si spende a eseguirla.

    Se l'intermediario non vende frazioni, 3,7 quote non sono un'operazione: se ne
    comprano 3, e il resto torna in cassa. Si arrotonda **per difetto** in entrambi i
    versi -- comprando per non sforare il versamento, vendendo per non vendere piu' di
    quanto si sia deciso.

    Le obbligazioni restano fuori: quotano per lotti (spesso 1.000 di nominale) che la
    app non conosce, e arrotondare all'unita' darebbe un numero eseguibile solo per
    finta. Meglio la quantita' frazionaria, che almeno si dichiara indicativa.
    """
    unit_value = _unit_value_eur(position)
    if not unit_value or abs(delta) <= CENT:
        return None, 0.0

    raw_quantity = delta / unit_value

    # Il passo di negoziazione: di quanto in quanto si puo' comprare questo strumento.
    # Per un'obbligazione e' il suo taglio (1.000 di nominale un BTP); per tutto il
    # resto e' una quota, se l'intermediario non vende frazioni; altrimenti non c'e'
    # passo e la quantita' resta com'e'.
    step = trading_step(position, account, whole_quantities)
    if step is None:
        return round(raw_quantity, 4), round(delta, 2)

    lots = math.floor(abs(raw_quantity) / step)
    if lots == 0:
        # Non si arriva nemmeno al passo minimo: non c'e' un'operazione da fare.
        return None, 0.0
    quantity = lots * step * (1 if raw_quantity > 0 else -1)
    return round(quantity, 4), round(quantity * unit_value, 2)


def group_legs(
    trade: GroupTrade, delta: float, state: RebalanceState
) -> list[RebalanceLeg]:
    """Le operazioni concrete di un gruppo: l'acquisto sul membro da comprare, la
    vendita divisa fra i membri nell'ordine di GroupTrade.sell_order."""
    if abs(delta) <= CENT:
        return []
    if delta > 0:
        parts = [(trade.buy, delta, trade.buy_position())]
    else:
        parts = [
            (member, -share, member.position)
            for member, share in trade.sell_split(-delta)
        ]
    legs = []
    for member, amount, position in parts:
        amount = round(amount, 2)
        quantity, effective = executable(
            amount, position, state.account, state.whole_quantities
        )
        gain = member.gain_pct
        legs.append(
            RebalanceLeg(
                card_id=member.card_id,
                card_name=member.name,
                isin=getattr(position, "isin", None),
                currency=getattr(position, "currency", None),
                delta_value=amount,
                suggested_quantity=quantity,
                last_price=getattr(position, "last_price", None),
                effective_value=effective,
                residual=round(amount - effective, 2),
                commission=commission(effective, state.account),
                fee_incidence_pct=fee_incidence_pct(effective, state.account),
                unrealized_gain_pct=round(gain, 2) if gain is not None else None,
            )
        )
    return legs


def _is_executable(
    delta: float,
    position: Any,
    account: Any | None,
    whole_quantities: bool = False,
) -> bool:
    """L'acquisto arriva almeno al passo minimo dello strumento?

    Una posizione che ancora non si possiede non ha un valore unitario da cui ricavare
    la quantita' (`executable` restituisce None): non e' che l'operazione sia
    impossibile, e' che la app non sa tradurla in quote. Non va scartata dal
    livellamento -- il consiglio in euro resta valido, ed e' quello che conta.
    """
    if position is None:
        return True
    quantity, _ = executable(delta, position, account, whole_quantities)
    return quantity is not None


def trading_step(
    position: Any,
    account: Any | None,
    whole_quantities: bool = False,
) -> float | None:
    """Di quanto in quanto si compra questo strumento. None = a piacere.

    Un'obbligazione non si compra a pezzi qualsiasi: quota per lotti, e il taglio e'
    una proprieta' del titolo (1.000 di nominale un BTP, spesso 100.000 un corporate),
    non dell'intermediario. Finche' la scheda non lo dichiara la app non lo sa, e non
    lo inventa: la quantita' resta frazionaria e dichiarata indicativa.

    Un certificato invece il passo ce l'ha comunque, anche senza lotto dichiarato:
    e' un pezzo, e mezzo pezzo non esiste. Non e' un'assunzione sull'intermediario
    come per gli ETF -- e' come e' fatto il titolo.

    Per tutto il resto il passo lo decide il broker -- una quota intera se non
    vende frazioni, niente se le vende -- oppure la modalita' PAC, che le quote
    le vuole intere per scelta, anche dove il broker venderebbe frazioni.
    """
    instrument_type = str(getattr(position, "instrument_type", "") or "")
    min_lot = getattr(position, "min_lot", None)
    lot = float(min_lot) if min_lot and float(min_lot) > 0 else None
    if instrument_type == "bond":
        return lot
    if instrument_type == "certificate":
        # Un certificato si compra a pezzi interi: non e' un nominale
        # divisibile come un'obbligazione, e nessun intermediario ne vende
        # mezzo. Il lotto, se dichiarato, e' un multiplo di quel pezzo; senza,
        # il passo resta uno -- che e' un fatto del titolo, non un'assunzione.
        return lot or 1.0
    if whole_quantities:
        return 1.0
    return None if allows_fractions(account) else 1.0


def _unit_value_eur(position: Any) -> float | None:
    """Quanto costa in EURO una unita' di questo strumento, adesso.

    Non e' `last_price`: quello e' il prezzo nella valuta di quotazione, e per le
    obbligazioni e' il *corso* (98,5 = 98,5% del nominale). Dividere un delta in euro
    per quel numero mescola due valute e ignora il corso: su Microsoft sbagliava del
    14% (il cambio USD), su un'obbligazione di cento volte.

    Il valore unitario giusto la posizione ce l'ha gia' dentro: controvalore in euro
    diviso quantita'. Cosi' cambio e corso sono inclusi per costruzione, e con lo stesso
    tasso usato per valorizzare -- i due numeri non possono divergere.
    """
    if position is None:
        return None
    quantity = float(getattr(position, "quantity", 0.0) or 0.0)
    market_value = getattr(position, "market_value", None)
    if market_value is None or abs(quantity) <= CENT:
        return None
    unit = float(market_value) / quantity
    return unit if unit > 0 else None
