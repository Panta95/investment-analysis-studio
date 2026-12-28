"""Fonti dei prezzi di una scheda e prezzi scritti a mano (linguetta Prezzi)."""

from datetime import date, timedelta

from _api_support import ApiTestCase
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card


def _prices(provider: str, symbol: str, start: date, closes: list[float]) -> None:
    upsert_prices(
        provider,
        symbol,
        [
            {
                "trade_date": (start + timedelta(days=i)).isoformat(),
                "close": close,
                "adj_close": close,
                "fetched_at": "2026-01-01T00:00:00Z",
            }
            for i, close in enumerate(closes)
        ],
    )


class CardPriceSourcesTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.stock = insert_instrument_card(
            {
                "primary_identifier": "SRCS.MI",
                "primary_identifier_type": "ticker",
                "instrument_type": "stock",
                "yahoo_symbol": "SRCS.MI",
                "name": "Azione con fonti",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )["id"]
        self.bond = insert_instrument_card(
            {
                "primary_identifier": "IT0005544082",
                "primary_identifier_type": "isin",
                "isin": "IT0005544082",
                "instrument_type": "bond",
                "name": "BTP di prova",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )["id"]

    def sources(self, card_id: str) -> dict:
        response = self.client.get(f"/api/cards/{card_id}/prices/sources")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_lists_the_source_in_use_and_skips_empty_routes(self):
        _prices("yahoo", "SRCS.MI", date(2026, 1, 1), [10.0, 10.5, 11.0])
        payload = self.sources(self.stock)
        self.assertEqual(payload["in_use"], "yahoo")
        [yahoo] = payload["sources"]
        self.assertEqual(yahoo["symbol"], "SRCS.MI")
        self.assertEqual(yahoo["row_count"], 3)
        self.assertEqual(yahoo["min_date"], "2026-01-01")
        self.assertEqual(yahoo["max_date"], "2026-01-03")
        self.assertTrue(yahoo["in_use"])
        self.assertTrue(yahoo["primary"])
        self.assertEqual(yahoo["excluded_count"], 0)

    def test_the_download_source_is_listed_even_when_empty(self):
        payload = self.sources(self.bond)
        self.assertIsNone(payload["in_use"])
        self.assertEqual(
            [(s["provider"], s["row_count"], s["in_use"]) for s in payload["sources"]],
            [("borsaitaliana", 0, False)],
        )

    def test_manual_prices_are_a_fallback_and_can_be_deleted(self):
        _prices("borsaitaliana", "IT0005544082", date(2026, 1, 5), [101.0, 101.2])
        for day, price in (("2026-01-02", 100.5), ("2026-01-03", 100.7)):
            response = self.client.post(
                f"/api/cards/{self.bond}/prices/manual",
                json={"trade_date": day, "price": price},
            )
            self.assertEqual(response.status_code, 200, response.text)
        payload = self.sources(self.bond)
        roles = {
            s["provider"]: (s["row_count"], s["in_use"]) for s in payload["sources"]
        }
        self.assertEqual(roles, {"borsaitaliana": (2, True), "manual": (2, False)})

        deleted = self.client.delete(f"/api/cards/{self.bond}/prices/manual/2026-01-02")
        self.assertEqual(deleted.status_code, 204, deleted.text)
        series = self.client.get(
            f"/api/cards/{self.bond}/prices/series?provider=manual"
        ).json()
        self.assertEqual([p["trade_date"] for p in series["points"]], ["2026-01-03"])

        missing = self.client.delete(f"/api/cards/{self.bond}/prices/manual/2026-01-02")
        self.assertEqual(missing.status_code, 404)

    def test_a_manual_price_keeps_its_note_until_deleted(self):
        url = f"/api/cards/{self.bond}/prices/manual"
        saved = self.client.post(
            url,
            json={
                "trade_date": "2026-01-02",
                "price": 99.5,
                "note": "  dalla   contabile ",
            },
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["note"], "dalla contabile")
        self.client.post(url, json={"trade_date": "2026-01-03", "price": 99.6})
        series = self.client.get(
            f"/api/cards/{self.bond}/prices/series?provider=manual"
        ).json()
        self.assertEqual(
            [(p["trade_date"], p["note"]) for p in series["points"]],
            [("2026-01-02", "dalla contabile"), ("2026-01-03", None)],
        )
        # Lo stesso giorno di nuovo, senza nota: la nota va via con il prezzo vecchio.
        self.client.post(
            url, json={"trade_date": "2026-01-02", "price": 99.4, "note": ""}
        )
        series = self.client.get(
            f"/api/cards/{self.bond}/prices/series?provider=manual"
        ).json()
        self.assertIsNone(series["points"][0]["note"])
        self.client.post(
            url, json={"trade_date": "2026-01-03", "price": 99.6, "note": "MOT"}
        )
        self.client.delete(f"{url}/2026-01-03")
        self.client.post(url, json={"trade_date": "2026-01-03", "price": 99.7})
        series = self.client.get(
            f"/api/cards/{self.bond}/prices/series?provider=manual"
        ).json()
        self.assertIsNone(series["points"][1]["note"])
        too_long = self.client.post(
            url, json={"trade_date": "2026-01-04", "price": 99.5, "note": "x" * 201}
        )
        self.assertEqual(too_long.status_code, 422)

    def test_borsa_italiana_prices_can_be_excluded_and_restored(self):
        _prices(
            "borsaitaliana", "IT0005544082", date(2026, 1, 5), [101.0, 130.0, 101.2]
        )
        url = f"/api/cards/{self.bond}/prices/exclusions"
        response = self.client.post(
            url, json={"provider": "borsaitaliana", "trade_date": "2026-01-06"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.sources(self.bond)["sources"][0]["excluded_count"], 1)
        restored = self.client.delete(f"{url}/borsaitaliana/2026-01-06")
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(self.sources(self.bond)["sources"][0]["excluded_count"], 0)
