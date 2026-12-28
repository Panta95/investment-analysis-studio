"""Ricostruzione delle posizioni dalle operazioni: quantita', carico e realizzato."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.services.errors import ServiceError
from app.services.fx import BASE_CURRENCY, normalize_currency
from app.services.portfolios import price_factor
from app.services.tax.engine import same_day_phase


class RealPortfolioError(ServiceError):
    pass


# Tolleranza per i confronti su quantita' frazionarie.
EPSILON = 1e-9


#: Operazioni che spostano capitale: entrano nel capitale investito, nel TIR e nei
#: flussi esterni della curva. Un trasferimento in ingresso c'e' dentro perche' il
#: denaro l'hai messo tu, anche se e' uscito da un altro conto: senza, il capitale
#: trasferito sembrerebbe apparso dal nulla e il rendimento risulterebbe gonfiato.
#: Uno split no: non muove un euro, moltiplica soltanto le quote.
CASH_FLOW_TYPES = {"buy", "sell", "redemption", "transfer_in", "tax_payment"}


DIVIDEND_TYPES = {"dividend"}


#: Operazioni che aumentano il posseduto al loro costo di carico.
ENTRY_TYPES = {"buy", "transfer_in"}


#: Operazioni che fanno uscire quantita' realizzando il risultato sul carico.
#: Il rimborso a scadenza e' una vendita nei conti: cambia solo il nome nel
#: registro, ed e' proprio quello il punto.
EXIT_TYPES = {"sell", "redemption"}


#: I campi della scheda che viaggiano con le operazioni (vedi la SELECT di
#: db/transactions): descrivono la posizione e dicono a price_routing dove ne
#: vivono i prezzi. Copiati tutti, e da una lista sola: ogni campo perso per
#: strada e' una chiave sotto cui i prezzi non si trovano piu'. Il listino e
#: l'identificativo, per esempio, ricostruiscono 'VWCE.MI' da 'VWCE'.
CARD_FIELDS = (
    "isin",
    "morningstar_security_id",
    "canonical_symbol",
    "yahoo_symbol",
    "price_provider",
    "fixed_yield",
    "exchange",
    "primary_identifier",
    "primary_identifier_type",
    "instrument_type",
    "maturity_date",
    "redemption_price",
    "min_lot",
    "quotation_mode",
    "bond_structure",
    "currency",
)


#: Operazioni che portano quantita' e prezzo (e che uno split va a rettificare).
PRICED_TYPES = {"buy", "sell", "redemption", "transfer_in"}


@dataclass(frozen=True)
class ReplayStep:
    """Quantita' e carico di una scheda subito dopo un'operazione."""

    trade_date: date
    card_id: str
    quantity: float
    cost_basis: float


@dataclass(frozen=True)
class ReplayResult:
    states: dict[str, dict[str, Any]]
    steps: list[ReplayStep]


def split_adjusted(transactions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Riporta le quantita' di ogni operazione al numero di quote di *oggi*.

    Uno split non si applica in avanti dalla sua data, e questo e' il punto meno
    ovvio di tutto il file. I prezzi storici che l'app usa per valorizzare
    (la colonna 'close' di Yahoo) sono gia' rettificati per gli split su tutta la
    serie: dopo un 4:1 la quotazione di tre anni fa risulta divisa per quattro.
    Se le quantita' restassero quelle davvero possedute allora, il controvalore di
    quel giorno risulterebbe un quarto di quello vero -- e la curva storica avrebbe
    uno scalino che non e' mai esistito.

    Quindi si fa la stessa cosa che fa il fornitore dei prezzi: si moltiplicano
    all'indietro le quantita' delle operazioni precedenti allo split, e se ne
    divide il prezzo. Il prodotto quantita' x prezzo non cambia, e infatti il costo
    di carico in euro e' invariante: uno split non ti fa ne' guadagnare ne' perdere,
    ti da' piu' pezzi dello stesso valore.
    """
    splits: dict[str, list[tuple[str, float]]] = {}
    for row in transactions:
        if str(row.get("type")) != "split":
            continue
        ratio = float(row.get("split_ratio") or 0)
        if ratio > 0 and ratio != 1:
            splits.setdefault(str(row["card_id"]), []).append(
                (str(row["trade_date"]), ratio)
            )
    if not splits:
        return transactions

    adjusted: list[dict[str, Any]] = []
    for row in transactions:
        card_splits = splits.get(str(row["card_id"]))
        if not card_splits or str(row.get("type")) not in PRICED_TYPES:
            adjusted.append(row)
            continue

        trade_date = str(row["trade_date"])
        factor = 1.0
        for split_date, ratio in card_splits:
            # Un'operazione fatta il giorno stesso dello split e' gia' espressa in
            # quote nuove: si rettifica solo cio' che viene prima.
            if trade_date < split_date:
                factor *= ratio
        if factor == 1.0:
            adjusted.append(row)
            continue

        row = dict(row)
        row["quantity"] = float(row.get("quantity") or 0) * factor
        if row.get("price") is not None:
            row["price"] = float(row["price"]) / factor
        adjusted.append(row)
    return adjusted


