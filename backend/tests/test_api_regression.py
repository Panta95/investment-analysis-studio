"""Real cache/accounting adapters, authorization, and HTTP serialization."""

from datetime import date

import numpy as np

from _regression_support import RegressionFixture
from app.db.cache import upsert_prices
from app.db.connection import get_connection
from app.db.factors import save_revision
from app.db.instrument_cards import update_instrument_card
from app.db.portfolios import insert_portfolio
from app.db.users import insert_user
from app.schemas.transactions import TransactionCreateRequest
from app.services.real_portfolios import RealPortfolioService


class RegressionApiTests(RegressionFixture):
    def test_real_history_hac_rolling_and_export_are_consistent(self):
        response = self.client.post(self.path, json=self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["currency"], "EUR")
        self.assertEqual(data["fit"]["observations"], 83)
        self.assertEqual(len(data["rolling"]), 48)
        self.assertAlmostEqual(
            data["fit"]["coefficients"][1]["estimate"], 0.7, delta=0.1
        )
        for row in data["sample"]:
            self.assertAlmostEqual(
                row["portfolio_return"], row["fitted_return"] + row["residual"]
            )

    def test_monetary_excess_returns_match_independent_fit_and_pin_revision(self):
        monetary, points = self._monetary()
        payload = {
            **self.payload,
            "risk_free_series_id": monetary.id,
            "risk_free_revision_id": monetary.current_revision.id,
        }
        response = self.client.post(self.path, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["return_basis"], "excess_returns")
        self.assertGreaterEqual(result["fit"]["start_date"], "2019-10-01")
        values = {p.date.isoformat(): p.value for p in points}
        for row in result["sample"]:
            rf = values[row["end_date"]] / values[row["start_date"]] - 1
            self.assertAlmostEqual(row["risk_free_return"], rf)
            self.assertAlmostEqual(
                row["portfolio_excess_return"], row["portfolio_return"] - rf
            )
            self.assertAlmostEqual(
                row["benchmark_excess_return"], row["benchmark_return"] - rf
            )
            self.assertAlmostEqual(
                row["fitted_return"] + row["residual"], row["portfolio_excess_return"]
            )
        x = np.column_stack(
            [
                np.ones(len(result["sample"])),
                [r["benchmark_excess_return"] for r in result["sample"]],
            ]
        )
        y = np.array([r["portfolio_excess_return"] for r in result["sample"]])
        np.testing.assert_allclose(
            [c["estimate"] for c in result["fit"]["coefficients"]],
            np.linalg.lstsq(x, y, rcond=None)[0],
        )
        changed = [p.model_copy(update={"value": p.value**1.2}) for p in points]
        save_revision(
            monetary.id,
            "csv",
            monetary.metadata,
            changed,
            "revised",
            self.user_id,
            monetary.current_revision.id,
        )
        again = self.client.post(self.path, json=payload).json()
        self.assertEqual(again["sample"], result["sample"])
        self.assertEqual(
            again["risk_free"]["revision"]["id"], monetary.current_revision.id
        )
        latest = self.client.post(
            self.path, json={**self.payload, "risk_free_series_id": monetary.id}
        ).json()
        self.assertNotEqual(
            latest["risk_free"]["revision"]["id"], monetary.current_revision.id
        )
        self.assertEqual(
            latest["configuration"]["risk_free_revision_id"],
            latest["risk_free"]["revision"]["id"],
        )

    def test_usd_monetary_cannot_be_subtracted_from_eur_returns(self):
        monetary, _ = self._monetary(currency="USD")
        response = self.client.post(
            self.path, json={**self.payload, "risk_free_series_id": monetary.id}
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("EUR", response.text)

    def test_monetary_missing_endpoint_is_never_carried_forward(self):
        monetary, _ = self._monetary(gap="2020-03-31")
        response = self.client.post(
            self.path, json={**self.payload, "risk_free_series_id": monetary.id}
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertGreaterEqual(result["fit"]["start_date"], "2020-04-30")
        self.assertTrue(
            all(
                row["start_date"] != "2020-03-31" and row["end_date"] != "2020-03-31"
                for row in result["sample"]
            )
        )

    def test_cash_flow_does_not_create_a_return(self):
        before = self.client.post(self.path, json=self.payload).json()
        from app.db.cache import get_prices

        price = get_prices("yahoo", "TARGET", date(2021, 1, 4), date(2021, 1, 4))[0][
            "price"
        ]
        RealPortfolioService().create_transaction(
            self.user_id,
            self.portfolio["id"],
            TransactionCreateRequest(
                card_id=self.cards[0]["id"],
                type="buy",
                trade_date=date(2021, 1, 4),
                quantity=10,
                price=price,
            ),
        )
        after = self.client.post(self.path, json=self.payload)
        self.assertEqual(after.status_code, 200, after.text)
        np.testing.assert_allclose(
            [row["portfolio_return"] for row in before["sample"]],
            [row["portfolio_return"] for row in after.json()["sample"]],
            atol=2e-5,
        )

    def test_weekly_and_insufficient_sample(self):
        response = self.client.post(
            self.path,
            json={**self.payload, "frequency": "weekly", "rolling_window": 52},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertGreater(response.json()["fit"]["observations"], 300)
        response = self.client.post(
            self.path, json={**self.payload, "start": "2024-01-01"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Servono almeno 36", response.text)

    def test_auth_ownership_and_private_model(self):
        user = insert_user(username="other", password_hash="x", role="member")
        foreign = insert_portfolio(user["id"], {"name": "Privato", "kind": "real"})
        self.assertEqual(
            self.client.post(
                f"/api/portfolios/{foreign['id']}/regression", json=self.payload
            ).status_code,
            404,
        )
        model = insert_portfolio(
            user["id"], {"name": "Privato modello", "kind": "benchmark"}
        )
        self.assertEqual(
            self.client.post(
                self.path, json={"benchmark_portfolio_id": model["id"]}
            ).status_code,
            404,
        )
        self.client.cookies.clear()
        self.assertEqual(
            self.client.post(self.path, json=self.payload).status_code, 401
        )

    def test_invalid_requests_are_422(self):
        for payload in [
            {},
            {**self.payload, "benchmark_portfolio_id": "other"},
            {**self.payload, "start": "2025-01-01"},
            {**self.payload, "frequency": "daily"},
            {**self.payload, "rolling_window": 0},
            {**self.payload, "frequency": "weekly", "rolling_window": 36},
        ]:
            with self.subTest(payload=payload):
                self.assertEqual(
                    self.client.post(self.path, json=payload).status_code, 422
                )

    def test_price_only_index_cannot_claim_total_return(self):
        update_instrument_card(
            self.cards[1]["id"], {"total_return": False}, {"total_return"}
        )
        response = self.client.post(self.path, json=self.payload)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("price return", response.text)

    def test_owned_model_benchmark_uses_the_same_cached_returns(self):
        model = insert_portfolio(
            self.user_id,
            {
                "name": "Modello",
                "kind": "benchmark",
                "allocation_mode": "weight",
                "positions": [{"card_id": self.cards[1]["id"], "weight_pct": 100}],
            },
        )
        direct = self.client.post(self.path, json=self.payload).json()
        response = self.client.post(
            self.path,
            json={
                "benchmark_portfolio_id": model["id"],
                "end": "2024-12-31",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        np.testing.assert_allclose(
            [row["benchmark_return"] for row in direct["sample"]],
            [row["benchmark_return"] for row in response.json()["sample"]],
            atol=1e-6,
        )

    def test_missing_quotes_do_not_get_compressed_into_hac_lags(self):
        with get_connection() as connection:
            connection.execute(
                "DELETE FROM prices WHERE symbol = ? AND trade_date BETWEEN ? AND ?",
                ("TARGET", "2020-03-01", "2020-04-30"),
            )
            connection.commit()
        response = self.client.post(self.path, json=self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertGreater(data["fit"]["start_date"], "2020-04-30")
        self.assertGreater(data["excluded_periods"], 0)
        self.assertTrue(any("continuo" in message for message in data["warnings"]))
        self.assertTrue(
            all(
                a["end_date"] == b["start_date"]
                for a, b in zip(data["sample"][:-1], data["sample"][1:], strict=True)
            )
        )

    def test_stale_fx_cannot_support_a_regression(self):
        update_instrument_card(self.cards[1]["id"], {"currency": "USD"}, {"currency"})
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": "2018-01-01",
                    "close": 0.9,
                    "adj_close": 0.9,
                    "fetched_at": "2025-01-01T00:00:00Z",
                }
            ],
        )
        response = self.client.post(self.path, json=self.payload)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("disponibili 0", response.text)

    def test_missing_adjusted_prices_cannot_claim_reinvested_dividends(self):
        update_instrument_card(
            self.cards[1]["id"], {"instrument_type": "stock"}, {"instrument_type"}
        )
        with get_connection() as connection:
            connection.execute(
                "UPDATE prices SET adj_close = NULL WHERE symbol = ?", ("BENCHMARK",)
            )
            connection.commit()
        response = self.client.post(self.path, json=self.payload)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("rettificata", response.text)
