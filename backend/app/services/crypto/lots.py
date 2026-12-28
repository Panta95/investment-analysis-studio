"""Il motore LIFO delle cripto: strati, cessioni, proventi (giro C7).

Calcolo puro e ricomputabile, senza stato salvato, come il motore dello
zainetto: riceve strati di apertura, operazioni e anagrafica, e restituisce gli
strati aperti, l'effetto di ogni operazione e i conti per anno. Le regole sono
quelle di docs/technical/cripto.md, §5.2:

- M1 strato di apertura con la sua data; le operazioni fino all'istante
  d'inizio non contano (le quantita' sono gia' negli strati);
- M2 acquisto: strato con la quantita' ricevuta e il costo in euro speso,
  commissione in euro compresa;
- M3 scambio non rilevante: consuma LIFO cio' che esce (e la commissione nello
  stesso asset) e passa il costo agli strati ricevuti, datati allo scambio;
- M4 vendita o scambio rilevante: risultato = corrispettivo - costo consumato;
  l'asset ricevuto nasce al valore del corrispettivo;
- M5 commissione in cripto: consuma la quantita', il costo torna sullo strato
  piu' recente rimasto (o resta «senza quantita'» se l'asset si azzera);
- M6 trasferimento: nessun effetto, salvo la sua commissione;
- M7 provento: strato al valore di ricezione, che e' anche il provento
  dell'anno; non dichiarato o escluso: costo zero e nessun provento;
- M8/M9 rettifica: in piu' con il costo indicato (zero se manca); in meno come
  M5 oppure con il costo che esce;
- M10 uscita senza contropartita: il costo esce e si elenca a parte; con «vale
  come minusvalenza» e' un realizzo a corrispettivo zero;
- M11 cessione oltre gli strati: la parte scoperta ha costo zero e un avviso;
- M12 pagamento in cripto: cessione al valore del giorno;
- M13 esclusione: un provento nasce a costo zero; una cessione non da'
  risultato e il costo consumato esce con la quantita';
- M14 rettifica di costo: cambia il costo degli strati aperti in proporzione
  alla quantita', senza toccare le quantita' (deciso dall'utente il 14/11/2026).

Le valute (euro, dollaro) non hanno strati. L'anno di un evento e' quello in
ora italiana.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

ZERO = Decimal(0)
_ROME = ZoneInfo("Europe/Rome")
#: Sotto questa quantita' uno strato e' esaurito: resti di arrotondamento.
_DUST = Decimal("1e-18")
#: Uno scoperto entro questa frazione della quantita' ceduta e' arrotondamento
#: (i decimali dell'Excel hanno 15 cifre), non una cessione oltre gli strati.
_ROUNDING = Decimal("1e-10")
#: Sotto questo scarto in euro una rettifica di costo e' applicata per intero.
_COST_ROUNDING = Decimal("0.000001")
#: Prezzo in euro di un asset in un istante; None se non c'e'.
PriceFn = Callable[[str, str], Decimal | None]


def _dec(value: Any) -> Decimal:
    return Decimal(str(value)) if value not in (None, "") else ZERO


def year_of(at: str) -> int:
    """L'anno di un istante in ora italiana: quello della dichiarazione."""
    moment = datetime.fromisoformat(at.replace("Z", "+00:00"))
    return moment.astimezone(_ROME).year


@dataclass
class Lot:
    id: str
    asset_id: str
    acquired_at: str
    origin: str  # id dell'operazione, o «opening:<riferimento>»
    origin_kind: str
    quantity: Decimal
    cost: Decimal
    initial_quantity: Decimal
    initial_cost: Decimal
    consumed_by: list[dict[str, Any]] = field(default_factory=list)
    #: Rettifiche di costo che lo hanno toccato (M14), con l'importo.
    adjusted_by: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Effect:
    """Cosa ha fatto un'operazione agli strati e ai conti dell'anno."""

    operation_id: str
    at: str
    kind: str
    year: int
    relevant: bool | None = None
    excluded: bool = False
    consumed: list[dict[str, Any]] = field(default_factory=list)
    created: list[dict[str, Any]] = field(default_factory=list)
    cost_back: list[dict[str, Any]] = field(default_factory=list)
    proceeds: Decimal | None = None
    cost_basis: Decimal = ZERO
    result: Decimal | None = None
    income: Decimal | None = None
    cost_exited: Decimal = ZERO
    #: Rettifica di costo (M14): per asset, l'importo applicato agli strati.
    cost_shift: list[dict[str, Any]] = field(default_factory=list)
    reduced_rate: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass
class Outcome:
    lots: dict[str, list[Lot]]
    effects: list[Effect]
    #: Costo rimasto su un asset senza piu' quantita' (M5 su un asset azzerato).
    orphan_cost: dict[str, Decimal]
    #: Quantita' cedute oltre gli strati, per asset (M11).
    short: dict[str, Decimal]
    cost_entered: Decimal
    warnings: list[dict[str, Any]]


class Engine:
    def __init__(
        self,
        assets: dict[str, dict[str, Any]],
        price: PriceFn,
        relevant_on: Callable[[dict[str, Any], str], bool],
    ) -> None:
        self.assets = assets
        self.price = price
        self.relevant_on = relevant_on
        self.lots: dict[str, list[Lot]] = defaultdict(list)
        self.orphan: dict[str, Decimal] = defaultdict(Decimal)
        self.short: dict[str, Decimal] = defaultdict(Decimal)
        self.cost_entered = ZERO
        self.effects: list[Effect] = []
        self._counter = 0

    # ---------------------------------------------------------------- strati

    def fiat(self, asset_id: str) -> bool:
        asset = self.assets.get(asset_id)
        return asset is None or asset.get("kind") == "fiat"

    def _new_lot(
        self,
        asset_id: str,
        quantity: Decimal,
        cost: Decimal,
        at: str,
        origin: str,
        origin_kind: str,
    ) -> Lot:
        self._counter += 1
        lot = Lot(
            id=f"L{self._counter}",
            asset_id=asset_id,
            acquired_at=at,
            origin=origin,
            origin_kind=origin_kind,
            quantity=quantity,
            cost=cost,
            initial_quantity=quantity,
            initial_cost=cost,
        )
        stack = self.lots[asset_id]
        # Un'apertura puo' avere una data qualunque: la pila resta in ordine.
        position = len(stack)
        while position and stack[position - 1].acquired_at > at:
            position -= 1
        stack.insert(position, lot)
        return lot

    def opening(self, lots: Iterable[dict[str, Any]]) -> None:
        for item in lots:
            if self.fiat(str(item["asset_id"])):
                continue
            lot = self._new_lot(
                str(item["asset_id"]),
                _dec(item["quantity"]),
                _dec(item["cost_eur"]),
                str(item["acquired_at"]),
                f"opening:{item.get('source_ref') or ''}",
                "opening",
            )
            self.cost_entered += lot.cost

    def consume(
        self, asset_id: str, quantity: Decimal, effect: Effect, role: str
    ) -> Decimal:
        """Scarica LIFO; restituisce il costo consumato. La parte scoperta costa zero."""
        stack = self.lots[asset_id]
        left = quantity
        cost = ZERO
        while left > 0 and stack:
            lot = stack[-1]
            take = min(left, lot.quantity)
            part = lot.cost if take == lot.quantity else lot.cost * take / lot.quantity
            lot.quantity -= take
            lot.cost -= part
            left -= take
            cost += part
            lot.consumed_by.append(
                {
                    "operation_id": effect.operation_id,
                    "quantity": take,
                    "cost": part,
                    "role": role,
                }
            )
            effect.consumed.append(
                {
                    "asset_id": asset_id,
                    "lot_id": lot.id,
                    "acquired_at": lot.acquired_at,
                    "quantity": take,
                    "cost": part,
                    "role": role,
                }
            )
            if lot.quantity <= _DUST:
                stack.pop()
                if lot.cost:  # resti di arrotondamento del costo
                    cost += lot.cost
                    lot.cost = ZERO
        if left > max(_DUST, quantity * _ROUNDING):
            self.short[asset_id] += left
            effect.consumed.append(
                {
                    "asset_id": asset_id,
                    "lot_id": None,
                    "acquired_at": None,
                    "quantity": left,
                    "cost": ZERO,
                    "role": role,
                }
            )
            symbol = self.assets.get(asset_id, {}).get("symbol", asset_id)
            effect.warnings.append(
                f"crypto.lots_short: {symbol} ceduto oltre gli strati per "
                f"{_plain(left)}; la parte scoperta ha costo zero."
            )
        return cost

    def cost_back(self, asset_id: str, cost: Decimal, effect: Effect) -> None:
        """M5: il costo consumato da una commissione torna sullo strato piu' recente."""
        if not cost:
            return
        stack = self.lots[asset_id]
        if stack:
            stack[-1].cost += cost
            effect.cost_back.append(
                {"asset_id": asset_id, "lot_id": stack[-1].id, "cost": cost}
            )
        else:
            self.orphan[asset_id] += cost
            effect.cost_back.append(
                {"asset_id": asset_id, "lot_id": None, "cost": cost}
            )

    def shift_cost(self, asset_id: str, delta: Decimal, effect: Effect) -> None:
        """M14: cambia il costo degli strati aperti, in proporzione alla quantita'.

        Ogni unita' aperta riceve la stessa quota in euro. In meno nessuno
        strato scende sotto zero: cio' che uno strato non puo' dare lo danno gli
        altri; oltre il costo di tutti gli strati la rettifica si ferma, con un
        avviso. Il conto del costo (entrato o uscito) lo fa l'operazione, sul
        netto: uno spostamento fra asset non entra e non esce.
        """
        stack = [lot for lot in self.lots[asset_id] if lot.quantity > 0]
        symbol = self.assets.get(asset_id, {}).get("symbol", asset_id)
        if not stack:
            effect.warnings.append(
                f"crypto.cost_no_lots: {symbol} non ha strati aperti a quella data; "
                "la rettifica di costo non tocca niente."
            )
            effect.cost_shift.append({"asset_id": asset_id, "eur": ZERO})
            return
        shares: dict[str, Decimal] = {lot.id: ZERO for lot in stack}
        left = delta
        open_lots = list(stack)
        # In meno: si ripartisce sulle unita' degli strati che hanno ancora costo,
        # finche' resta qualcosa da togliere o costo da cui toglierlo.
        while left and open_lots:
            quantity = sum((lot.quantity for lot in open_lots), ZERO)
            capped = []
            given = ZERO
            for lot in open_lots:
                part = left * lot.quantity / quantity
                room = lot.cost + shares[lot.id]
                if part < 0 and -part >= room:
                    part = -room
                    capped.append(lot)
                shares[lot.id] += part
                given += part
            left -= given
            if left >= 0 or not capped:
                break
            open_lots = [lot for lot in open_lots if lot not in capped]
        applied = ZERO
        for lot in stack:
            part = shares[lot.id]
            if not part:
                continue
            lot.cost += part
            applied += part
            lot.adjusted_by.append({"operation_id": effect.operation_id, "cost": part})
        if delta < 0 and applied > delta + _COST_ROUNDING:
            effect.warnings.append(
                f"crypto.cost_beyond_lots: il costo degli strati di {symbol} non "
                f"basta; tolti {_plain(-applied)} € invece di {_plain(-delta)} €."
            )
        effect.cost_shift.append({"asset_id": asset_id, "eur": applied})

    def create(
        self,
        asset_id: str,
        quantity: Decimal,
        cost: Decimal,
        effect: Effect,
        *,
        fresh: bool = True,
    ) -> None:
        """Uno strato nuovo; `fresh` se il costo entra adesso (non passa da un altro)."""
        lot = self._new_lot(
            asset_id, quantity, cost, effect.at, effect.operation_id, effect.kind
        )
        if fresh:
            self.cost_entered += cost
        effect.created.append(
            {"asset_id": asset_id, "lot_id": lot.id, "quantity": quantity, "cost": cost}
        )

    # ---------------------------------------------------------------- valori

    def fiat_eur(self, leg: dict[str, Any], at: str) -> Decimal | None:
        """Gli euro di una gamba in valuta: l'euro vale 1, le altre al cambio."""
        quantity = abs(_dec(leg["quantity"]))
        asset = self.assets.get(str(leg["asset_id"])) or {}
        if asset.get("fiat_currency") == "EUR":
            return quantity
        price = self.price(str(leg["asset_id"]), at)
        return quantity * price if price is not None else None

    def market_value(self, legs: list[dict[str, Any]], at: str) -> Decimal | None:
        total = ZERO
        for leg in legs:
            if self.fiat(str(leg["asset_id"])):
                value = self.fiat_eur(leg, at)
            else:
                price = self.price(str(leg["asset_id"]), at)
                value = (
                    abs(_dec(leg["quantity"])) * price if price is not None else None
                )
            if value is None:
                return None
            total += value
        return total

    def split(
        self, legs: list[dict[str, Any]], cost: Decimal, at: str, effect: Effect
    ) -> list[Decimal]:
        """Il costo fra piu' asset ricevuti: come indicato, o per controvalore."""
        if len(legs) == 1:
            return [cost]
        if all(leg.get("cost_eur") not in (None, "") for leg in legs):
            given = [_dec(leg["cost_eur"]) for leg in legs]
            if abs(sum(given) - cost) > Decimal("0.01"):
                effect.warnings.append(
                    "crypto.cost_split_differs: la ripartizione indicata "
                    f"({_plain(sum(given))} €) non è il costo consumato "
                    f"({_plain(cost)} €)."
                )
            return given
        values = [self.market_value([leg], at) for leg in legs]
        if any(value is None for value in values) or not sum(values):  # type: ignore[arg-type]
            effect.warnings.append(
                "crypto.cost_split_even: senza prezzi il costo si divide in parti "
                "uguali fra gli asset ricevuti."
            )
            return [cost / len(legs)] * len(legs)
        total = sum(values)  # type: ignore[arg-type]
        return [cost * value / total for value in values]  # type: ignore[operator]

    # ---------------------------------------------------------------- operazioni

    def apply(self, operation: dict[str, Any]) -> Effect:
        kind = operation["kind"]
        effect = Effect(
            operation_id=str(operation["id"]),
            at=str(operation["at"]),
            kind=kind,
            year=year_of(str(operation["at"])),
            excluded=bool(operation.get("tax_exclusion")),
        )
        legs = operation["legs"]
        ins = [leg for leg in legs if leg["role"] == "in"]
        outs = [leg for leg in legs if leg["role"] == "out"]
        fees = [leg for leg in legs if leg["role"] == "fee"]
        crypto_ins = [leg for leg in ins if not self.fiat(str(leg["asset_id"]))]
        crypto_outs = [leg for leg in outs if not self.fiat(str(leg["asset_id"]))]
        fiat_outs = [leg for leg in outs if self.fiat(str(leg["asset_id"]))]
        fiat_ins = [leg for leg in ins if self.fiat(str(leg["asset_id"]))]
        fiat_fees = [leg for leg in fees if self.fiat(str(leg["asset_id"]))]
        crypto_fees = [leg for leg in fees if not self.fiat(str(leg["asset_id"]))]
        out_assets = {str(leg["asset_id"]) for leg in crypto_outs}

        if kind == "buy" or (kind == "opening"):
            spent = ZERO
            missing = False
            for leg in fiat_outs + fiat_fees:
                value = self.fiat_eur(leg, effect.at)
                if value is None:
                    missing = True
                else:
                    spent += value
            if kind == "opening":
                spent = _dec(operation.get("eur_value"))
            if missing:
                effect.warnings.append(
                    "crypto.fx_missing: manca il cambio della valuta spesa; il costo "
                    "è parziale."
                )
            costs = self._given_or_split(crypto_ins, spent, effect)
            for leg, cost in zip(crypto_ins, costs, strict=True):
                self.create(str(leg["asset_id"]), _dec(leg["quantity"]), cost, effect)
            self._fees(crypto_fees, effect)

        elif kind in ("swap", "sell"):
            self._exchange(
                operation,
                effect,
                crypto_ins,
                crypto_outs,
                fiat_ins,
                fiat_outs,
                fiat_fees,
                crypto_fees,
                out_assets,
            )

        elif kind == "transfer" or kind == "fee":
            self._fees(crypto_fees, effect)
            external = operation.get("subtype") in ("deposit", "withdrawal")
            for asset_id, quantity in self._unmatched_transfer(
                crypto_ins, crypto_outs
            ).items():
                if quantity > 0:
                    # Una cripto che arriva da fuori senza acquisto.
                    self.create(asset_id, quantity, ZERO, effect)
                    effect.warnings.append(
                        "crypto.transfer_in_from_outside: una cripto arriva da fuori "
                        "senza acquisto; entra a costo zero."
                    )
                elif external:
                    cost = self.consume(asset_id, -quantity, effect, "out")
                    effect.cost_exited += cost
                    effect.warnings.append(
                        "crypto.transfer_out_to_outside: una cripto esce verso "
                        "l'esterno senza cessione; il suo costo esce."
                    )
                else:
                    # Fra venue proprie arriva meno di quanto parte: e' una
                    # commissione trattenuta, e il costo resta (M5).
                    cost = self.consume(asset_id, -quantity, effect, "fee")
                    self.cost_back(asset_id, cost, effect)

        elif kind == "reward":
            value = (
                _dec(operation["eur_value"])
                if operation.get("eur_value") is not None
                else None
            )
            counted = operation.get("declared") is not False and not effect.excluded
            if value is None and counted:
                effect.warnings.append(
                    "crypto.value_missing: provento senza controvalore; nasce a "
                    "costo zero finché non lo valuti."
                )
            cost = value if (counted and value is not None) else ZERO
            effect.income = value if counted else None
            costs = self._given_or_split(crypto_ins, cost, effect)
            for leg, part in zip(crypto_ins, costs, strict=True):
                self.create(str(leg["asset_id"]), _dec(leg["quantity"]), part, effect)
            self._fees(crypto_fees, effect)

        elif kind == "adjustment" and operation.get("subtype") == "cost":
            for leg in crypto_ins:
                self.shift_cost(str(leg["asset_id"]), _dec(leg.get("cost_eur")), effect)
            net = sum((item["eur"] for item in effect.cost_shift), ZERO)
            if net > 0:
                self.cost_entered += net
            else:
                effect.cost_exited -= net

        elif kind == "adjustment":
            for leg in crypto_ins:
                self.create(
                    str(leg["asset_id"]),
                    _dec(leg["quantity"]),
                    _dec(leg.get("cost_eur")),
                    effect,
                )
            for leg in crypto_outs:
                asset_id = str(leg["asset_id"])
                cost = self.consume(asset_id, abs(_dec(leg["quantity"])), effect, "out")
                if operation.get("adjustment_cost") == "exits":
                    effect.cost_exited += cost
                else:
                    self.cost_back(asset_id, cost, effect)
            self._fees(crypto_fees, effect)

        elif kind == "spend":
            cost = ZERO
            for leg in crypto_outs:
                cost += self.consume(
                    str(leg["asset_id"]), abs(_dec(leg["quantity"])), effect, "out"
                )
            self._fees(crypto_fees, effect)
            if operation.get("as_loss") and not effect.excluded:
                effect.relevant = True
                effect.proceeds = ZERO
                effect.cost_basis = cost
                effect.result = -cost
            else:
                effect.cost_exited += cost

        self.effects.append(effect)
        return effect

    def _given_or_split(
        self, legs: list[dict[str, Any]], cost: Decimal, effect: Effect
    ) -> list[Decimal]:
        if not legs:
            return []
        return self.split(legs, cost, effect.at, effect)

    def _fees(self, legs: list[dict[str, Any]], effect: Effect) -> None:
        for leg in legs:
            asset_id = str(leg["asset_id"])
            cost = self.consume(asset_id, abs(_dec(leg["quantity"])), effect, "fee")
            self.cost_back(asset_id, cost, effect)

    @staticmethod
    def _unmatched_transfer(
        ins: list[dict[str, Any]], outs: list[dict[str, Any]]
    ) -> dict[str, Decimal]:
        net: dict[str, Decimal] = defaultdict(Decimal)
        for leg in ins + outs:
            net[str(leg["asset_id"])] += _dec(leg["quantity"])
        return {
            asset: quantity for asset, quantity in net.items() if abs(quantity) > _DUST
        }

    def _exchange(
        self,
        operation: dict[str, Any],
        effect: Effect,
        crypto_ins: list[dict[str, Any]],
        crypto_outs: list[dict[str, Any]],
        fiat_ins: list[dict[str, Any]],
        fiat_outs: list[dict[str, Any]],
        fiat_fees: list[dict[str, Any]],
        crypto_fees: list[dict[str, Any]],
        out_assets: set[str],
    ) -> None:
        kind = operation["kind"]
        relevant = self._relevant(operation, crypto_ins)
        effect.relevant = relevant
        # Cio' che esce, con la commissione nello stesso asset (M3).
        joined = [leg for leg in crypto_fees if str(leg["asset_id"]) in out_assets]
        others = [leg for leg in crypto_fees if str(leg["asset_id"]) not in out_assets]
        consumed = ZERO
        for leg in crypto_outs + joined:
            consumed += self.consume(
                str(leg["asset_id"]), abs(_dec(leg["quantity"])), effect, leg["role"]
            )
        if not relevant:
            # Gli euro spesi nello scambio (rari) si aggiungono al costo ricevuto.
            extra = sum(
                (
                    self.fiat_eur(leg, effect.at) or ZERO
                    for leg in fiat_outs + fiat_fees
                ),
                ZERO,
            )
            if fiat_ins:
                effect.warnings.append(
                    "crypto.fiat_in_not_relevant: uno scambio non rilevante riceve "
                    "euro; gli euro non hanno strati."
                )
            self.cost_entered += extra
            if crypto_ins:
                costs = self.split(crypto_ins, consumed + extra, effect.at, effect)
                for leg, cost in zip(crypto_ins, costs, strict=True):
                    self.create(
                        str(leg["asset_id"]),
                        _dec(leg["quantity"]),
                        cost,
                        effect,
                        fresh=False,
                    )
                # Una ripartizione indicata che non torna crea o toglie costo.
                self.cost_entered += sum(costs, ZERO) - consumed - extra
            elif consumed or extra:
                effect.cost_exited += consumed + extra
            self._fees(others, effect)
            return
        proceeds = self._proceeds(
            operation, effect, crypto_ins, crypto_outs, fiat_ins, fiat_fees
        )
        effect.cost_basis = consumed
        if effect.excluded:
            # M13: niente risultato; il costo consumato esce con la quantita'.
            effect.cost_exited += consumed
            effect.proceeds = proceeds
        else:
            effect.proceeds = proceeds
            effect.result = proceeds - consumed if proceeds is not None else None
        sold = [self.assets.get(str(leg["asset_id"]), {}) for leg in crypto_outs]
        effect.reduced_rate = bool(sold) and all(a.get("emt_euro") for a in sold)
        if crypto_ins:
            base = proceeds if proceeds is not None else ZERO
            costs = self.split(crypto_ins, base, effect.at, effect)
            for leg, cost in zip(crypto_ins, costs, strict=True):
                self.create(str(leg["asset_id"]), _dec(leg["quantity"]), cost, effect)
        self._fees(others, effect)
        if kind == "sell" and not crypto_outs:
            effect.warnings.append(
                "crypto.sell_without_crypto: una vendita senza cripto."
            )

    def _relevant(
        self, operation: dict[str, Any], crypto_ins: list[dict[str, Any]]
    ) -> bool:
        forced = operation.get("relevance") or "auto"
        if forced != "auto":
            return forced == "yes"
        if operation["kind"] == "sell":
            return True
        return any(
            self.relevant_on(self.assets.get(str(leg["asset_id"]), {}), operation["at"])
            for leg in crypto_ins
        )

    def _proceeds(
        self,
        operation: dict[str, Any],
        effect: Effect,
        crypto_ins: list[dict[str, Any]],
        crypto_outs: list[dict[str, Any]],
        fiat_ins: list[dict[str, Any]],
        fiat_fees: list[dict[str, Any]],
    ) -> Decimal | None:
        """Il corrispettivo in euro: euro ricevuti meno commissioni in euro, o il valore."""
        fees = sum((self.fiat_eur(leg, effect.at) or ZERO for leg in fiat_fees), ZERO)
        if fiat_ins and not crypto_ins:
            received = [self.fiat_eur(leg, effect.at) for leg in fiat_ins]
            if all(value is not None for value in received):
                return sum(received, ZERO) - fees  # type: ignore[arg-type]
        if operation.get("eur_value") is not None:
            return _dec(operation["eur_value"]) - fees
        value = (
            self.market_value(crypto_ins + fiat_ins, effect.at)
            if (crypto_ins or fiat_ins)
            else None
        )
        if value is None:
            value = self.market_value(crypto_outs, effect.at)
        if value is None:
            effect.warnings.append(
                "crypto.value_missing: cessione senza controvalore e senza prezzi; "
                "il risultato manca finché non la valuti."
            )
            return None
        return value - fees


def _plain(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def run(
    *,
    assets: dict[str, dict[str, Any]],
    operations: list[dict[str, Any]],
    opening_lots: list[dict[str, Any]],
    start: str | None,
    price: PriceFn,
    relevant_on: Callable[[dict[str, Any], str], bool],
) -> Outcome:
    """Rigioca le operazioni dopo `start` sugli strati di apertura.

    Le operazioni arrivano in ordine di istante e, a parita', d'inserimento.
    """
    engine = Engine(assets, price, relevant_on)
    engine.opening(opening_lots if start else [])
    for operation in operations:
        if start and str(operation["at"]) <= start:
            continue
        engine.apply(operation)
    warnings = [
        {"operation_id": effect.operation_id, "at": effect.at, "message": message}
        for effect in engine.effects
        for message in effect.warnings
    ]
    return Outcome(
        lots={k: v for k, v in engine.lots.items() if v},
        effects=engine.effects,
        orphan_cost={k: v for k, v in engine.orphan.items() if v},
        short={k: v for k, v in engine.short.items() if v},
        cost_entered=engine.cost_entered,
        warnings=warnings,
    )