def replay(transactions: list[dict[str, Any]]) -> ReplayResult:
    """Rigioca le operazioni in ordine cronologico applicando il prezzo medio
    ponderato; solleva ServiceError se una vendita eccede il posseduto.

    Nello stesso giorno gli acquisti vengono prima delle vendite, come nel
    motore fiscale (same_day_phase): l'ordine di inserimento non conta.

    'states' e' lo stato finale per scheda (quantita', carico residuo,
    realizzato, dividendi, imposte pagate, metadati). 'steps' e' lo stesso
    stato fotografato dopo ogni operazione: serve a ricostruire il valore del
    portafoglio giorno per giorno senza duplicare questa logica.
    """
    ordered = split_adjusted(
        sorted(
            transactions,
            key=lambda row: (
                str(row.get("trade_date")),
                same_day_phase(str(row.get("type"))),
                str(row.get("created_at") or ""),
            ),
        )
    )
    states: dict[str, dict[str, Any]] = {}
    steps: list[ReplayStep] = []
    for row in ordered:
        card_id = str(row["card_id"])
        state = states.setdefault(
            card_id,
            {
                "card_id": card_id,
                "card_name": row.get("card_name"),
                "price_card_id": row.get("price_card_id"),
                **{field: row.get(field) for field in CARD_FIELDS},
                "quantity": 0.0,
                "cost_basis": 0.0,
                "realized_pnl": 0.0,
                "dividends": 0.0,
                "accrued_interest": 0.0,
                "taxes_paid": 0.0,
                #: Il carico nella valuta e nell'unita' di prezzo del titolo, oneri
                #: compresi: e' il prezzo medio che si confronta con l'ultimo prezzo.
                "price_cost": 0.0,
                #: L'ultimo acquisto, per accorgersi di quelli fatti dopo la
                #: scadenza del titolo (vedi _late_trade_warnings).
                "latest_entry_date": None,
            },
        )
        transaction_type = str(row["type"])
        factor = price_factor(state.get("instrument_type"))
        fx_rate = float(row.get("fx_rate") or 1)
        fees = money_in_eur(row.get("fees"), row.get("fees_currency"), fx_rate)
        tax = money_in_eur(row.get("tax"), row.get("tax_currency"), fx_rate)
        state["taxes_paid"] += tax
        # Il rateo e' nella valuta del titolo, come il prezzo.
        accrued = float(row.get("accrued_interest") or 0) * fx_rate
        # Su un titolo quotato tel quel il rateo e' gia' dentro il corso: va tolto
        # dal carico, o il prezzo medio conterebbe come capitale un anticipo di
        # interessi. Sul corso secco non c'e' niente da togliere, perche' non ci
        # e' mai entrato.
        inside_price = str(state.get("quotation_mode") or "") == "dirty"

        if transaction_type in ENTRY_TYPES:
            quantity = float(row["quantity"])
            price = float(row["price"])
            # L'imposta di un acquisto si paga col prezzo: entra nel carico come
            # le commissioni, o il risultato la conterebbe come guadagno.
            state["cost_basis"] += quantity * price * factor * fx_rate + fees + tax
            state["price_cost"] += quantity * price + (fees + tax) / fx_rate / factor
            if inside_price:
                state["cost_basis"] -= accrued
            state["accrued_interest"] += accrued
            state["quantity"] += quantity
            # Le righe arrivano in ordine di data: l'ultima scritta e' la piu'
            # recente.
            state["latest_entry_date"] = str(row["trade_date"])
        elif transaction_type in EXIT_TYPES:
            quantity = float(row["quantity"])
            price = float(row["price"])
            # Vendendo si incassa il rateo maturato: e' l'anticipo che torna
            # indietro, e riduce quello netto pagato nel periodo.
            state["accrued_interest"] -= accrued
            if quantity > state["quantity"] + EPSILON:
                name = state.get("card_name") or card_id
                verb = "Rimborso" if transaction_type == "redemption" else "Vendita"
                raise RealPortfolioError(
                    f"{verb} di {quantity:g} quote di {name} in data "
                    f"{row.get('trade_date')}, ma a quella data ne risultano "
                    f"{state['quantity']:g}: correggi le operazioni."
                )
            avg_cost = (
                state["cost_basis"] / state["quantity"] if state["quantity"] else 0.0
            )
            # Quanto di cio' che si incassa e' capitale. Su un titolo tel quel il
            # corso comprende il rateo, che e' interesse: lasciarlo dentro
            # gonfierebbe la plusvalenza di un importo che plusvalenza non e'.
            proceeds = quantity * price * factor * fx_rate
            if inside_price:
                proceeds -= accrued
            state["realized_pnl"] += proceeds - quantity * avg_cost - fees - tax
            state["cost_basis"] -= quantity * avg_cost
            if state["quantity"]:
                state["price_cost"] -= (
                    state["price_cost"] * quantity / state["quantity"]
                )
            state["quantity"] -= quantity
            if state["quantity"] <= EPSILON:
                state["quantity"] = 0.0
                state["cost_basis"] = 0.0
                state["price_cost"] = 0.0
        elif transaction_type == "split":
            # Le quote sono gia' state moltiplicate a monte, su tutte le operazioni
            # precedenti (vedi split_adjusted): qui non resta niente da fare. La
            # riga esiste comunque, e lo snapshot qui sotto la fotografa: cosi' la
            # curva storica ha un punto anche il giorno dello split.
            pass
        elif transaction_type == "dividend":
            state["dividends"] += float(row.get("amount_eur") or 0)

        steps.append(
            ReplayStep(
                trade_date=date.fromisoformat(str(row["trade_date"])),
                card_id=card_id,
                quantity=float(state["quantity"]),
                cost_basis=float(state["cost_basis"]),
            )
        )

    return ReplayResult(states=states, steps=steps)


def money_in_eur(value: Any, currency: Any, fx_rate: float) -> float:
    """Porta in euro un importo accessorio (commissioni, imposta).

    La valuta e' una scelta dell'utente per ogni operazione, e non e' pignoleria:
    su un titolo in dollari un broker italiano addebita spesso in euro, mentre
    Interactive Brokers addebita in dollari. Chi e' gia' in euro non passa per il
    cambio; chi non lo e' usa lo stesso cambio del prezzo, cosi' l'intera
    operazione ha un solo tasso e i conti tornano.
    """
    amount = float(value or 0)
    normalized = normalize_currency(currency) or BASE_CURRENCY
    return amount if normalized == BASE_CURRENCY else amount * fx_rate


def card_metadata(card: dict[str, Any]) -> dict[str, Any]:
    return {"card_name": card.get("name"), **{f: card.get(f) for f in CARD_FIELDS}}
