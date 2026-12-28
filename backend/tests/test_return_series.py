"""Quale serie misura un rendimento, e un ETF con lo storico solo su Yahoo.

Il Confronto mandava ogni ETF come morningstar:ISIN e cercava solo li': con lo
storico su Yahoo la voce non entrava. Con la scheda la serie si cerca fra le
fonti della scheda, con la regola di return_series: la piu' lunga fra quelle
aggiornate.
"""

from __future__ import annotations

from datetime import date, timedelta

from _api_support import ApiTestCase
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.services.return_series import total_return_route, total_return_routes

ISIN = "IE00B4L5Y983"


def _days(end: date, count: int) -> list[str]:
    return [(end - timedelta(days=count - 1 - i)).isoformat() for i in range(count)]


def _series(provider: str, symbol: str, days: list[str], start: float = 100.0) -> None:
    upsert_prices(
        provider,
        symbol,
        [
            {
                "trade_date": day,
                "close": start + i,
                "adj_close": start + i,
                "fetched_at": f"{day}T20:00:00Z",
            }
            for i, day in enumerate(days)
        ],
        instrument_type="etf",
    )


class _CardWithSources(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.end = date.today() - timedelta(days=1)
        self.card = insert_instrument_card(
            {
                "primary_identifier": ISIN,
                "primary_identifier_type": "isin",
                "instrument_type": "etf",
                "isin": ISIN,
                "name": "World",
                "currency": "EUR",
                "yahoo_symbol": "SWDA.MI",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )

    def route(self, start=date(1900, 1, 1)):
        chosen = total_return_route(self.card["id"], self.card, start, self.end)
        return (chosen.provider, chosen.symbol) if chosen else None


class ReturnSeriesTests(_CardWithSources):
    def test_the_longest_current_series_wins(self):
        _series("morningstar", ISIN, _days(self.end, 200))
        _series("yahoo", "SWDA.MI", _days(self.end, 900))
        self.assertEqual(self.route(), ("yahoo", "SWDA.MI"))
        # In una finestra che entrambe coprono decide la priorita'.
        self.assertEqual(
            self.route(self.end - timedelta(days=30)), ("morningstar", ISIN)
        )

    def test_a_stale_series_is_not_chosen_for_its_length(self):
        _series("morningstar", ISIN, _days(self.end, 200))
        _series("yahoo", "SWDA.MI", _days(self.end - timedelta(days=60), 900))
        self.assertEqual(self.route(), ("morningstar", ISIN))
        ordered = total_return_routes(
            self.card["id"], self.card, date(1900, 1, 1), self.end
        )
        self.assertEqual([r.provider for r in ordered][:2], ["morningstar", "yahoo"])

    def test_a_yahoo_only_etf_enters_the_comparison_through_its_card(self):
        _series("yahoo", "SWDA.MI", _days(self.end, 120))
        instrument = {"provider": "morningstar", "symbol": ISIN}
        request = {
            "start_date": (self.end - timedelta(days=90)).isoformat(),
            "end_date": self.end.isoformat(),
        }
        # Senza scheda la coppia morningstar:ISIN non ha prezzi.
        failed = self.client.post(
            "/api/analysis/compare", json={**request, "instruments": [instrument]}
        )
        self.assertEqual(failed.status_code, 400, failed.text)
        result = self.post(
            "/analysis/compare",
            {**request, "instruments": [{**instrument, "card_id": self.card["id"]}]},
        )
        summary = result["instruments"][0]
        self.assertEqual(summary["symbol"], ISIN)
        self.assertEqual(summary["provider"], "morningstar")
        self.assertEqual(summary["source_provider"], "yahoo")
        self.assertEqual(summary["currency"], "EUR")

        start = self.post(
            "/instruments/max-start",
            {
                "end_date": self.end.isoformat(),
                "instruments": [{**instrument, "card_id": self.card["id"]}],
            },
        )
        self.assertEqual(start["start_date"], _days(self.end, 120)[0])

        coverage = self.client.get(
            "/api/instruments/prices/coverage",
            params={
                "provider": "morningstar",
                "symbol": ISIN,
                "card_id": self.card["id"],
            },
        ).json()
        self.assertEqual((coverage["provider"], coverage["row_count"]), ("yahoo", 120))

    def test_price_sources_say_which_series_the_analyses_use(self):
        _series("morningstar", ISIN, _days(self.end, 30))
        _series("yahoo", "SWDA.MI", _days(self.end, 300))
        sources = self.client.get(f"/api/cards/{self.card['id']}/prices/sources").json()
        by_provider = {item["provider"]: item for item in sources["sources"]}
        self.assertTrue(by_provider["yahoo"]["analysis"])
        self.assertFalse(by_provider["morningstar"]["analysis"])


class CardMarketSourceTests(_CardWithSources):
    """La Panoramica della scheda dice la fonte che valorizza, e misura su quella."""

    def test_card_market_uses_the_source_of_the_price(self):
        # Morningstar fermo a due giorni fa, Yahoo a ieri: vale Yahoo.
        _series("morningstar", ISIN, _days(self.end - timedelta(days=1), 40), start=500)
        _series("yahoo", "SWDA.MI", _days(self.end, 40))
        market = self.client.get(f"/api/cards/{self.card['id']}/market").json()
        self.assertEqual(market["source"], "yahoo")
        self.assertEqual(market["kind"], "close")
        self.assertEqual(market["price"], 139)
        # La variazione del giorno confronta due chiusure Yahoo, non il NAV.
        self.assertAlmostEqual(market["day_change_pct"], (139 / 138 - 1) * 100)
        self.assertNotIn("anchor", market)
        sources = self.client.get(f"/api/cards/{self.card['id']}/prices/sources").json()
        self.assertEqual(sources["in_use"], "yahoo")
