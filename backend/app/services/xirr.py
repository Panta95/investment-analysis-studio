from __future__ import annotations

import itertools
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Literal

_DAYS_PER_YEAR = 365.25
XirrStatus = Literal[
    "ok",
    "invalid_flows",
    "no_duration",
    "no_sign_change",
    "non_conventional",
    "out_of_range",
]


@dataclass(frozen=True)
class XirrResult:
    rate: float | None
    status: XirrStatus


def calculate_xirr(flows: list[tuple[date, float]]) -> XirrResult:
    """TIR ACT/365.25, con una politica prudente sui flussi non convenzionali.

    Si aggrega per data prima di cercare una radice. Con più cambi di segno
    si accetta il tasso solo se i saldi attualizzati intermedi conservano il
    segno iniziale: è una condizione sufficiente di unicità (non necessaria).
    La bisezione avviene su log(1+r), da -36 a log(1+1e6): copre perdite
    prossime al 100% e annualizzazioni elevate senza overflow nella NPV.
    """
    by_day: dict[date, list[float]] = defaultdict(list)
    for day, amount in flows:
        value = float(amount)
        if not math.isfinite(value):
            return XirrResult(None, "invalid_flows")
        by_day[day].append(value)
    try:
        cleaned = [(day, math.fsum(values)) for day, values in sorted(by_day.items())]
    except OverflowError:
        return XirrResult(None, "invalid_flows")
    cleaned = [(day, value) for day, value in cleaned if value]
    if len(cleaned) < 2:
        return XirrResult(None, "no_duration")
    changes = sum(
        (left[1] > 0) != (right[1] > 0) for left, right in itertools.pairwise(cleaned)
    )
    if changes == 0:
        return XirrResult(None, "no_sign_change")

    base_date = cleaned[0][0]
    terms = [
        (
            (day - base_date).days / _DAYS_PER_YEAR,
            math.log(abs(amount)),
            1 if amount > 0 else -1,
        )
        for day, amount in cleaned
    ]

    def discounted_terms(log_rate: float) -> list[float]:
        exponents = [
            (log_amount - time * log_rate, sign) for time, log_amount, sign in terms
        ]
        largest = max(exponent for exponent, _ in exponents)
        return [sign * math.exp(exponent - largest) for exponent, sign in exponents]

    def scaled_npv(log_rate: float) -> float:
        return math.fsum(discounted_terms(log_rate))

    def result_at(log_rate: float) -> XirrResult:
        if changes > 1:
            discounted = discounted_terms(log_rate)
            tolerance = 1e-10 * math.fsum(abs(value) for value in discounted)
            if abs(math.fsum(discounted)) > tolerance:
                return XirrResult(None, "non_conventional")
            # At a root, summation by parts expresses NPV at any other rate
            # as a sum of intermediate balances times discount differences.
            # If all balances have one sign, this sum cannot vanish again.
            # Reject near-zero balances too: cancellation is not a certificate.
            balance = 0.0
            initial_sign = terms[0][2]
            for value in discounted[:-1]:
                balance += value
                if initial_sign * balance <= tolerance:
                    return XirrResult(None, "non_conventional")
        return XirrResult(math.expm1(log_rate), "ok")

    low, high = -36.0, math.log1p(1e6)
    npv_low, npv_high = scaled_npv(low), scaled_npv(high)
    if npv_low == 0:
        return result_at(low)
    if npv_high == 0:
        return result_at(high)
    if (npv_low > 0) == (npv_high > 0):
        return XirrResult(None, "non_conventional" if changes > 1 else "out_of_range")
    for _ in range(200):
        mid = (low + high) / 2
        value = scaled_npv(mid)
        if value == 0 or high - low < 1e-13:
            return result_at(mid)
        if (npv_low > 0) != (value > 0):
            high = mid
        else:
            low, npv_low = mid, value
    return result_at((low + high) / 2)


def xirr(flows: list[tuple[date, float]]) -> float | None:
    """Interfaccia compatibile: tasso annuo oppure None; dettagli in calculate_xirr."""
    return calculate_xirr(flows).rate
