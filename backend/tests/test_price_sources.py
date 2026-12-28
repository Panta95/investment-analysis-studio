"""Which price values a position: market date of quotes and stale primary sources."""

from datetime import date, datetime, timedelta

from _api_support import ApiTestCase
from app.db.cache import upsert_current_quote, upsert_prices
from app.db.instrument_cards import insert_instrument_card


def ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


class PriceSourceTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        account = self.post("/accounts", {"name": "Conto", "opening_balance": 50000})
        self.portfolio = self.post(
            "/portfolios",
            {"name": "Reale", "kind": "real", "account_id": account["id"]},
        )["id"]

    def card(self, isin, symbol):
        return insert_instrument_card(
            {
                "primary_identifier": isin,
                "primary_identifier_type": "isin",
                "instrument_type": "etf",
                "isin": isin,
                "name": symbol,
                "currency": "EUR",
                "yahoo_symbol": symbol,
                "morningstar_item_range": 0,
                "status": "active",
            }
        )

    def closes(self, provider, symbol, *points):
        upsert_prices(
            provider,
            symbol,
            [
                {
                    "trade_date": day,
                    "close": price,
                    "adj_close": price,
                    "fetched_at": f"{day}T20:00:00Z",
                }
                for day, price in points
            ],
            instrument_type="etf",
        )

    def buy(self, card, day):
        self.post(
            f"/portfolios/{self.portfolio}/transactions",
            {
                "card_id": card["id"],
                "type": "buy",
                "trade_date": day,
                "quantity": 10,
                "price": 20,
            },
        )

    def positions(self):
        performance = self.get(f"/portfolios/{self.portfolio}/performance")
        return {p["card_id"]: p for p in performance["positions"]}

    def test_quote_read_today_keeps_its_market_date(self):
        stale = self.card("IE00B4L5Y983", "STALE.MI")
        twin = self.card("IE00B4L5YC18", "TWIN.MI")
        live = self.card("IE00B5BMR087", "LIVE.MI")
        start = ago(400)
        self.closes("yahoo", "STALE.MI", (start, 20), (ago(200), 20))
        self.closes("yahoo", "TWIN.MI", (start, 20), (ago(200), 20))
        self.closes("yahoo", "LIVE.MI", (start, 20), (ago(1), 21))
        now = datetime.now().astimezone()
        market = (now - timedelta(days=200)).replace(hour=15, minute=30)
        upsert_current_quote(
            "yahoo",
            "STALE.MI",
            {
                "price": 20,
                "currency": "EUR",
                "quoted_at": market.isoformat(),
                "fetched_at": now.isoformat(),
            },
        )
        upsert_current_quote(
            "yahoo",
            "LIVE.MI",
            {
                "price": 22,
                "currency": "EUR",
                "quoted_at": now.isoformat(),
                "fetched_at": now.isoformat(),
            },
        )
        for card in (stale, twin, live):
            self.buy(card, start)
        positions = self.positions()
        quoted = positions[stale["id"]]
        self.assertEqual(quoted["price_date"], market.astimezone().date().isoformat())
        self.assertFalse(quoted["price_is_live"])
        # The same suspicion as the twin without a quote: it stopped trading.
        self.assertIsNotNone(quoted["price_lag_days"])
        self.assertIsNotNone(positions[twin["id"]]["price_lag_days"])
        as_of = self.get(f"/portfolios/{self.portfolio}/performance")["prices_as_of"]
        self.assertEqual(as_of["lagging_count"], 2)
        self.assertEqual(
            {item["card_id"] for item in as_of["lagging"]}, {stale["id"], twin["id"]}
        )
        self.assertTrue(positions[live["id"]]["price_is_live"])
        self.assertEqual(positions[live["id"]]["last_price"], 22)

    def test_newer_manual_price_values_a_stale_provider_series(self):
        card = self.card("IE00B4L5Y983", "AUDIT.MI")
        start = ago(400)
        self.closes("yahoo", "AUDIT.MI", (start, 100), (ago(200), 100))
        self.closes("manual", card["id"], (ago(3), 50))
        self.buy(card, start)
        position = self.positions()[card["id"]]
        self.assertEqual((position["last_price"], position["price_date"]), (50, ago(3)))
        self.assertEqual(position["market_value"], 500)
        self.assertTrue(any("fonte principale" in w for w in position["warnings"]))
        history = self.get(f"/portfolios/{self.portfolio}/history")
        self.assertEqual(history["points"][-1]["value_eur"], 500)
        overview = self.get("/wealth/overview", include_accounts=False)
        self.assertEqual(overview["portfolios_total_value"], 500)

    def test_the_freshest_close_values_the_position(self):
        """Il NAV Morningstar di qualche giorno fa cede alla chiusura Yahoo di ieri."""
        card = self.card("IE00B4L5Y983", "AUDIT.MI")
        start = ago(400)
        self.closes("morningstar", card["isin"], (start, 100), (ago(5), 110))
        self.closes("yahoo", "AUDIT.MI", (start, 100), (ago(1), 111))
        self.buy(card, start)
        position = self.positions()[card["id"]]
        self.assertEqual(
            (position["last_price"], position["price_date"]), (111, ago(1))
        )
        self.assertEqual(
            (position["price_provider"], position["price_kind"]), ("yahoo", "close")
        )
        # Pochi giorni fra NAV e prezzo di borsa sono la norma, non una fonte ferma.
        self.assertIsNone(position["price_replaces"])
        self.assertFalse(any("fonte principale" in w for w in position["warnings"]))
        history = self.get(f"/portfolios/{self.portfolio}/history")
        points = {p["date"]: p["value_eur"] for p in history["points"]}
        # La curva resta su Morningstar finche' regge; l'ultimo punto e' il prezzo.
        self.assertEqual(points[ago(5)], 1100)
        self.assertEqual(history["points"][-1]["value_eur"], 1110)
        overview = self.get("/wealth/overview", include_accounts=False)
        self.assertEqual(overview["portfolios_total_value"], 1110)

    def test_on_the_same_day_the_primary_source_wins(self):
        card = self.card("IE00B4L5Y983", "AUDIT.MI")
        start = ago(400)
        self.closes("morningstar", card["isin"], (start, 100), (ago(1), 110))
        self.closes("yahoo", "AUDIT.MI", (start, 100), (ago(1), 111))
        self.buy(card, start)
        position = self.positions()[card["id"]]
        self.assertEqual(position["last_price"], 110)
        self.assertEqual(
            (position["price_provider"], position["price_kind"]),
            ("morningstar", "nav"),
        )

    def test_stale_primary_source_is_continued_by_the_fresher_one(self):
        card = self.card("IE00B4L5Y983", "AUDIT.MI")
        start = ago(400)
        self.closes("morningstar", card["isin"], (start, 100), (ago(90), 99))
        self.closes("yahoo", "AUDIT.MI", (start, 100), (ago(60), 105), (ago(1), 111))
        self.buy(card, start)
        position = self.positions()[card["id"]]
        self.assertEqual(
            (position["last_price"], position["price_date"]), (111, ago(1))
        )
        self.assertTrue(any("fonte principale" in w for w in position["warnings"]))
        self.assertEqual(
            position["price_replaces"],
            {"provider": "morningstar", "trade_date": ago(90)},
        )
        history = self.get(f"/portfolios/{self.portfolio}/history")
        points = {p["date"]: p["value_eur"] for p in history["points"]}
        # Morningstar until it stops, Yahoo only afterwards.
        self.assertEqual(points[ago(90)], 990)
        self.assertEqual(points[ago(60)], 1050)
        self.assertEqual(history["points"][-1]["value_eur"], 1110)


