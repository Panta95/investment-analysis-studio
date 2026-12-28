"""Il passaggio da uno stato del portafoglio al suo target, diviso nel tempo.

Aritmetica pura, senza database: chi chiama porta valori, prezzi e pesi.

Il totale da dividere e' cio' che c'e' -- strumenti, liquidita' e versamento -- e
ogni voce del target ne riceve la sua parte. La differenza con oggi e' l'operazione:
si vende cio' che eccede, si compra cio' che manca. Vendite e acquisti hanno
ciascuno il suo calendario, perche' di solito si vende subito e si compra a rate.

Le quantita' si arrotondano **per difetto** al passo dello strumento, in entrambi i
versi: comprando per non spendere piu' del previsto, vendendo per non vendere piu'
di quanto si sia deciso. Fa eccezione l'uscita completa da uno strumento che il
target non prevede piu': si vende tutto, frazioni comprese.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.schemas.portfolio_states import PlanOrder, PlanStep
from app.services.dates import shift_months

_CENT = 0.005

#: Ogni cadenza come unita' di calendario e numero di unita' fra due rate.
CADENCES = {
    "weekly": ("weeks", 1),
    "biweekly": ("weeks", 2),
    "monthly": ("months", 1),
    "bimonthly": ("months", 2),
    "quarterly": ("months", 3),
}


@dataclass(frozen=True)
class Holding:
    """Una voce dello stato o del target. value e' 0 per cio' che non si possiede."""

    key: str
    label: str
    value: float
    quantity: float | None = None
    #: Euro per quota (per unita' di nominale); None se non si conosce il prezzo.
    unit_value: float | None = None
    #: Di quanto in quanto si negozia; None = quantita' libera.
    step: float | None = None
    #: Una voce generica (i titoli di stato): si compra in euro, mai in quote.
    placeholder: bool = False


@dataclass(frozen=True)
class Schedule:
    months: int
    cadence: str = "monthly"


@dataclass
class Trade:
    holding: Holding
    target_value: float
    delta: float
    side: str = "hold"
    quantity: float | None = None
    #: Controvalore eseguito, positivo in entrambi i versi.
    amount: float = 0.0
    full_exit: bool = False

    @property
    def residual(self) -> float:
        signed = self.amount if self.side == "buy" else -self.amount
        return self.delta - signed

    @property
    def final_value(self) -> float:
        signed = self.amount if self.side == "buy" else -self.amount
        return self.holding.value + signed

    @property
    def final_quantity(self) -> float | None:
        if self.holding.quantity is None and self.holding.value > _CENT:
            return None
        current = self.holding.quantity or 0.0
        if self.quantity is None:
            return current if self.side == "hold" else None
        signed = self.quantity if self.side == "buy" else -self.quantity
        return round(current + signed, 6)


@dataclass
class Transition:
    total: float
    trades: list[Trade]
    steps: list[PlanStep]
    cash_after: float
    min_cash: float
    min_cash_date: date | None = None
    sell_dates: list[date] = field(default_factory=list)
    buy_dates: list[date] = field(default_factory=list)


def schedule_dates(start: date, schedule: Schedule) -> list[date]:
    """Le date delle rate: la prima all'inizio, poi una per periodo nell'orizzonte.

    Sei mesi a cadenza mensile sono sei rate, dall'inizio al quinto mese: l'ultima
    cade dentro l'orizzonte, non dopo. Le date si contano sempre dall'inizio, cosi'
    un 31 non scivola al 28 per il resto del piano dopo febbraio.
    """
    unit, every = CADENCES[schedule.cadence]
    if schedule.months <= 0:
        return [start]
    if unit == "months":
        count = math.ceil(schedule.months / every)
        return [shift_months(start, index * every) for index in range(count)]
    days = (shift_months(start, schedule.months) - start).days
    count = max(1, math.ceil(days / (7 * every)))
    return [start + timedelta(weeks=index * every) for index in range(count)]


def size_trade(holding: Holding, target_value: float, in_target: bool) -> Trade:
    """Quanto comprare o vendere di una voce per portarla al suo target."""
    delta = target_value - holding.value
    trade = Trade(holding, target_value, delta)
    if abs(delta) <= _CENT:
        return trade
    side = "buy" if delta > 0 else "sell"
    if side == "sell" and not in_target and holding.quantity:
        trade.side, trade.full_exit = side, True
        trade.quantity, trade.amount = holding.quantity, holding.value
        return trade
    unit = holding.unit_value
    if holding.placeholder or not unit:
        # Si sa quanto, non in che quote: il consiglio resta in euro.
        trade.side, trade.amount = side, abs(delta)
        return trade
    raw = abs(delta) / unit
    if holding.step:
        quantity = math.floor(raw / holding.step + 1e-9) * holding.step
    else:
        quantity = math.floor(raw * 10_000) / 10_000
    if side == "sell" and holding.quantity is not None:
        quantity = min(quantity, holding.quantity)
    if quantity <= 0:
        return trade
    trade.side, trade.quantity = side, round(quantity, 6)
    trade.amount = quantity * unit
    return trade


def split_quantity(quantity: float, step: float | None, parts: int) -> list[float]:
    """Una quantita' in rate al passo, che sommano esattamente al totale.

    I lotti si dividono in parti uguali e quelli che avanzano vanno alle prime
    rate; la frazione fuori passo di un'uscita completa va all'ultima.
    """
    if step:
        lots = math.floor(quantity / step + 1e-9)
        leftover = quantity - lots * step
        base, extra = divmod(lots, parts)
        split = [(base + (1 if i < extra else 0)) * step for i in range(parts)]
        split[-1] += leftover if leftover > 1e-9 else 0.0
    else:
        each = math.floor(quantity / parts * 10_000) / 10_000
        split = [each] * (parts - 1) + [quantity - each * (parts - 1)]
    return [round(value, 6) for value in split]


def split_amount(amount: float, parts: int) -> list[float]:
    """Rate uguali al centesimo; l'ultima prende il resto, cosi' la somma torna."""
    each = round(amount / parts, 2)
    split = [each] * (parts - 1)
    return [*split, round(amount - sum(split), 2)]


def _orders(trade: Trade, dates: list[date]) -> list[tuple[date, PlanOrder]]:
    holding = trade.holding
    if trade.quantity is None:
        amounts = split_amount(trade.amount, len(dates))
        quantities: list[float | None] = [None] * len(dates)
    else:
        quantities = list(split_quantity(trade.quantity, holding.step, len(dates)))
        if trade.full_exit:
            # Le quote vendute valgono cio' che vale la posizione, al centesimo.
            amounts = [q * trade.amount / trade.quantity for q in quantities]
        else:
            amounts = [q * (holding.unit_value or 0.0) for q in quantities]
        amounts = [round(a, 2) for a in amounts]
        amounts[-1] = round(trade.amount - sum(amounts[:-1]), 2)
    return [
        (
            day,
            PlanOrder(
                card_id=holding.key,
                label=holding.label,
                side=trade.side,
                quantity=quantity,
                amount=amount,
            ),
        )
        for day, quantity, amount in zip(dates, quantities, amounts)
        if (quantity if quantity is not None else amount) > 1e-9 and amount > _CENT
    ]


def plan_transition(
    holdings: list[Holding],
    cash: float,
    contribution: float,
    weights: dict[str, float],
    start: date,
    buys: Schedule,
    sells: Schedule,
) -> Transition:
    """Il piano dallo stato al target. I pesi sono percentuali che sommano a 100.

    Ogni voce dei pesi deve avere la sua Holding, anche con valore zero: e' li' che
    sta il prezzo con cui tradurre gli euro in quote.
    """
    keys = {holding.key for holding in holdings}
    missing = set(weights) - keys
    if missing:
        raise ValueError(f"Voci del target senza valorizzazione: {sorted(missing)}")
    total = sum(holding.value for holding in holdings) + cash + contribution
    trades = [
        size_trade(
            holding,
            weights.get(holding.key, 0.0) / 100 * total,
            weights.get(holding.key, 0.0) > 0,
        )
        for holding in holdings
    ]
    sell_dates = schedule_dates(start, sells)
    buy_dates = schedule_dates(start, buys)
    by_date: dict[date, list[PlanOrder]] = {}
    for trade in trades:
        if trade.side == "hold":
            continue
        dates = sell_dates if trade.side == "sell" else buy_dates
        for day, order in _orders(trade, dates):
            by_date.setdefault(day, []).append(order)

    steps = []
    balance = cash + contribution
    min_cash, min_date = balance, None
    for index, day in enumerate(sorted(by_date)):
        orders = sorted(by_date[day], key=lambda o: (o.side != "sell", o.label))
        sold = sum(o.amount for o in orders if o.side == "sell")
        bought = sum(o.amount for o in orders if o.side == "buy")
        balance += sold - bought
        if balance < min_cash - 1e-9:
            min_cash, min_date = balance, day
        steps.append(
            PlanStep(
                index=index + 1,
                date=day.isoformat(),
                orders=orders,
                sells=round(sold, 2),
                buys=round(bought, 2),
                cash_after=round(balance, 2),
            )
        )
    return Transition(
        total=total,
        trades=trades,
        steps=steps,
        cash_after=balance,
        min_cash=min_cash,
        min_cash_date=min_date,
        sell_dates=sell_dates,
        buy_dates=buy_dates,
    )
