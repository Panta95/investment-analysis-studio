"""Prezzi, un anno, sparkline e "da controllare" dell'elenco degli strumenti."""

from datetime import date, timedelta

from _api_support import ApiTestCase
from _data_support import daily_prices, stock_card


class CardMarketTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.end = date(2026, 10, 30)
        start = self.end - timedelta(days=399)
        # Da 100 a 140 in 400 giorni, in linea retta: un anno prima della fine
        # (365 giorni) la chiusura e' 100 + 34 * 0,1 = 103,4 circa.
        self.steady = stock_card("STDY.MI")
        daily_prices("STDY.MI", start, [100 + i * 0.1 for i in range(400)])
        # Un salto del 30 % che rientra il giorno dopo: un prezzo da verificare.
        self.spiky = stock_card("SPKY.MI")
        closes = [50.0 + (i % 3) * 0.1 for i in range(400)]
        closes[200] = 65.0
        daily_prices("SPKY.MI", start, closes)
        # Fermo da un mese mentre gli altri arrivano a fine ottobre.
        self.stale = stock_card("STAL.MI", status="needs_review")
        daily_prices("STAL.MI", start, [20.0] * 370)

    def overview(self):
        response = self.client.get("/api/cards/overview")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        return payload, {row["id"]: row["market"] for row in payload["results"]}

    def test_price_day_change_year_and_spark(self):
        payload, market = self.overview()
        self.assertEqual(payload["prices_date"], self.end.isoformat())
        steady = market[self.steady]
        self.assertAlmostEqual(steady["price"], 139.9)
        self.assertEqual(steady["price_date"], self.end.isoformat())
        self.assertAlmostEqual(steady["day_change_pct"], (139.9 / 139.8 - 1) * 100)
        self.assertAlmostEqual(steady["one_year_pct"], (139.9 / 103.4 - 1) * 100, 1)
        self.assertEqual(len(steady["spark"]), 52)
        self.assertEqual(steady["checks"], [])

    def test_checks_name_spikes_stale_prices_and_cards_to_review(self):
        _, market = self.overview()
        spiky = [c["kind"] for c in market[self.spiky]["checks"]]
        self.assertEqual(spiky, ["suspect_prices"])
        self.assertEqual(market[self.spiky]["checks"][0]["count"], 1)
        stale = market[self.stale]["checks"]
        self.assertEqual([c["kind"] for c in stale], ["card_review", "stale_price"])
        self.assertEqual(stale[1]["date"], (self.end - timedelta(days=30)).isoformat())

    def test_card_market_returns_horizons_and_risk(self):
        response = self.client.get(f"/api/cards/{self.steady}/market")
        self.assertEqual(response.status_code, 200)
        market = response.json()
        self.assertAlmostEqual(market["returns"]["1m"], (139.9 / 136.9 - 1) * 100, 1)
        self.assertIsNone(market["returns"]["3y"])
        self.assertAlmostEqual(market["risk"]["max_drawdown_pct"], 0)
        self.assertAlmostEqual(market["risk"]["high"], 139.9)
        stale = self.client.get(f"/api/cards/{self.stale}/market").json()
        self.assertIn("stale_price", [c["kind"] for c in stale["checks"]])

    def test_archived_cards_are_listed_but_do_not_set_the_prices_date(self):
        archived = stock_card("ARCH.MI", status="archived")
        daily_prices("ARCH.MI", self.end + timedelta(days=1), [10.0])
        payload, _ = self.overview()
        self.assertIn(archived, [row["id"] for row in payload["results"]])
        self.assertEqual(payload["prices_date"], self.end.isoformat())


class CardPositionTests(ApiTestCase):
    """La posizione nella scheda somma i portafogli reali dell'utente."""

    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.card = stock_card("POSN.MI")
        daily_prices("POSN.MI", date(2026, 10, 1), [12.0] * 20)
        account = self.client.post(
            "/api/accounts", json={"name": "Conto", "opening_balance": 10000}
        ).json()["id"]
        self.portfolios = [
            self.client.post(
                "/api/portfolios",
                json={"name": name, "kind": "real", "account_id": account},
            ).json()["id"]
            for name in ("Primo", "Secondo")
        ]

    def buy(self, portfolio, quantity, price, kind="buy", day="2026-10-02"):
        response = self.client.post(
            f"/api/portfolios/{portfolio}/transactions",
            json={
                "card_id": self.card,
                "type": kind,
                "trade_date": day,
                "quantity": quantity,
                "price": price,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_sums_open_positions_and_weights_the_average_price(self):
        self.buy(self.portfolios[0], 10, 10)
        self.buy(self.portfolios[1], 30, 11)
        position = self.client.get(f"/api/cards/{self.card}/position").json()
        self.assertTrue(position["held"])
        total = position["total"]
        self.assertEqual(total["quantity"], 40)
        self.assertAlmostEqual(total["cost_basis"], 430)
        self.assertAlmostEqual(total["market_value"], 480)
        self.assertAlmostEqual(total["unrealized_pnl"], 50)
        self.assertAlmostEqual(total["avg_price"], 10.75)
        self.assertEqual(len(position["portfolios"]), 2)

    def test_a_closed_position_keeps_the_realized_result(self):
        self.buy(self.portfolios[0], 10, 10)
        self.buy(self.portfolios[0], 10, 12, kind="sell", day="2026-10-10")
        position = self.client.get(f"/api/cards/{self.card}/position").json()
        self.assertFalse(position["held"])
        self.assertTrue(position["traded"])
        self.assertGreater(position["total"]["realized_pnl"], 0)
        self.assertEqual(position["portfolios"][0]["open"], False)

    def test_no_trades_means_no_position(self):
        position = self.client.get(f"/api/cards/{self.card}/position").json()
        self.assertEqual((position["held"], position["traded"]), (False, False))
