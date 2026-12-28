import json
import math
import unittest

import numpy as np
import pandas as pd

from app.schemas.factor_analysis import FactorSample
from app.schemas.regression import RegressionCoefficient, RegressionFit
from app.services.factors.attribution import attribute_sample
from app.services.factors.regression import RegressionError, fit_regression


class FactorAttributionTests(unittest.TestCase):
    def sample(self, x, beta, intercept=0.0, residual=None, rf=None):
        x = np.asarray(x, dtype=float).reshape(-1, len(beta))
        n = len(x)
        dates = pd.date_range("2000-01-31", periods=n + 1, freq="ME")
        residual = np.zeros(n) if residual is None else np.asarray(residual)
        y = intercept + x @ beta + residual
        keys = [f"factor:{i}" for i in range(len(beta))]
        rows = [
            FactorSample(
                start_date=dates[i].date().isoformat(),
                end_date=dates[i + 1].date().isoformat(),
                portfolio_return=y[i] + (rf[i] if rf is not None else 0),
                risk_free_return=rf[i] if rf is not None else None,
                target_return=y[i],
                factors=dict(zip(keys, x[i], strict=True)),
                fitted_return=y[i] - residual[i],
                residual=residual[i],
            )
            for i in range(n)
        ]
        fit = RegressionFit(
            observations=n,
            start_date=rows[0].start_date,
            end_date=rows[-1].end_date,
            coefficients=[
                RegressionCoefficient(name=key, estimate=value)
                for key, value in zip(
                    ["intercept", *keys], [intercept, *beta], strict=True
                )
            ],
            r_squared=0,
            adjusted_r_squared=0,
            residual_volatility_pct=0,
            intercept_annualized_pct=intercept * 1200,
            hac_lags=0,
        )
        return rows, fit

    def test_hand_calculated_linking_reconciles_loss_and_zero_cumulative_return(self):
        # +25%, -20% compound to zero, not the arithmetic +5%.
        rows, fit = self.sample(
            [[0.20], [-0.25]], [1], 0.02, [0.02, 0.02], [0.01, 0.01]
        )
        result = attribute_sample(rows, fit, "monthly")
        expected = {
            "intercept": 0.045,
            "risk_free": 0.0225,
            "factor:0": -0.1125,
            "residual": 0.045,
        }
        for key, value in expected.items():
            self.assertAlmostEqual(result.returns.linked_contributions[key], value)
        self.assertAlmostEqual(result.returns.compounded_return, 0)
        self.assertAlmostEqual(result.returns.reconciliation_error, 0)
        self.assertEqual(result.returns.periods[1].wealth_before, 1.25)
        self.assertAlmostEqual(sum(p.portfolio_return for p in rows), 0.05)
        self.assertNotIn(
            "risk_free",
            attribute_sample(
                *self.sample([[0.2], [-0.1]], [1]), "monthly"
            ).returns.linked_contributions,
        )

    def test_ols_attribution_matches_independent_matrix_calculation_and_every_prefix(
        self,
    ):
        rng = np.random.default_rng(221)
        a = rng.normal(0.01, 0.035, 180)
        # Correlated hedge + a factor expressed in basis points.
        x = np.column_stack([a, a + rng.normal(0, 0.007, 180), rng.normal(0, 25, 180)])
        rf = 0.001 + 0.015 * a
        rows, _ = self.sample(
            x, [0.9, -0.35, 0.0002], 0.002, rng.normal(0, 0.004, 180), rf
        )
        y = np.array([r.target_return for r in rows])
        keys = list(rows[0].factors)
        fit, predictions, residuals = fit_regression(
            y, x, keys, "monthly", rows[0].start_date, rows[-1].end_date
        )
        for row, prediction, residual in zip(rows, predictions, residuals, strict=True):
            row.fitted_return, row.residual = float(prediction), float(residual)
        result = attribute_sample(rows, fit, "monthly")
        beta = np.array([c.estimate for c in fit.coefficients[1:]])
        covariance = np.cov(x, rowvar=False, ddof=1)
        np.testing.assert_allclose(
            result.risk.factor_covariance, covariance, atol=1e-15
        )
        self.assertAlmostEqual(
            result.risk.systematic_variance, beta @ covariance @ beta
        )
        self.assertAlmostEqual(result.risk.variance, np.var(y, ddof=1))
        self.assertAlmostEqual(
            result.risk.systematic_variance / result.risk.variance, fit.r_squared
        )
        self.assertLess(result.risk.contributions[1].share_pct, 0)
        self.assertGreater(result.risk.contributions[0].share_pct, 100)
        self.assertAlmostEqual(sum(c.share_pct for c in result.risk.contributions), 100)
        self.assertAlmostEqual(
            sum(
                c.volatility_contribution_annualized_pct
                for c in result.risk.contributions
            ),
            np.std(y, ddof=1) * math.sqrt(12) * 100,
        )
        for index, period in enumerate(result.returns.periods):
            compound = math.prod(1 + r.portfolio_return for r in rows[: index + 1]) - 1
            self.assertAlmostEqual(
                sum(period.contributions.values()), rows[index].portfolio_return
            )
            self.assertAlmostEqual(
                sum(period.cumulative_contributions.values()), compound
            )
            self.assertAlmostEqual(period.cumulative_return, compound)
        self.assertGreater(result.risk.risk_free_target_covariance, 0)
        self.assertAlmostEqual(
            result.risk.total_return_variance, np.var(y + rf, ddof=1)
        )
        self.assertAlmostEqual(result.risk.total_reconciliation_error, 0)
        self.assertAlmostEqual(result.risk.reconciliation_error, 0)
        self.assertAlmostEqual(result.risk.contribution_reconciliation_error, 0)
        json.dumps(result.model_dump(), allow_nan=False)

    def test_cross_covariance_is_not_discarded_and_weekly_scaling_is_explicit(self):
        rows, fit = self.sample(
            [[0.01], [0.03], [-0.02], [0.04]],
            [0.8],
            residual=[0.003, 0.005, -0.002, 0.004],
            rf=[0.01, 0.005, 0.001, 0.015],
        )
        monthly = attribute_sample(rows, fit, "monthly")
        weekly = attribute_sample(rows, fit, "weekly")
        risk = weekly.risk
        self.assertGreater(abs(risk.systematic_residual_covariance), 1e-8)
        self.assertAlmostEqual(risk.reconciliation_error, 0)
        self.assertAlmostEqual(risk.contribution_reconciliation_error, 0)
        self.assertAlmostEqual(risk.total_reconciliation_error, 0)
        self.assertEqual(risk.periods_per_year, 52)
        self.assertEqual(weekly.returns, monthly.returns)
        self.assertAlmostEqual(
            risk.volatility_annualized_pct / monthly.risk.volatility_annualized_pct,
            math.sqrt(52 / 12),
        )

    def test_perfect_replica_and_near_zero_variance_are_finite(self):
        rows, fit = self.sample([[0.02], [-0.01], [0.03]], [0.7])
        perfect = attribute_sample(rows, fit, "monthly")
        self.assertEqual(perfect.risk.residual_variance, 0)
        self.assertAlmostEqual(perfect.risk.contributions[0].share_pct, 100)
        for scale in [0.0, 1e-8]:
            rows, fit = self.sample([[0.02], [-0.01], [0.03]], [scale], intercept=0.001)
            result = attribute_sample(rows, fit, "monthly")
            self.assertEqual(result.risk.status, "near_zero_variance")
            self.assertTrue(
                all(
                    c.share_pct is None
                    and c.volatility_contribution_annualized_pct is None
                    for c in result.risk.contributions
                )
            )
            json.dumps(result.model_dump(), allow_nan=False)

    def test_linked_residual_is_not_forced_to_zero(self):
        rows, fit = self.sample([[0.1], [0.1]], [1], residual=[0.02, -0.02])
        result = attribute_sample(rows, fit, "monthly")
        self.assertAlmostEqual(result.returns.linked_contributions["residual"], -0.0024)
        self.assertAlmostEqual(result.returns.reconciliation_error, 0)

    def test_reconciliation_errors_are_reported_instead_of_hidden(self):
        rows, fit = self.sample([[0.02], [-0.01], [0.03]], [0.7])
        rows[1].portfolio_return += 0.05
        result = attribute_sample(rows, fit, "monthly")
        self.assertAlmostEqual(result.returns.max_period_reconciliation_error, 0.05)
        self.assertGreater(abs(result.returns.reconciliation_error), 0.05)

    def test_discontinuous_sample_and_incomplete_monetary_series_are_rejected(self):
        rows, fit = self.sample([[0.02], [-0.01], [0.03]], [0.7])
        rows[1].start_date = "1999-01-31"
        with self.assertRaisesRegex(RegressionError, "continuo"):
            attribute_sample(rows, fit, "monthly")
        rows[1].start_date = rows[0].end_date
        rows[1].risk_free_return = 0.001
        with self.assertRaisesRegex(RegressionError, "incompleto"):
            attribute_sample(rows, fit, "monthly")