class PriceTimeTests(PriceSourceTests):
    """A che ora e' il prezzo che valorizza il portafoglio, e di che tipo."""

    def test_a_live_quote_carries_its_market_time_up_to_the_totals(self):
        live = self.card("IE00B4L5Y983", "LIVE.MI")
        closed = self.card("IE00B5BMR087", "CLOSE.MI")
        start = ago(30)
        self.closes("yahoo", "LIVE.MI", (start, 20), (ago(1), 21))
        self.closes("yahoo", "CLOSE.MI", (start, 20), (ago(3), 21))
        now = datetime.now().astimezone().replace(microsecond=0)
        # L'ora locale di adesso: un istante di ieri non sarebbe "in tempo reale".
        market = now.isoformat()
        upsert_current_quote(
            "yahoo",
            "LIVE.MI",
            {
                "price": 22,
                "currency": "EUR",
                "quoted_at": market,
                "fetched_at": now.isoformat(),
            },
        )
        self.buy(live, start)
        self.buy(closed, start)

        positions = self.positions()
        self.assertEqual(positions[live["id"]]["price_quoted_at"], market)
        self.assertIsNone(positions[live["id"]]["price_fetched_at"])
        self.assertEqual(
            (
                positions[live["id"]]["price_provider"],
                positions[live["id"]]["price_kind"],
            ),
            ("yahoo", "quote"),
        )
        # Per una quotazione l'ultimo controllo e' la sua lettura.
        self.assertEqual(positions[live["id"]]["price_checked_at"], now.isoformat())
        # Una chiusura ha solo la data.
        self.assertIsNone(positions[closed["id"]]["price_quoted_at"])
        self.assertEqual(positions[closed["id"]]["price_kind"], "close")

        for path in (f"/portfolios/{self.portfolio}/performance", "/wealth/overview"):
            as_of = self.get(path)["prices_as_of"]
            self.assertEqual(as_of["latest_date"], date.today().isoformat())
            self.assertEqual(as_of["oldest_date"], ago(3))
            self.assertEqual(as_of["latest_time"], market)
            self.assertFalse(as_of["latest_is_read_time"])
            self.assertEqual((as_of["live_count"], as_of["close_count"]), (1, 1))
            self.assertEqual(as_of["lagging_count"], 0)
            self.assertEqual(as_of["lagging"], [])
            self.assertEqual(as_of["fx_dates"], {})
            self.assertEqual(
                as_of["sources"],
                [
                    {
                        "provider": "yahoo",
                        "kind": "close",
                        "is_live": False,
                        "count": 1,
                    },
                    {"provider": "yahoo", "kind": "quote", "is_live": True, "count": 1},
                ],
            )

    def test_a_quote_without_market_time_says_when_it_was_read(self):
        card = self.card("IE00B4L5Y983", "READ.MI")
        self.closes("yahoo", "READ.MI", (ago(30), 20), (ago(1), 21))
        now = datetime.now().astimezone().replace(microsecond=0).isoformat()
        upsert_current_quote(
            "yahoo",
            "READ.MI",
            {"price": 22, "currency": "EUR", "quoted_at": None, "fetched_at": now},
        )
        self.buy(card, ago(30))

        position = self.positions()[card["id"]]
        self.assertTrue(position["price_is_live"])
        self.assertIsNone(position["price_quoted_at"])
        self.assertEqual(position["price_fetched_at"], now)
        as_of = self.get(f"/portfolios/{self.portfolio}/performance")["prices_as_of"]
        self.assertEqual(as_of["latest_time"], now)
        self.assertTrue(as_of["latest_is_read_time"])
