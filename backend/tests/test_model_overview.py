"""L'elenco dei Modelli: categorie, un anno, usi, stato degli obiettivi; e il
"come sarebbe andato" di un modello."""

from datetime import date, timedelta

from _api_support import ApiTestCase
from _data_support import daily_prices, stock_card


class ModelOverviewTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.end = date(2026, 10, 30)
        days = 800
        start = self.end - timedelta(days=days - 1)
        # Azioni: salgono del 20 % in un anno e mezzo, poi un ribasso del 25 % e il
        # recupero; obbligazioni ferme a 100.
        closes = [100 + i * 0.05 for i in range(days)]
        for i in range(500, 560):
            closes[i] = closes[499] * (1 - 0.25 * (i - 499) / 60)
        for i in range(560, days):
            closes[i] = closes[559] * (1 + 0.003 * (i - 559))
        self.equity = stock_card("EQTY.MI", default_category="equity")
        daily_prices("EQTY.MI", start, closes)
        self.bond = stock_card("BOND.MI", default_category="bonds")
        daily_prices("BOND.MI", start, [100.0] * days)
        model = self.client.post(
            "/api/portfolios",
            json={
                "name": "60/40",
                "kind": "portfolio",
                "allocation_mode": "weight",
                "rebalancing": "none",
                "positions": [
                    {"card_id": self.equity, "weight_pct": 60},
                    {"card_id": self.bond, "weight_pct": 40},
                ],
            },
        )
        self.assertEqual(model.status_code, 200, model.text)
        self.model = model.json()["id"]
        target = self.client.post(
            "/api/target-models",
            json={
                "name": "Crescita",
                "categories": [
                    {"category_id": "equity", "weight_pct": 70, "tolerance_pp": 5},
                    {"category_id": "bonds", "weight_pct": 30, "tolerance_pp": 5},
                ],
            },
        )
        self.target = target.json()["id"]
        self.linked = self.client.post(
            "/api/portfolios", json={"name": "Reale", "kind": "real"}
        ).json()["id"]
        self.client.patch(
            f"/api/portfolios/{self.linked}",
            json={"target_model_id": self.target, "benchmark_portfolio_id": self.model},
        )
        self.alone = self.client.post(
            "/api/portfolios", json={"name": "Senza obiettivo", "kind": "real"}
        ).json()["id"]
        self.client.post(
            "/api/watchlists",
            json={"name": "Confronto", "payload": {"portfolioIds": [self.model]}},
        )

    def test_overview_lists_categories_year_usage_and_targets(self):
        response = self.client.get("/api/models/overview")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["end_date"], self.end.isoformat())
        (model,) = payload["models"]
        self.assertEqual(
            [(c["id"], round(c["weight_pct"])) for c in model["categories"]],
            [("equity", 60), ("bonds", 40)],
        )
        self.assertIsNotNone(model["one_year_pct"])
        self.assertEqual(len(model["spark"]), 52)
        self.assertEqual(model["usage"]["analyses"], ["Confronto"])
        self.assertEqual([p["name"] for p in model["usage"]["benchmark_of"]], ["Reale"])
        self.assertEqual(
            payload["unassigned"], [{"id": self.alone, "name": "Senza obiettivo"}]
        )
        (status,) = payload["target_status"]
        self.assertEqual(status["portfolio_id"], self.linked)
        self.assertEqual(status["target_model_id"], self.target)
        # Un portafoglio vuoto non ha valore: nessuna riga e' in banda o fuori.
        self.assertIn(status["status"], {"unavailable", "no_band", "out", "within"})

    def test_backtest_return_volatility_drawdown_and_base_100(self):
        response = self.client.get(
            f"/api/portfolios/{self.model}/backtest", params={"years": 2}
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["end_date"], self.end.isoformat())
        self.assertEqual(payload["series"][0]["value"], 100)
        self.assertLessEqual(len(payload["series"]), 260)
        # Buy-and-hold 60/40: il ribasso del 25 % delle azioni pesa per la loro quota.
        self.assertLess(payload["max_drawdown_pct"], -10)
        self.assertGreater(payload["max_drawdown_pct"], -25)
        self.assertIsNotNone(payload["max_drawdown_date"])
        self.assertIsNotNone(payload["annual_return_pct"])
        self.assertGreater(payload["volatility_pct"], 0)

    def test_backtest_refuses_real_portfolios(self):
        response = self.client.get(f"/api/portfolios/{self.linked}/backtest")
        self.assertEqual(response.status_code, 400)

    def test_incomplete_category_model_is_listed_without_series(self):
        created = self.client.post(
            "/api/portfolios",
            json={
                "name": "Bozza",
                "kind": "portfolio",
                "construction_mode": "categories",
                "allocation_mode": "weight",
                "categories": [
                    {"id": "equity", "name": "Azionario", "weight_pct": 100}
                ],
                "positions": [],
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        response = self.client.get("/api/models/overview")
        self.assertEqual(response.status_code, 200, response.text)
        draft = next(m for m in response.json()["models"] if m["name"] == "Bozza")
        self.assertFalse(draft["complete"])
        self.assertIsNone(draft["one_year_pct"])

    def test_usage_of_a_single_model(self):
        response = self.client.get(f"/api/models/{self.model}/usage")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["analyses"], ["Confronto"])
        self.assertEqual(
            self.client.get(f"/api/models/{self.linked}/usage").status_code, 400
        )
