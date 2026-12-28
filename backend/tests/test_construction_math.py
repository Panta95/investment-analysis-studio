import copy
import unittest

import numpy as np

from app.services.construction_math import (
    SimulationCancelled,
    lognormal_parameters,
    repair_correlation,
    simulate,
)
from app.services.errors import ServiceError


def snapshot(mu=0.05, sigma=0.1, costs=0, inflation=2, rebalancing="yearly"):
    params = lognormal_parameters(np.array([mu]), np.array([sigma]), np.eye(1))
    return {
        "configuration": {
            "capital": 10000,
            "years": 10,
            "seed": 42,
            "rebalancing": rebalancing,
        },
        "assets": [{"id": "a", "name": "Asset"}],
        "allocations": [
            {
                "id": "a",
                "name": "A",
                "weights": [1],
                "costs": [costs],
                "exposure_matrix": [[1]],
            }
        ],
        "scenarios": [
            {
                "id": "base",
                "name": "Base",
                "original": True,
                "inflation_pct": inflation,
                **params,
            }
        ],
    }


class ConstructionMathTests(unittest.TestCase):
    def test_exact_annual_moments_and_monthly_conversion(self):
        mu = np.array([0.07, 0.03])
        sigma = np.array([0.16, 0.05])
        corr = np.array([[1, 0.2], [0.2, 1]])
        p = lognormal_parameters(mu, sigma, corr)
        m, v = np.array(p["log_mu"]), np.array(p["log_covariance"])
        np.testing.assert_allclose(np.expm1(m + np.diag(v) / 2), mu, atol=1e-14)
        np.testing.assert_allclose(
            np.outer(1 + mu, 1 + mu) * np.expm1(v),
            np.outer(sigma, sigma) * corr,
            atol=1e-14,
        )
        np.testing.assert_allclose(
            np.array(p["factor"]) @ np.array(p["factor"]).T, v, atol=1e-14
        )

    def test_deterministic_wealth_cost_inflation_and_drawdown(self):
        s = snapshot(mu=0.05, sigma=0, costs=0.01)
        r = simulate(s, paths=500)["results"][0]
        expected = 10000 * (1.05 * 0.99) ** 10
        self.assertAlmostEqual(r["terminal_median"], expected, places=6)
        self.assertAlmostEqual(r["terminal_real_median"], expected / 1.02**10, places=6)
        self.assertAlmostEqual(r["arithmetic_pct"], 3.95)
        self.assertEqual(r["drawdown_p95_pct"], 0)
        self.assertIsNone(r["risk_contributions"][0]["risk_pct"])
        loss = simulate(snapshot(mu=-0.02, sigma=0), paths=500)["results"][0]
        self.assertAlmostEqual(loss["drawdown_median_pct"], 100 * (1 - 0.98**10))
        self.assertEqual(loss["probability_loss_pct"], 100)

    def test_identical_allocations_common_shocks_repeatable_and_bands(self):
        s = snapshot()
        twin = copy.deepcopy(s["allocations"][0])
        twin.update(id="b", name="B")
        s["allocations"].append(twin)
        result = simulate(s, paths=1500)
        self.assertEqual(result, simulate(s, paths=1500))
        a, b = result["results"]
        self.assertEqual(a["bands"], b["bands"])
        for p in a["bands"]:
            self.assertTrue(
                0 < p["p05"] <= p["p25"] <= p["p50"] <= p["p75"] <= p["p95"]
            )
        self.assertAlmostEqual(sum(c["risk_pct"] for c in a["risk_contributions"]), 100)

    def test_repair_small_rounding_but_reject_incompatible(self):
        matrix = np.full((3, 3), -0.501)
        np.fill_diagonal(matrix, 1)
        fixed, change = repair_correlation(matrix)
        self.assertGreater(change, 0)
        self.assertLessEqual(change, 0.005)
        self.assertGreater(np.linalg.eigvalsh(fixed).min(), -1e-10)
        with self.assertRaises(ServiceError):
            repair_correlation(
                np.array([[1, 0.9, 0.9], [0.9, 1, -0.9], [0.9, -0.9, 1]])
            )

    def test_perfect_correlation_and_cancellation(self):
        p = lognormal_parameters(
            np.array([0.05, 0.05]), np.array([0.1, 0.1]), np.ones((2, 2))
        )
        self.assertAlmostEqual(p["log_covariance"][0][0], p["log_covariance"][0][1])
        with self.assertRaises(SimulationCancelled):
            simulate(snapshot(), cancelled=lambda: True, paths=500)

    def test_sample_moments_match_theory(self):
        mu = np.array([0.06, 0.03])
        sigma = np.array([0.16, 0.05])
        p = lognormal_parameters(mu, sigma, np.array([[1, 0.3], [0.3, 1]]))
        draws = np.random.default_rng(17).standard_normal((150000, 2))
        returns = np.expm1(draws @ np.array(p["factor"]).T + p["log_mu"])
        np.testing.assert_allclose(returns.mean(0), mu, atol=0.0015)
        np.testing.assert_allclose(returns.std(0), sigma, atol=0.0015)
        np.testing.assert_allclose(np.corrcoef(returns.T)[0, 1], 0.3, atol=0.01)

    def test_rebalancing_changes_two_asset_path(self):
        s = snapshot()
        s["assets"].append({"id": "b", "name": "B"})
        s["allocations"][0].update(
            weights=[0.5, 0.5], costs=[0, 0], exposure_matrix=[[1, 0], [0, 1]]
        )
        s["scenarios"][0].update(
            lognormal_parameters(
                np.array([0.04, 0.08]), np.array([0.05, 0.2]), np.eye(2)
            )
        )
        annual = simulate(s, paths=500)["results"][0]
        s["configuration"]["rebalancing"] = "none"
        none = simulate(s, paths=500)["results"][0]
        self.assertNotEqual(annual["terminal_median"], none["terminal_median"])
