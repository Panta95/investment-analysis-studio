import unittest
from datetime import date

import numpy as np
import pandas as pd

from _regression_support import RegressionFixture
from app.db.cache import upsert_prices
from app.db.connection import get_connection
from app.db.factors import save_revision
from app.db.portfolios import get_portfolio, insert_portfolio
from app.db.users import insert_user
from app.schemas.factor_analysis import FactorSample
from app.schemas.factors import FactorMetadata, FactorObservation
from app.services.factors.sources import builtin_series
from app.services.factors.statistics import analyze_sample, chronological_validation


class FactorStatisticsTests(unittest.TestCase):
    def test_near_collinear_factors_have_finite_diagnostics_and_flag_influence(self):
        rng = np.random.default_rng(8)
        a = rng.normal(0, 0.03, 100)
        b = a + rng.normal(0, 1e-7, 100)
        y = 0.5 * a + rng.normal(0, 0.003, 100)
        y[50] += 0.15
        dates = pd.date_range("2010-01-31", periods=101, freq="ME")
        sample = [
            FactorSample(
                start_date=dates[i].date().isoformat(),
                end_date=dates[i + 1].date().isoformat(),
                portfolio_return=y[i],
                target_return=y[i],
                factors={"a": a[i], "b": b[i]},
            )
            for i in range(100)
        ]
        fit, _, diag, _, _ = analyze_sample(sample, ["a", "b"], "monthly", 60)
        self.assertGreater(diag.condition_number, 30)
        self.assertGreater(diag.influential_count, 0)
        self.assertTrue(fit.warnings)
        diag.model_dump_json()

    def test_known_exposures_diagnostics_and_same_sample_comparison(self):
        rng = np.random.default_rng(17)
        x = rng.normal(0, 0.03, (180, 3))
        y = 0.002 + x @ np.array([0.6, -0.2, 0.3]) + rng.normal(0, 0.002, 180)
        dates = pd.date_range("2000-01-31", periods=181, freq="ME")
        sample = [
            FactorSample(
                start_date=dates[i].date().isoformat(),
                end_date=dates[i + 1].date().isoformat(),
                portfolio_return=y[i],
                target_return=y[i],
                factors=dict(zip(["market", "rates", "style"], x[i], strict=True)),
            )
            for i in range(180)
        ]
        fit, rolling, diag, validation, comparison = analyze_sample(
            sample, ["market", "rates", "style"], "monthly", 60
        )
        np.testing.assert_allclose(
            [p.estimate for p in fit.coefficients], [0.002, 0.6, -0.2, 0.3], atol=0.02
        )
        self.assertEqual(len(rolling), 121)
        self.assertEqual(comparison.fit.observations, fit.observations)
        self.assertEqual(
            comparison.validation.training_observations,
            validation.training_observations,
        )
        self.assertLess(validation.rmse_pct, comparison.validation.rmse_pct)
        self.assertLess(diag.joint_wald_p_value, 0.001)
        self.assertTrue(all(v < 1.2 for v in diag.vif.values()))
        np.testing.assert_allclose(diag.correlation, np.corrcoef(x, rowvar=False))
        self.assertEqual(
            validation.points[0].date, comparison.validation.points[0].date
        )

    def test_validation_coefficients_do_not_see_future_target_returns(self):
        rng = np.random.default_rng(31)
        x = rng.normal(0, 0.03, (120, 2))
        y = x @ [0.7, 0.3] + rng.normal(0, 0.002, 120)
        dates = [str(i) for i in range(120)]
        before = chronological_validation(y, x, dates, "monthly", 84)
        y[-1] += 100
        after = chronological_validation(y, x, dates, "monthly", 84)
        self.assertEqual(
            [p.predicted for p in before.points], [p.predicted for p in after.points]
        )
        self.assertNotEqual(before.rmse_pct, after.rmse_pct)


