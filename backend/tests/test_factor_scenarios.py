import json
import math
import unittest
from datetime import date
from types import SimpleNamespace

import numpy as np
import pandas as pd

from _regression_support import RegressionFixture
from app.db.cache import get_prices, upsert_prices
from app.db.connection import get_connection
from app.db.factors import save_revision
from app.db.instrument_cards import insert_instrument_card
from app.db.portfolios import get_portfolio, insert_portfolio
from app.db.transactions import list_transactions
from app.db.users import insert_user
from app.schemas.factor_analysis import FactorSample
from app.schemas.factor_scenarios import FactorShock, HistoricalWindow
from app.schemas.factors import FactorMetadata, FactorObservation
from app.services.factors.regression import RegressionError, fit_regression
from app.services.factors.scenarios import compare_risk, replay_history, shock_impact
from app.services.factors.sources import builtin_series


class ScenarioMathTests(unittest.TestCase):
    def analysis(self, x, y, rf=None):
        n = len(y)
        dates = pd.date_range("2018-01-31", periods=n + 1, freq="ME")
        keys = ["market", "rates"]
        fit, fitted, residuals = fit_regression(
            np.array(y),
            np.array(x),
            keys,
            "monthly",
            str(dates[0].date()),
            str(dates[-1].date()),
        )
        rows = [
            FactorSample(
                start_date=str(dates[i].date()),
                end_date=str(dates[i + 1].date()),
                portfolio_return=y[i] + (rf[i] if rf is not None else 0),
                target_return=y[i],
                risk_free_return=rf[i] if rf is not None else None,
                factors=dict(zip(keys, x[i], strict=True)),
                fitted_return=fitted[i],
                residual=residuals[i],
            )
            for i in range(n)
        ]
        return SimpleNamespace(
            sample=rows,
            fit=fit,
            factors=[
                SimpleNamespace(
                    key=k,
                    name=k,
                    unit="basis_points" if k == "rates" else "decimal_return",
                )
                for k in keys
            ],
            configuration=SimpleNamespace(
                frequency="monthly", perspective="actual_history", currency="EUR"
            ),
            return_basis="total_returns" if rf is None else "excess_returns",
            attribution=SimpleNamespace(risk=SimpleNamespace(periods_per_year=12)),
        )

    def pair(self):
        rng = np.random.default_rng(109)
        x = rng.normal(size=(120, 2)) * [0.03, 20]
        noise = rng.normal(0, 0.01, 120)
        rf = rng.normal(0.001, 0.0003, 120)
        return (
            self.analysis(x, 0.01 + x @ [0.8, -0.0002] + noise, rf),
            self.analysis(x, -0.002 + x @ [0.3, -0.0004] + 0.8 * noise, rf),
        )

    def test_tracking_error_includes_correlated_residuals_and_zero_difference(self):
        a, b = self.pair()
        risk = compare_risk(a, b)
        difference = np.array(
            [
                p.portfolio_return - q.portfolio_return
                for p, q in zip(a.sample, b.sample, strict=True)
            ]
        )
        residual_a = np.array([p.residual for p in a.sample])
        residual_b = np.array([p.residual for p in b.sample])
        self.assertAlmostEqual(risk.variance, np.var(difference, ddof=1))
        self.assertAlmostEqual(
            risk.tracking_error_annualized_pct,
            np.std(difference, ddof=1) * math.sqrt(12) * 100,
        )
        self.assertAlmostEqual(
            risk.residual_covariance, np.cov(residual_a, residual_b, ddof=1)[0, 1]
        )
        self.assertAlmostEqual(
            risk.residual_variance,
            np.var(residual_a, ddof=1)
            + np.var(residual_b, ddof=1)
            - 2 * risk.residual_covariance,
        )
        self.assertGreater(risk.residual_covariance, 0)
        self.assertAlmostEqual(risk.reconciliation_error, 0)
        self.assertEqual(compare_risk(a, a).tracking_error_annualized_pct, 0)
        b.sample[0].start_date = "1999-01-01"
        with self.assertRaisesRegex(RegressionError, "identici"):
            compare_risk(a, b)

    def test_historical_compounding_rf_and_no_partial_crisis(self):
        a, _ = self.pair()
        window = HistoricalWindow(
            name="Hand calculation", start=date(2018, 2, 1), end=date(2018, 3, 31)
        )
        # +25%, -20% observed compound to zero; reconstructed deliberately differs.
        a.sample[0].portfolio_return, a.sample[1].portfolio_return = 0.25, -0.20
        a.sample[0].fitted_return, a.sample[1].fitted_return = 0.10, -0.10
        a.sample[0].risk_free_return = a.sample[1].risk_free_return = 0.01
        history = replay_history(a, window)
        self.assertEqual(history.expected_periods, 2)
        self.assertEqual(history.actual_kind, "observed_twr")
        self.assertAlmostEqual(history.actual_compounded_return, 0)
        self.assertAlmostEqual(history.reconstructed_compounded_return, 1.11 * 0.91 - 1)
        a.configuration.perspective = "model"
        self.assertEqual(
            replay_history(a, window).actual_kind, "composition_simulation"
        )
        a.sample.pop(0)
        partial = replay_history(a, window)
        self.assertEqual(partial.status, "unavailable")
        self.assertIsNone(partial.actual_compounded_return)
        self.assertFalse(partial.points)

    def test_returns_below_minus_one_are_not_clipped_or_compounded(self):
        a, _ = self.pair()
        a.sample[0].fitted_return = -1.5
        history = replay_history(
            a,
            HistoricalWindow(
                name="Extreme", start=date(2018, 2, 1), end=date(2018, 3, 31)
            ),
        )
        self.assertEqual(history.status, "outside_linear_range")
        self.assertIsNone(history.reconstructed_compounded_return)
        self.assertTrue(
            all(p.reconstructed_cumulative_return is None for p in history.points)
        )
        self.assertIsNotNone(history.actual_compounded_return)
        self.assertLess(history.points[0].reconstructed_return, -1)

    def test_shocks_preserve_basis_points_exclude_intercept_rf_and_require_every_factor(
        self,
    ):
        a, _ = self.pair()
        shock = shock_impact(a, FactorShock(values={"market": -0.2, "rates": 100}))
        beta = {p.name: p.estimate for p in a.fit.coefficients}
        self.assertAlmostEqual(
            shock.total_impact, -0.2 * beta["market"] + 100 * beta["rates"]
        )
        self.assertAlmostEqual(
            sum(shock.factor_contributions.values()), shock.total_impact
        )
        self.assertEqual(set(shock.outside_sample_keys), {"market", "rates"})
        self.assertEqual(
            shock_impact(a, FactorShock(values={"market": 0, "rates": 0})).total_impact,
            0,
        )
        for values in [{"market": -0.2}, {"market": -0.2, "rates": 100, "unknown": 0}]:
            with self.assertRaisesRegex(RegressionError, "ciascun fattore"):
                shock_impact(a, FactorShock(values=values))
        self.assertTrue(
            shock_impact(
                a, FactorShock(values={"market": -10, "rates": 0})
            ).outside_linear_range
        )


