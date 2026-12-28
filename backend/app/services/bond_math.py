"""Rendimento a scadenza di un'obbligazione, lordo e netto, a un prezzo e a una data.

Le convenzioni sono quelle di simpletoolsforinvestors, che pubblica i suoi
risultati ogni giorno e fa da oracolo: capitalizzazione annua su anni di 365
giorni dalla data di regolamento, scarto di emissione lineare ACT/ACT fra
emissione e scadenza. Sul BTP 4,65% 2055 a 94,84 (regolamento 29/10/2026)
danno 5,05% lordo, 4,42% netto e 4,43% netto senza imposta sulla plusvalenza,
duration modificata 15,02, come il sito; così su altri quattro titoli con
cedole annuali, semestrali e zero coupon.

Il netto è quello di chi tiene fino a scadenza: cedole al netto della ritenuta,
rateo pagato all'acquisto con la sua ritenuta restituita, scarto di emissione
tassato a scadenza per la parte maturata nel possesso, imposta sulla
plusvalenza di prezzo. Tutti gli importi sono per 100 di nominale.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.services.accrued import (
    COUPON_STEP_MONTHS,
    coupon_period,
    normalize_convention,
    settlement_date,
    year_fraction,
)
from app.services.dates import shift_months

#: I giorni dell'anno nell'esponente dello sconto.
_YEAR_DAYS = 365


@dataclass(frozen=True)
class Yields:
    settlement_date: str
    #: Rateo lordo pagato al regolamento, per 100 di nominale.
    accrued: float
    #: Rendimenti annui composti, in frazione (0.0505 = 5,05%).
    gross: float
    net: float | None
    #: Netto, ma senza imposta sulla plusvalenza: è il rendimento di chi ha
    #: minusvalenze nello zainetto da compensare.
    net_without_gain_tax: float | None
    modified_duration: float
    #: L'aliquota usata per il netto, in percento.
    tax_rate: float | None


def as_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _coupon(card: dict[str, Any]) -> tuple[float, int] | None:
    """Cedola annua in percento e mesi fra due stacchi; zero coupon compreso."""
    try:
        rate = float(card.get("coupon_rate") or 0)
    except (TypeError, ValueError):
        return None
    step = COUPON_STEP_MONTHS.get(str(card.get("coupon_frequency") or ""))
    if rate > 0 and step is None:
        return None
    return rate, step or 12


def redemption(card: dict[str, Any]) -> float:
    return float(card.get("redemption_price") or 100)


def issue_discount(card: dict[str, Any], day: date) -> float | None:
    """Lo scarto di emissione maturato a 'day', per 100 di nominale.

    Lineare fra emissione e scadenza, come lo calcolano il sito e le contabili
    Fineco. Zero per un titolo emesso alla pari o sopra; None se mancano data
    o prezzo di emissione, che allora non si sa.
    """
    issued = as_date(card.get("issue_date"))
    maturity = as_date(card.get("maturity_date"))
    try:
        price = float(card["issue_price"])
    except (KeyError, TypeError, ValueError):
        return None
    if issued is None or maturity is None or maturity <= issued:
        return None
    total = max(0.0, redemption(card) - price)
    elapsed = min(max((day - issued).days, 0), (maturity - issued).days)
    return total * elapsed / (maturity - issued).days


def accrued_at(card: dict[str, Any], settlement: date) -> float:
    """Il rateo lordo per 100 di nominale alla data di regolamento."""
    coupon = _coupon(card)
    maturity = as_date(card.get("maturity_date"))
    if coupon is None or maturity is None or coupon[0] == 0:
        return 0.0
    rate, step = coupon
    period = coupon_period(maturity, step, settlement)
    if period is None:
        return 0.0
    start, end = period
    return rate * year_fraction(
        normalize_convention(card.get("day_count_convention")),
        days=(settlement - start).days,
        period_days=(end - start).days,
        payments_per_year=12 // step,
    )


def coupon_dates(card: dict[str, Any], after: date) -> list[date]:
    """Gli stacchi dopo 'after', fino alla scadenza compresa."""
    coupon = _coupon(card)
    maturity = as_date(card.get("maturity_date"))
    if coupon is None or maturity is None or coupon[0] == 0:
        return []
    step = coupon[1]
    dates = []
    current = maturity
    while current > after:
        dates.append(current)
        current = shift_months(current, -step)
    return dates[::-1]


def cash_flows(
    card: dict[str, Any],
    clean_price: float,
    settlement: date,
    *,
    tax_rate: float | None = None,
    gain_tax: bool = True,
) -> list[tuple[date, float]]:
    """I flussi di chi compra a 'clean_price' e tiene fino a scadenza.

    Lordi senza tax_rate; altrimenti al netto delle imposte, aliquota in
    percento. Il primo flusso, negativo, è il regolamento.
    """
    coupon = _coupon(card)
    maturity = as_date(card.get("maturity_date"))
    if coupon is None or maturity is None or maturity <= settlement:
        return []
    rate, step = coupon
    tax = (tax_rate or 0) / 100
    accrued = accrued_at(card, settlement)
    paid = clean_price + accrued
    final = redemption(card)
    if tax_rate is not None:
        # Chi compra paga il rateo lordo ma incassa la cedola intera già
        # tassata: la ritenuta sul rateo gli torna. Lo scarto maturato prima
        # dell'acquisto è tassato a scadenza, e gli viene accreditato ora.
        discount_now = issue_discount(card, settlement) or 0.0
        discount_total = issue_discount(card, maturity) or 0.0
        paid -= tax * (accrued + discount_now)
        final -= tax * discount_total
        if gain_tax:
            gain = redemption(card) - clean_price - (discount_total - discount_now)
            final -= tax * max(0.0, gain)
    flows = [(settlement, -paid)]
    periodic = rate / (12 // step) * (1 - tax)
    flows += [(day, periodic) for day in coupon_dates(card, settlement)]
    flows.append((maturity, final))
    return flows


def _years(day: date, origin: date) -> float:
    return (day - origin).days / _YEAR_DAYS


def internal_rate(flows: list[tuple[date, float]]) -> float | None:
    """Il tasso annuo composto che azzera il valore attuale dei flussi."""
    if len(flows) < 2:
        return None
    origin = flows[0][0]

    def value(rate: float) -> float:
        return sum(amount / (1 + rate) ** _years(day, origin) for day, amount in flows)

    low, high = -0.9, 1.0
    if value(low) * value(high) > 0:
        return None
    for _ in range(100):
        middle = (low + high) / 2
        if value(middle) > 0:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def modified_duration(flows: list[tuple[date, float]], rate: float) -> float:
    origin = flows[0][0]
    discounted = [
        (_years(day, origin), amount / (1 + rate) ** _years(day, origin))
        for day, amount in flows[1:]
    ]
    value = sum(amount for _, amount in discounted)
    if not value:
        return 0.0
    return sum(years * amount for years, amount in discounted) / value / (1 + rate)


def yields(
    card: dict[str, Any],
    clean_price: float,
    trade_date: date,
    tax_rate: float | None,
) -> Yields | None:
    """Lordo, netto e duration di un acquisto a 'clean_price' il 'trade_date'.

    None quando la scheda non dice abbastanza: cedola, frequenza e scadenza
    servono tutte, e la scadenza dev'essere dopo il regolamento.
    """
    settlement = settlement_date(trade_date)
    gross_flows = cash_flows(card, clean_price, settlement)
    gross = internal_rate(gross_flows)
    if gross is None:
        return None
    net = net_without_gain = None
    if tax_rate is not None:
        net = internal_rate(
            cash_flows(card, clean_price, settlement, tax_rate=tax_rate)
        )
        net_without_gain = internal_rate(
            cash_flows(card, clean_price, settlement, tax_rate=tax_rate, gain_tax=False)
        )
    return Yields(
        settlement_date=settlement.isoformat(),
        accrued=accrued_at(card, settlement),
        gross=gross,
        net=net,
        net_without_gain_tax=net_without_gain,
        modified_duration=modified_duration(gross_flows, gross),
        tax_rate=tax_rate,
    )