class FactorAnalysisApiTests(RegressionFixture):
    def setUp(self):
        super().setUp()
        dates = pd.date_range("2018-01-31", "2024-12-31", freq="ME")
        values = np.random.default_rng(7).normal(0, 0.03, len(dates))
        self.style = self._series("style", "long_short", dates, values)
        self.request = {
            "portfolio_id": self.portfolio["id"],
            "model": "multi_asset",
            "end": "2024-12-31",
            "factors": [
                {"source": "card", "id": self.cards[1]["id"], "role": "equity"},
                {"source": "series", "id": self.style.id, "role": "style"},
            ],
        }

    def _series(
        self,
        id,
        kind,
        dates,
        values,
        currency="EUR",
        frequency="monthly",
        checksum="fixture",
    ):
        metadata = FactorMetadata(
            name=id,
            kind=kind,
            frequency=frequency,
            unit="index_points" if kind.endswith("index") else "decimal",
            currency=currency,
            source="test",
            hedging="not_applicable",
        )
        return save_revision(
            id,
            "csv",
            metadata,
            [
                FactorObservation(date=d.date(), value=float(v))
                for d, v in zip(dates, values, strict=True)
            ],
            checksum,
            self.user_id,
            None,
        )[0]

    def run_analysis(self, changes=None):
        response = self.client.post(
            "/api/factor-analysis", json={**self.request, **(changes or {})}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_multiple_factors_have_full_rolling_and_conditional_validation(self):
        data = self.run_analysis()
        self.assertEqual(len(data["fit"]["coefficients"]), 3)
        self.assertEqual(data["fit"]["observations"], 83)
        self.assertEqual(len(data["rolling"]), 24)
        self.assertEqual(data["validation"]["status"], "available")
        self.assertEqual(data["comparison"]["fit"]["observations"], 83)
        self.assertIsNotNone(data["configuration"]["factors"][1]["revision_id"])
        self.assert_attribution(data)
        for row in data["sample"]:
            self.assertAlmostEqual(
                row["target_return"], row["fitted_return"] + row["residual"]
            )

    def test_current_composition_is_explicit_and_does_not_modify_holdings(self):
        before = get_portfolio(self.portfolio["id"], self.user_id)
        result = self.run_analysis(
            {"perspective": "current_composition", "rebalancing": "none"}
        )
        self.assertEqual(result["target"]["weights"][0]["weight_pct"], 100)
        self.assertEqual(result["target"]["snapshot_date"], date.today().isoformat())
        self.assertEqual(result["target"]["rebalancing"], "none")
        self.assertEqual(get_portfolio(self.portfolio["id"], self.user_id), before)
        self.assertTrue(any("ex post" in w for w in result["warnings"]))
        self.assert_attribution(result)

    def assert_attribution(self, data):
        import json
        import math

        attribution = data["attribution"]
        self.assertEqual(len(attribution["returns"]["periods"]), len(data["sample"]))
        for period, row in zip(
            attribution["returns"]["periods"], data["sample"], strict=True
        ):
            self.assertEqual(period["end_date"], row["end_date"])
            self.assertAlmostEqual(
                sum(period["contributions"].values()), row["portfolio_return"]
            )
            self.assertEqual(
                period["contributions"].get("risk_free"), row["risk_free_return"]
            )
        compound = math.prod(1 + p["portfolio_return"] for p in data["sample"]) - 1
        self.assertAlmostEqual(attribution["returns"]["compounded_return"], compound)
        self.assertAlmostEqual(
            sum(attribution["returns"]["linked_contributions"].values()), compound
        )
        self.assertEqual(attribution["risk"]["return_basis"], data["return_basis"])
        for key in [
            "reconciliation_error",
            "total_reconciliation_error",
            "contribution_reconciliation_error",
        ]:
            self.assertAlmostEqual(attribution["risk"][key], 0)
        json.dumps(data, allow_nan=False)

    def test_saved_model_and_benchmark_use_explicit_weights(self):
        model = insert_portfolio(
            self.user_id,
            {
                "name": "Mix",
                "kind": "portfolio",
                "allocation_mode": "weight",
                "positions": [
                    {"card_id": self.cards[0]["id"], "weight_pct": 60},
                    {"card_id": self.cards[1]["id"], "weight_pct": 40},
                ],
            },
        )
        data = self.run_analysis({"portfolio_id": model["id"], "perspective": "model"})
        self.assertEqual(
            {w["card_id"]: w["weight_pct"] for w in data["target"]["weights"]},
            {self.cards[0]["id"]: 60, self.cards[1]["id"]: 40},
        )
        self.assertEqual(data["target"]["rebalancing"], "monthly")
        self.assert_attribution(data)
        self.assertEqual(
            get_portfolio(model["id"], self.user_id)["rebalancing"], "daily"
        )

    def test_french_converts_target_to_usd_and_subtracts_rf_only_once(self):
        dates = pd.date_range("2018-01-31", "2024-12-31", freq="ME")
        rng = np.random.default_rng(50)
        for definition in builtin_series():
            if not definition.id.startswith("french-"):
                continue
            values = (
                np.full(len(dates), 0.002)
                if definition.id.endswith("-rf")
                and not definition.id.endswith("mkt-rf")
                else rng.normal(0, 0.04, len(dates))
            )
            save_revision(
                definition.id,
                definition.provider,
                definition.metadata,
                [
                    FactorObservation(date=d.date(), value=float(v))
                    for d, v in zip(dates, values, strict=True)
                ],
                "french-file"
                if definition.provider == "french_developed"
                else "mom-file",
                self.user_id,
                None,
            )
        days = pd.bdate_range("2018-01-01", "2024-12-31")
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": d.date().isoformat(),
                    "close": float(1 + i * 0.0001),
                    "adj_close": float(1 + i * 0.0001),
                    "fetched_at": "2025-01-01",
                }
                for i, d in enumerate(days)
            ],
        )
        data = self.run_analysis(
            {"model": "french", "currency": "USD", "factors": [], "rolling_window": 84}
        )
        self.assertEqual(len(data["fit"]["coefficients"]), 7)
        self.assertEqual(
            data["monetary"]["name"], "French Developed · RF · Monetario USA"
        )
        from app.db.factors import get_series

        market = {
            p.date.isoformat()[:7]: p.value
            for p in get_series("french-developed-mkt-rf").observations
        }
        for row in data["sample"]:
            self.assertAlmostEqual(
                row["target_return"], row["portfolio_return"] - 0.002
            )
            self.assertAlmostEqual(
                row["factors"]["series:french-developed-mkt-rf"],
                market[row["end_date"][:7]],
            )
        self.assertEqual(data["return_basis"], "excess_returns")
        self.assert_attribution(data)
        eur = self.run_analysis()
        usd_rates = {d.date().isoformat(): 1 + i * 0.0001 for i, d in enumerate(days)}
        self.assertAlmostEqual(
            data["sample"][0]["portfolio_return"],
            (1 + eur["sample"][0]["portfolio_return"])
            * usd_rates[data["sample"][0]["start_date"]]
            / usd_rates[data["sample"][0]["end_date"]]
            - 1,
        )

    def test_invalid_currency_duplicates_and_nonidentifiable_sources(self):
        for patch in [
            {"model": "french"},
            {"factors": [self.request["factors"][0]] * 2},
        ]:
            self.assertEqual(
                self.client.post(
                    "/api/factor-analysis", json={**self.request, **patch}
                ).status_code,
                422,
            )
        response = self.client.post(
            "/api/factor-analysis", json={**self.request, "currency": "USD"}
        )
        self.assertEqual(response.status_code, 400)

    def test_missing_factor_month_preserves_contiguity_and_comparison_sample(self):
        from app.db.factors import get_series

        source = get_series(self.style.id)
        points = [
            p.model_copy(update={"value": None}) if p.date == date(2019, 6, 30) else p
            for p in source.observations
        ]
        save_revision(
            source.id,
            "csv",
            source.metadata,
            points,
            "gap",
            self.user_id,
            source.current_revision.id,
        )
        data = self.run_analysis()
        self.assertGreaterEqual(data["fit"]["start_date"], "2019-06-01")
        self.assertEqual(
            data["comparison"]["fit"]["start_date"], data["fit"]["start_date"]
        )
        self.assertGreater(data["excluded_periods"], 0)
        self.assertTrue(
            all(
                a["end_date"] == b["start_date"]
                for a, b in zip(data["sample"][:-1], data["sample"][1:], strict=True)
            )
        )

    def test_macro_basis_points_are_not_treated_as_investible_returns(self):
        monetary, _ = self._monetary()
        dates = pd.date_range("2018-01-31", "2024-12-31", freq="ME")
        values = np.random.default_rng(23).normal(0, 20, len(dates))
        meta = FactorMetadata(
            name="Spread",
            kind="macro_change",
            frequency="monthly",
            unit="basis_points",
            currency="EUR",
            source="test",
        )
        macro, _ = save_revision(
            "macro",
            "csv",
            meta,
            [
                FactorObservation(date=d.date(), value=float(v))
                for d, v in zip(dates, values, strict=True)
            ],
            "test",
            self.user_id,
            None,
        )
        data = self.run_analysis(
            {
                "risk_free_series_id": monetary.id,
                "factors": [
                    self.request["factors"][0],
                    {"source": "series", "id": macro.id, "role": "credit"},
                ],
            }
        )
        values_by_month = {
            d.date().isoformat()[:7]: v for d, v in zip(dates, values, strict=True)
        }
        from app.db.cache import get_prices

        prices = {
            p["date"]: p["price"]
            for p in get_prices(
                "yahoo", "BENCHMARK", date(2018, 1, 1), date(2024, 12, 31)
            )
        }
        for row in data["sample"]:
            self.assertEqual(
                row["factors"]["series:macro"], values_by_month[row["end_date"][:7]]
            )
            self.assertAlmostEqual(
                row["factors"][f"card:{self.cards[1]['id']}"],
                prices[row["end_date"]] / prices[row["start_date"]]
                - 1
                - row["risk_free_return"],
            )
        self.assertEqual(data["factors"][1]["unit"], "basis_points")
        self.assert_attribution(data)

    def test_model_with_shares_uses_current_valued_weights(self):
        model = insert_portfolio(
            self.user_id,
            {
                "name": "Quote",
                "kind": "portfolio",
                "allocation_mode": "shares",
                "positions": [
                    {"card_id": self.cards[0]["id"], "shares": 10},
                    {"card_id": self.cards[1]["id"], "shares": 20},
                ],
            },
        )
        data = self.run_analysis(
            {"portfolio_id": model["id"], "perspective": "model", "rebalancing": "none"}
        )
        self.assertAlmostEqual(
            sum(w["weight_pct"] for w in data["target"]["weights"]), 100
        )
        self.assertEqual(len(data["target"]["weights"]), 2)
        self.assertIsNotNone(data["target"]["simulation_start_date"])

    def test_current_share_weights_refuse_stale_currency_conversion(self):
        from app.db.instrument_cards import update_instrument_card

        update_instrument_card(self.cards[1]["id"], {"currency": "USD"}, {"currency"})
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": "2024-12-31",
                    "close": 0.9,
                    "adj_close": 0.9,
                    "fetched_at": "2025-01-01",
                }
            ],
        )
        model = insert_portfolio(
            self.user_id,
            {
                "name": "FX scaduto",
                "kind": "portfolio",
                "allocation_mode": "shares",
                "positions": [{"card_id": self.cards[1]["id"], "shares": 10}],
            },
        )
        response = self.client.post(
            "/api/factor-analysis",
            json={**self.request, "portfolio_id": model["id"], "perspective": "model"},
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("pesi correnti", response.text)

    def test_configurations_are_personal_and_foreign_targets_are_hidden(self):
        result = self.run_analysis()
        config = {"name": "Prova", "configuration": result["configuration"]}
        saved = self.client.post("/api/factor-analysis/configurations", json=config)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(
            self.client.post(
                "/api/factor-analysis/configurations", json=config
            ).status_code,
            409,
        )
        user = insert_user(
            username="other-factor", password_hash="unused", role="member"
        )
        other = insert_portfolio(user["id"], {"name": "Privato", "kind": "real"})
        self.assertEqual(
            self.client.post(
                "/api/factor-analysis",
                json={**self.request, "portfolio_id": other["id"]},
            ).status_code,
            404,
        )
        with get_connection() as connection:
            connection.execute(
                "UPDATE factor_configurations SET user_id=? WHERE id=?",
                (user["id"], saved.json()["id"]),
            )
        self.assertEqual(
            self.client.get("/api/factor-analysis/configurations").json(), []
        )
        self.assertEqual(
            self.client.delete(
                f"/api/factor-analysis/configurations/{saved.json()['id']}"
            ).status_code,
            404,
        )

    # Giro 8: obbligazioni escluse, controllo della storia, configurazioni aggiornate.

    def test_direct_bonds_are_excluded_and_other_weights_rescaled(self):
        from app.db.instrument_cards import insert_instrument_card

        bond = insert_instrument_card(
            {
                "primary_identifier": "IT0000000BTP",
                "primary_identifier_type": "isin",
                "instrument_type": "bond",
                "name": "BTP di prova",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )
        model = insert_portfolio(
            self.user_id,
            {
                "name": "Con BTP",
                "kind": "portfolio",
                "allocation_mode": "weight",
                "positions": [
                    {"card_id": self.cards[0]["id"], "weight_pct": 60},
                    {"card_id": self.cards[1]["id"], "weight_pct": 30},
                    {"card_id": bond["id"], "weight_pct": 10},
                ],
            },
        )
        data = self.run_analysis({"portfolio_id": model["id"], "perspective": "model"})
        weights = {w["card_id"]: w["weight_pct"] for w in data["target"]["weights"]}
        self.assertAlmostEqual(weights[self.cards[0]["id"]], 60 / 0.9)
        self.assertAlmostEqual(weights[self.cards[1]["id"]], 30 / 0.9)
        self.assertEqual(
            [(w["card_id"], w["weight_pct"]) for w in data["target"]["excluded"]],
            [(bond["id"], 10)],
        )
        check = self.client.post(
            "/api/factor-analysis/check",
            json={**self.request, "portfolio_id": model["id"], "perspective": "model"},
        )
        self.assertEqual(check.status_code, 200, check.text)
        self.assertEqual(check.json()["excluded"][0]["card_id"], bond["id"])
        only_bond = insert_portfolio(
            self.user_id,
            {
                "name": "Solo BTP",
                "kind": "portfolio",
                "allocation_mode": "weight",
                "positions": [{"card_id": bond["id"], "weight_pct": 100}],
            },
        )
        response = self.client.post(
            "/api/factor-analysis",
            json={
                **self.request,
                "portfolio_id": only_bond["id"],
                "perspective": "model",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("solo obbligazioni", response.json()["detail"])

    def test_history_check_matches_the_calculated_sample(self):
        data = self.run_analysis()
        response = self.client.post("/api/factor-analysis/check", json=self.request)
        self.assertEqual(response.status_code, 200, response.text)
        check = response.json()
        self.assertEqual(check["observations"], data["fit"]["observations"])
        self.assertEqual(check["start_date"], data["fit"]["start_date"])
        self.assertEqual(check["end_date"], data["fit"]["end_date"])
        self.assertEqual(check["minimum"], 36)
        self.assertEqual(check["rolling_estimates"], len(data["rolling"]))
        self.assertEqual(
            [s["role"] for s in check["sources"]], ["target", "factor", "factor"]
        )
        self.assertEqual(check["excluded"], [])

    def test_saved_configuration_can_be_replaced(self):
        result = self.run_analysis()
        first = self.client.post(
            "/api/factor-analysis/configurations",
            json={"name": "Prima", "configuration": result["configuration"]},
        ).json()
        self.client.post(
            "/api/factor-analysis/configurations",
            json={"name": "Seconda", "configuration": result["configuration"]},
        )
        changed = {**result["configuration"], "rolling_window": 48}
        response = self.client.put(
            f"/api/factor-analysis/configurations/{first['id']}",
            json={"name": "Prima rivista", "configuration": changed},
        )
        self.assertEqual(response.status_code, 200, response.text)
        saved = {
            c["id"]: c
            for c in self.client.get("/api/factor-analysis/configurations").json()
        }
        self.assertEqual(saved[first["id"]]["name"], "Prima rivista")
        self.assertEqual(saved[first["id"]]["configuration"]["rolling_window"], 48)
        self.assertEqual(
            self.client.put(
                f"/api/factor-analysis/configurations/{first['id']}",
                json={"name": "Seconda", "configuration": changed},
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.put(
                "/api/factor-analysis/configurations/assente",
                json={"name": "Altra", "configuration": changed},
            ).status_code,
            404,
        )
