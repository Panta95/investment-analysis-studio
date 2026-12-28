import math
import unittest
from datetime import date, timedelta

from app.services.xirr import calculate_xirr, xirr


class XirrEdgeTests(unittest.TestCase):
    def test_same_day_and_cancelled_flows_have_no_rate(self):
        first = date(2026, 1, 1)
        for flows in (
            [(first, -100), (first, 100)],
            [(first, -100), (first, 105)],
            [(first, -100), (first, 100), (first + timedelta(days=2), 10)],
            [],
        ):
            with self.subTest(flows=flows):
                self.assertEqual(calculate_xirr(flows).status, "no_duration")
                self.assertIsNone(xirr(flows))

    def test_aggregation_is_independent_of_order_and_splitting(self):
        start, end = date(2025, 1, 1), date(2026, 1, 1)
        self.assertAlmostEqual(
            xirr([(start, -100), (end, 110)]),
            xirr([(end, 200), (start, -150), (end, -90), (start, 50)]),
            places=12,
        )

    def test_alternating_signs_are_not_assigned_an_arbitrary_root(self):
        result = calculate_xirr(
            [
                (date(2024, 1, 1), -100),
                (date(2025, 1, 1), 230),
                (date(2026, 1, 1), -132),
            ]
        )
        self.assertIsNone(result.rate)
        self.assertEqual(result.status, "non_conventional")

    def test_two_flow_reference_uses_independent_closed_form(self):
        start = date(2025, 1, 1)
        for days, repayment in [(365, 0.0001), (1, 100.01), (730, 121), (3650, 100)]:
            expected = (repayment / 100) ** (365.25 / days) - 1
            with self.subTest(days=days, repayment=repayment):
                self.assertAlmostEqual(
                    xirr([(start, -100), (start + timedelta(days=days), repayment)]),
                    expected,
                    places=10,
                )

    def test_reinvestments_and_distributions_with_a_unique_rate(self):
        start = date(2021, 1, 1)
        for rate in (-0.35, 0.0, 0.08, 1.5):
            flows = [
                (start, -1000),
                (start + timedelta(days=93), 20),
                (start + timedelta(days=407), -500),
                (start + timedelta(days=650), 30),
            ]
            end = start + timedelta(days=1100)
            terminal = -math.fsum(
                amount * (1 + rate) ** ((end - day).days / 365.25)
                for day, amount in flows
            )
            # Includes a loss, zero return, irregular dates, and scale/sign
            # invariance. The terminal amount is derived from the known rate.
            for factor in (1e-9, 1, 1e12, -1):
                with self.subTest(rate=rate, factor=factor):
                    result = calculate_xirr(
                        [(day, amount * factor) for day, amount in flows]
                        + [(end, terminal * factor)]
                    )
                    self.assertEqual(result.status, "ok")
                    self.assertAlmostEqual(result.rate, rate, places=10)

    def test_non_conventional_without_uniqueness_certificate_stays_unavailable(self):
        start = date(2020, 1, 1)
        for amounts in (
            [-100, 600, -1100, 600],  # Three roots despite opposite endpoint signs.
            [-100, 220, -121],  # Double root; no crossing.
            [-100, 100, -100],  # No root.
            [-100, 200, -200, 200],  # Unique, but not certified by this criterion.
            [-100, 100, -100, 100],  # Zero intermediate balance: be conservative.
        ):
            with self.subTest(amounts=amounts):
                result = calculate_xirr(
                    [
                        (start + timedelta(days=365 * i), v)
                        for i, v in enumerate(amounts)
                    ]
                )
                self.assertIsNone(result.rate)
                self.assertEqual(result.status, "non_conventional")

    def test_unrepresentable_and_non_finite_results_are_explicit(self):
        start, end = date(2026, 1, 1), date(2026, 1, 2)
        self.assertEqual(
            calculate_xirr([(start, -100), (end, 200)]).status, "out_of_range"
        )
        for value in [math.inf, -math.inf, math.nan]:
            self.assertEqual(
                calculate_xirr([(start, value), (end, 100)]).status, "invalid_flows"
            )
