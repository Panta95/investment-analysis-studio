"""Quale strumento di un gruppo di equivalenti comprare o vendere.

Il riallineamento ragiona sul gruppo, una posizione sola; per eseguire serve uno
strumento concreto, con il suo prezzo e il suo lotto. Si compra il membro scelto,
se no l'ultimo acquistato nel portafoglio: e' quello che si stava usando, e la
scelta di convenienza fatta allora vale finche' non la si cambia. Si vende prima
il membro scelto, poi il meno tassato: la plusvalenza latente piu' bassa per ogni
euro, a partire da quelli in perdita.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Literal

from app.db.instrument_cards import get_instrument_card
from app.schemas.equivalents import EquivalentRef
from app.schemas.transactions import EquivalentOption
from app.services.equivalents import member_map
from app.services.errors import ServiceError

_CENT = 0.005

BuyReason = Literal["chosen", "last_purchase", "largest", "first"]


@dataclass
class Member:
    card_id: str
    name: str
    #: La posizione aperta nel portafoglio; None se non posseduto.
    position: Any | None
    last_bought: str | None

    @property
    def value(self) -> float:
        return float(getattr(self.position, "market_value", None) or 0.0)

    @property
    def gain_pct(self) -> float | None:
        """Plusvalenza latente in % del controvalore: l'imponibile di ogni euro venduto."""
        pnl = getattr(self.position, "unrealized_pnl", None)
        if pnl is None or self.value <= _CENT:
            return None
        return float(pnl) / self.value * 100.0

    def option(self) -> EquivalentOption:
        gain = self.gain_pct
        return EquivalentOption(
            card_id=self.card_id,
            card_name=self.name,
            isin=getattr(self.position, "isin", None)
            or (get_instrument_card(self.card_id) or {}).get("isin"),
            held_value=round(self.value, 2),
            last_bought=self.last_bought,
            unrealized_gain_pct=round(gain, 2) if gain is not None else None,
        )


@dataclass
class GroupTrade:
    id: str
    name: str
    members: list[Member]
    buy: Member
    buy_reason: BuyReason
    #: Il membro da cui vendere per primo, se scelto.
    sell_first: Member | None = None
    _buy_position: Any | None = field(default=None, repr=False)

    def buy_position(self) -> Any | None:
        """La posizione del membro da comprare, o una costruita dal suo prezzo.

        Serve a tradurre gli euro in quote: per uno strumento non ancora posseduto
        la quantita' si ricava lo stesso, dal valore di una quota oggi.
        """
        if self.buy.position is not None:
            return self.buy.position
        if self._buy_position is None:
            from app.services.unit_values import unit_value

            unit = unit_value(self.buy.card_id)
            if unit is None or unit.value is None:
                return None
            card = unit.card
            self._buy_position = SimpleNamespace(
                card_id=self.buy.card_id,
                isin=card.get("isin"),
                currency=card.get("currency"),
                instrument_type=card.get("instrument_type"),
                min_lot=card.get("min_lot"),
                last_price=unit.price,
                quantity=1.0,
                market_value=unit.value,
            )
        return self._buy_position

    def sell_order(self) -> list[Member]:
        """I membri posseduti, nell'ordine in cui venderli."""
        held = [m for m in self.members if m.value > _CENT]
        held.sort(
            key=lambda m: (
                m is not self.sell_first,
                m.gain_pct is None,
                m.gain_pct if m.gain_pct is not None else 0.0,
                m.name.casefold(),
            )
        )
        return held

    def sell_split(self, amount: float) -> list[tuple[Member, float]]:
        """Come dividere una vendita (importo positivo) fra i membri."""
        legs = []
        remaining = amount
        for member in self.sell_order():
            if remaining <= _CENT:
                break
            share = min(remaining, member.value)
            legs.append((member, share))
            remaining -= share
        return legs


def _choose_buy(
    members: list[Member], chosen: str | None, order: dict[str, int]
) -> tuple[Member, BuyReason]:
    by_id = {m.card_id: m for m in members}
    if chosen in by_id:
        return by_id[chosen], "chosen"
    bought = [m for m in members if m.card_id in order]
    if bought:
        return max(bought, key=lambda m: order[m.card_id]), "last_purchase"
    held = [m for m in members if m.value > _CENT]
    if held:
        return max(held, key=lambda m: m.value), "largest"
    return members[0], "first"


def check_choices(
    refs: list[EquivalentRef], buy_with: list[str], sell_with: list[str]
) -> None:
    owner = member_map(refs)
    for card_id in [*buy_with, *sell_with]:
        if card_id not in owner:
            raise ServiceError(
                "Lo strumento scelto non fa parte di un gruppo di strumenti equivalenti."
            )
    for choices in (buy_with, sell_with):
        groups = [owner[c].id for c in choices]
        if len(set(groups)) != len(groups):
            raise ServiceError("Scegli un solo strumento per gruppo.")


def group_trades(
    refs: list[EquivalentRef],
    group_ids: set[str],
    held: dict[str, Any],
    transactions: list[dict],
    buy_with: list[str] = (),
    sell_with: list[str] = (),
) -> dict[str, GroupTrade]:
    """Le scelte di esecuzione per i gruppi che il riallineamento tocca."""
    # Le operazioni arrivano in ordine (data, inserimento): l'ultima vince, anche
    # fra due acquisti dello stesso giorno.
    last_bought: dict[str, str] = {}
    order: dict[str, int] = {}
    for index, tx in enumerate(transactions):
        if tx.get("type") == "buy" and tx.get("card_id"):
            last_bought[tx["card_id"]] = str(tx.get("trade_date") or "")
            order[tx["card_id"]] = index
    trades = {}
    for ref in refs:
        if ref.id not in group_ids or not ref.card_ids:
            continue
        members = []
        for card_id in ref.card_ids:
            position = held.get(card_id)
            name = getattr(position, "card_name", None) or (
                (get_instrument_card(card_id) or {}).get("name") or card_id
            )
            members.append(Member(card_id, name, position, last_bought.get(card_id)))
        buy, reason = _choose_buy(
            members, next((c for c in buy_with if c in ref.card_ids), None), order
        )
        sell_first = next(
            (m for m in members if m.card_id in sell_with and m.value > _CENT), None
        )
        trades[ref.id] = GroupTrade(ref.id, ref.name, members, buy, reason, sell_first)
    return trades
