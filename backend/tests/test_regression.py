"""Independent numerical checks and calendar traps for return regressions."""

import unittest
from datetime import date

import numpy as np
import pandas as pd

from app.schemas.regression import RegressionObservation
from app.services.factors.regression import (
    RegressionError,
    fit_regression,
    rolling_regression,
    sample_returns,
)


class RegressionMathTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(91)
        self.x = self.rng.normal(0.004, 0.035, (120, 2))
        innovations = self.rng.normal(0, 0.005, 120)
        noise = np.zeros(120)
        for i in range(1, 120):
            noise[i] = 0.6 * noise[i - 1] + innovations[i]
        self.y = 0.002 + self.x @ np.array([0.7, -0.3]) + noise

    def fit(self, y=None, x=None):
        matrix = self.x if x is None else x
        return fit_regression(
            self.y if y is None else y,
            matrix,
            [f"factor{i}" for i in range(matrix.shape[1])],
            "monthly",
            "2010-01-01",
            "2020-01-01",
        )

    def test_coefficients_and_hac_match_independent_matrix_calculation(self):
        result, predicted, residuals = self.fit()
        design = np.column_stack([np.ones(len(self.y)), self.x])
        inverse = np.linalg.inv(design.T @ design)
        coefficients = inverse @ design.T @ self.y
        np.testing.assert_allclose(
            [c.estimate for c in result.coefficients], coefficients, atol=1e-12
        )
        np.testing.assert_allclose(predicted + residuals, self.y, atol=1e-12)
        scores = design * (self.y - design @ coefficients)[:, None]
        meat = scores.T @ scores
        for lag in range(1, result.hac_lags + 1):
            gamma = scores[lag:].T @ scores[:-lag]
            meat += (1 - lag / (result.hac_lags + 1)) * (gamma + gamma.T)
        covariance = inverse @ meat @ inverse * len(self.y) / (len(self.y) - 3)
        np.testing.assert_allclose(
            [c.standard_error for c in result.coefficients],
            np.sqrt(np.diag(covariance)),
            rtol=1e-10,
        )
        for estimated, actual in zip(
            result.coefficients, [0.002, 0.7, -0.3], strict=True
        ):
            self.assertLess(abs(estimated.estimate - actual), 0.06)
            self.assertLess(estimated.ci_low, estimated.estimate)
            self.assertGreater(estimated.ci_high, estimated.estimate)
            self.assertGreaterEqual(estimated.p_value, 0)
            self.assertLessEqual(estimated.p_value, 1)

    def test_exact_replication_has_no_misleading_inference(self):
        result, _, _ = self.fit(y=0.002 + self.x @ np.array([0.7, -0.3]))
        self.assertAlmostEqual(result.r_squared, 1)
        self.assertAlmostEqual(result.intercept_annualized_pct, 2.4)
        self.assertTrue(result.warnings)
        self.assertTrue(
            all(c.p_value is None and c.ci_low is None for c in result.coefficients)
        )
        result.model_dump_json()  # JSON cannot contain NaN/Infinity.

    def test_constant_duplicate_nonfinite_and_small_samples_are_rejected(self):
        for y, x in [
            (self.y, np.ones((120, 2))),
            (np.ones(120), self.x),
            (self.y, np.column_stack([self.x[:, 0], self.x[:, 0]])),
            (np.full(120, np.nan), self.x),
            (self.y[:20], self.x[:20]),
        ]:
            with self.subTest(shape=x.shape), self.assertRaises(RegressionError):
                self.fit(y=y, x=x)


class RegressionCalendarTests(unittest.TestCase):
    def monthly(self):
        return {
            stamp.date(): 100 + i
            for i, stamp in enumerate(
                pd.date_range("2018-01-31", "2023-12-31", freq="ME")
            )
        }

    def test_missing_month_does_not_become_a_two_month_return(self):
        prices = self.monthly()
        benchmark = dict(prices)
        del benchmark[date(2020, 5, 31)]
        sample, excluded = sample_returns(
            prices, benchmark, "monthly", min(prices), max(prices)
        )
        self.assertEqual(len(sample), len(prices) - 3)
        self.assertEqual(excluded, 2)
        self.assertNotIn("2020-05-31", [r.end_date for r in sample])
        self.assertNotIn("2020-06-30", [r.end_date for r in sample])

    def test_partial_last_period_and_stale_endpoints_are_excluded(self):
        prices = self.monthly()
        prices[date(2024, 1, 15)] = 180
        sample, excluded = sample_returns(
            prices, prices, "monthly", min(prices), date(2024, 1, 15)
        )
        self.assertEqual(sample[-1].end_date, "2023-12-31")
        self.assertEqual(excluded, 1)
        prices[date(2024, 1, 31)] = 190
        benchmark = {k: v for k, v in prices.items() if k != date(2024, 1, 31)}
        sample, _ = sample_returns(
            prices, benchmark, "monthly", min(prices), date(2024, 1, 31)
        )
        self.assertEqual(sample[-1].end_date, "2023-12-31")

    def test_invalid_day_inside_period_excludes_that_return(self):
        prices = self.monthly()
        sample, excluded = sample_returns(
            prices, prices, "monthly", min(prices), max(prices), {date(2020, 5, 12)}
        )
        self.assertEqual(excluded, 1)
        self.assertNotIn("2020-05-31", [r.end_date for r in sample])

    def test_weekend_month_end_uses_same_common_date(self):
        prices = {
            date(2024, 2, 29): 100.0,
            date(2024, 3, 28): 105.0,
            date(2024, 3, 29): 107.0,
        }
        benchmark = {date(2024, 2, 29): 200.0, date(2024, 3, 28): 204.0}
        sample, _ = sample_returns(
            prices, benchmark, "monthly", date(2024, 2, 1), date(2024, 3, 31)
        )
        self.assertEqual(len(sample), 1)
        self.assertAlmostEqual(sample[0].portfolio_return, 0.05)
        self.assertAlmostEqual(sample[0].benchmark_return, 0.02)
        self.assertEqual(sample[0].end_date, "2024-03-28")

    def test_weekly_return_uses_friday_boundaries(self):
        prices = {
            d.date(): 100 + i
            for i, d in enumerate(pd.date_range("2020-01-03", periods=60, freq="W-FRI"))
        }
        sample, excluded = sample_returns(
            prices, prices, "weekly", min(prices), max(prices)
        )
        self.assertEqual((len(sample), excluded), (59, 0))

    def test_rolling_does_not_use_future_and_preserves_global_sample(self):
        dates = pd.date_range("2018-01-31", periods=74, freq="ME")
        sample = [
            RegressionObservation(
                start_date=dates[i].date().isoformat(),
                end_date=dates[i + 1].date().isoformat(),
                benchmark_return=0.02 * np.sin(i),
                portfolio_return=0.014 * np.sin(i) + 0.003 * np.cos(i),
                fitted_return=123,
            )
            for i in range(73)
        ]
        rolling = rolling_regression(sample, "monthly", 36)
        sample[-1].portfolio_return = 0.99
        changed = rolling_regression(sample, "monthly", 36)
        self.assertEqual(rolling[0], changed[0])
        self.assertNotEqual(rolling[-1], changed[-1])
        self.assertTrue(all(row.fitted_return == 123 for row in sample))
        del sample[20]
        gaps = rolling_regression(sample, "monthly", 36)
        self.assertIsNone(gaps[0].fit)
        self.assertIsNotNone(gaps[-1].fit)