class ScenarioApiTests(RegressionFixture):
    path = "/api/factor-analysis/scenarios"

    def setUp(self):
        super().setUp()
        self.path = "/api/factor-analysis/scenarios"
        self.factor_key = f"card:{self.cards[1]['id']}"
        self.configuration = {
            "portfolio_id": self.portfolio["id"],
            "model": "benchmark",
            "end": "2024-12-31",
            "factors": [
                {"source": "card", "id": self.cards[1]["id"], "role": "equity"}
            ],
        }
        self.model = insert_portfolio(
            self.user_id,
            {
                "name": "Objective",
                "kind": "portfolio",
                "allocation_mode": "weight",
                "positions": [
                    {"card_id": self.cards[0]["id"], "weight_pct": 40},
                    {"card_id": self.cards[1]["id"], "weight_pct": 60},
                ],
            },
        )

    def report(self, **changes):
        response = self.client.post(
            self.path,
            json={
                "configuration": self.configuration,
                "objective_portfolio_id": self.model["id"],
                "shock": {"values": {self.factor_key: -0.2}},
                **changes,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        json.dumps(data, allow_nan=False)
        return data

    def test_comparison_historical_and_shocks_are_reproducible_and_read_only(self):
        before = (
            get_portfolio(self.portfolio["id"], self.user_id),
            get_portfolio(self.model["id"], self.user_id),
            list_transactions(self.portfolio["id"]),
        )
        data = self.report(objective_rebalancing="none")
        a, b = data["primary"], data["objective"]
        self.assertEqual(a["fit"]["observations"], b["fit"]["observations"])
        self.assertEqual(data["primary_history"]["actual_kind"], "observed_twr")
        self.assertEqual(
            data["objective_history"]["actual_kind"], "composition_simulation"
        )
        self.assertEqual(data["objective"]["target"]["rebalancing"], "none")
        self.assertEqual(data["primary_history"]["expected_periods"], 2)
        self.assertEqual(data["primary_history"]["status"], "available")
        self.assertIn("nber.org", data["historical_window"]["context_source"])
        for p, q in zip(a["sample"], b["sample"], strict=True):
            self.assertEqual(
                (p["start_date"], p["end_date"], p["factors"]),
                (q["start_date"], q["end_date"], q["factors"]),
            )
        difference = [
            p["portfolio_return"] - q["portfolio_return"]
            for p, q in zip(a["sample"], b["sample"], strict=True)
        ]
        self.assertAlmostEqual(
            data["active_risk"]["variance"], np.var(difference, ddof=1)
        )
        self.assertAlmostEqual(data["active_risk"]["reconciliation_error"], 0)
        self.assertAlmostEqual(
            data["primary_shock"]["total_impact"],
            -0.2 * a["fit"]["coefficients"][1]["estimate"],
        )
        self.assertEqual(
            before,
            (
                get_portfolio(self.portfolio["id"], self.user_id),
                get_portfolio(self.model["id"], self.user_id),
                list_transactions(self.portfolio["id"]),
            ),
        )

    def test_objective_restricts_both_endpoints_and_refits_instead_of_intersecting_returns(
        self,
    ):
        card = insert_instrument_card(
            {
                "primary_identifier": "LATE",
                "primary_identifier_type": "ticker",
                "instrument_type": "stock",
                "yahoo_symbol": "LATE",
                "morningstar_item_range": 0,
                "name": "Late",
                "currency": "EUR",
                "status": "active",
            }
        )
        prices = get_prices("yahoo", "TARGET", date(2020, 1, 1), date(2024, 12, 31))
        upsert_prices(
            "yahoo",
            "LATE",
            [
                {
                    "trade_date": p["date"],
                    "close": p["price"],
                    "adj_close": p["price"],
                    "fetched_at": "2025-01-01",
                }
                for p in prices
                if p["date"] != "2020-01-31"
            ],
        )
        model = insert_portfolio(
            self.user_id,
            {
                "name": "Late objective",
                "kind": "portfolio",
                "allocation_mode": "weight",
                "positions": [{"card_id": card["id"], "weight_pct": 100}],
            },
        )
        data = self.report(objective_portfolio_id=model["id"])
        a, b = data["primary"], data["objective"]
        self.assertEqual(a["fit"]["observations"], 59)
        self.assertEqual(a["sample"][0]["start_date"], "2020-01-30")
        self.assertEqual(a["sample"][0]["start_date"], b["sample"][0]["start_date"])
        benchmark = {
            p["date"]: p["price"]
            for p in get_prices(
                "yahoo", "BENCHMARK", date(2020, 1, 1), date(2020, 3, 1)
            )
        }
        row = a["sample"][0]
        self.assertAlmostEqual(
            row["factors"][self.factor_key],
            benchmark[row["end_date"]] / benchmark["2020-01-30"] - 1,
        )

    def test_uncovered_episode_is_unavailable_but_shocks_and_comparison_remain(self):
        data = self.report(historical={"episode": "financial_crisis"})
        self.assertEqual(data["primary_history"]["status"], "unavailable")
        self.assertEqual(data["primary_history"]["expected_periods"], 7)
        self.assertIsNone(data["primary_history"]["actual_compounded_return"])
        self.assertIsNotNone(data["primary_shock"])
        self.assertIsNotNone(data["active_risk"])
        partial = self.report(
            historical={
                "episode": "custom",
                "start": "2020-02-01",
                "end": "2020-02-15",
            },
            objective_portfolio_id=None,
            shock=None,
        )
        self.assertEqual(partial["primary_history"]["expected_periods"], 0)
        self.assertEqual(partial["primary_history"]["status"], "unavailable")
        self.assertIsNone(partial["objective"])

    def test_validation_ownership_and_nonlinear_instruments(self):
        for historical in [
            {"episode": "custom", "start": "2020-01-01"},
            {"episode": "custom", "start": "2020-03-01", "end": "2020-02-01"},
            {"episode": "custom", "start": "2020-01-01", "end": "9999-01-01"},
            {"episode": "covid", "start": "2020-01-01"},
        ]:
            self.assertEqual(
                self.client.post(
                    self.path,
                    json={
                        "configuration": self.configuration,
                        "historical": historical,
                    },
                ).status_code,
                422,
            )
        self.assertEqual(
            self.client.post(
                self.path,
                json={
                    "configuration": self.configuration,
                    "shock": {"values": {"unknown": -0.2}},
                },
            ).status_code,
            400,
        )
        user = insert_user(
            username="scenario-other", password_hash="unused", role="member"
        )
        foreign = insert_portfolio(user["id"], {"name": "Private", "kind": "portfolio"})
        for payload in [
            {
                "configuration": self.configuration,
                "objective_portfolio_id": foreign["id"],
            },
            {"configuration": {**self.configuration, "portfolio_id": foreign["id"]}},
        ]:
            self.assertEqual(self.client.post(self.path, json=payload).status_code, 404)
        self.assertEqual(
            self.client.post(
                self.path,
                json={
                    "configuration": self.configuration,
                    "objective_portfolio_id": self.portfolio["id"],
                },
            ).status_code,
            400,
        )
        with get_connection() as conn:
            conn.execute(
                "UPDATE instrument_cards SET instrument_type='certificate' WHERE id=?",
                (self.cards[0]["id"],),
            )
        response = self.client.post(
            self.path, json={"configuration": self.configuration}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("non lineari", response.text)

    def test_weekly_uses_complete_weeks_and_declared_annualization(self):
        data = self.report(
            configuration={
                **self.configuration,
                "frequency": "weekly",
                "rolling_window": 52,
            }
        )
        self.assertEqual(data["primary_history"]["expected_periods"], 8)
        self.assertEqual(data["primary_history"]["status"], "available")
        self.assertEqual(data["primary"]["attribution"]["risk"]["periods_per_year"], 52)

    def test_macro_rates_credit_fx_and_rf_keep_their_units(self):
        dates = pd.date_range("2018-01-31", "2024-12-31", freq="ME")
        factors = self.configuration["factors"].copy()
        for i, (id, role, unit) in enumerate(
            [
                ("rates", "rates", "basis_points"),
                ("credit", "credit", "basis_points"),
                ("fx", "fx", "decimal"),
            ]
        ):
            metadata = FactorMetadata(
                name=id,
                kind="macro_change" if unit == "basis_points" else "long_short",
                unit=unit,
                frequency="monthly",
                currency="EUR",
                source="Synthetic test",
            )
            rng = np.random.default_rng(i + 72)
            series, _ = save_revision(
                id,
                "csv",
                metadata,
                [
                    FactorObservation(
                        date=d.date(),
                        value=float(
                            rng.normal(0, 20 if unit == "basis_points" else 0.03)
                        ),
                    )
                    for d in dates
                ],
                "fixture",
                self.user_id,
                None,
            )
            factors.append({"source": "series", "id": series.id, "role": role})
        rf, _ = self._monetary()
        values = {
            self.factor_key: -0.2,
            "series:rates": 100,
            "series:credit": 150,
            "series:fx": -0.1,
        }
        data = self.report(
            configuration={
                **self.configuration,
                "model": "multi_asset",
                "factors": factors,
                "risk_free_series_id": rf.id,
            },
            shock={"values": values},
        )
        beta = {
            c["name"]: c["estimate"] for c in data["primary"]["fit"]["coefficients"]
        }
        self.assertAlmostEqual(
            data["primary_shock"]["total_impact"],
            sum(beta[k] * v for k, v in values.items()),
        )
        self.assertEqual(data["configuration"]["shock"]["values"], values)
        self.assertEqual(data["primary"]["return_basis"], "excess_returns")
        self.assertEqual(
            data["primary"]["monetary"]["revision"]["id"],
            data["objective"]["monetary"]["revision"]["id"],
        )

    def test_french_scenario_retains_usd_rf_once_and_pinned_revisions(self):
        dates = pd.date_range("2018-01-31", "2024-12-31", freq="ME")
        rng = np.random.default_rng(30)
        for definition in builtin_series():
            if not definition.id.startswith("french-"):
                continue
            save_revision(
                definition.id,
                definition.provider,
                definition.metadata,
                [
                    FactorObservation(
                        date=d.date(),
                        value=0.002
                        if definition.id == "french-developed-rf"
                        else float(rng.normal(0, 0.04)),
                    )
                    for d in dates
                ],
                "french-source"
                if definition.provider == "french_developed"
                else "momentum-source",
                self.user_id,
                None,
            )
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": d.date().isoformat(),
                    "close": 0.9,
                    "adj_close": 0.9,
                    "fetched_at": "2025-01-01",
                }
                for d in pd.bdate_range("2018-01-01", "2024-12-31")
            ],
        )
        config = {
            **self.configuration,
            "model": "french",
            "currency": "USD",
            "factors": [],
            "rolling_window": 84,
        }
        values = {
            f"series:french-developed-{k}": -0.2 if k == "mkt-rf" else 0
            for k in ["mkt-rf", "smb", "hml", "rmw", "cma", "wml"]
        }
        data = self.report(configuration=config, shock={"values": values})
        self.assertEqual(data["primary"]["configuration"]["currency"], "USD")
        self.assertEqual(
            data["primary"]["configuration"]["factors"],
            data["objective"]["configuration"]["factors"],
        )
        sample = {p["end_date"]: p for p in data["primary"]["sample"]}
        for point in data["primary_history"]["points"]:
            self.assertAlmostEqual(
                point["reconstructed_return"],
                sample[point["end_date"]]["fitted_return"] + 0.002,
            )
