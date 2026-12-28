"""Strumenti senza ISIN e prezzi calcolati da un rendimento fisso (polizze)."""

from __future__ import annotations

import unittest
from datetime import date, timedelta

from _api_support import ApiTestCase
from app.db.cache import get_price_points
from app.services.fixed_yield import fixed_yield_rows
from app.services.price_routing import read_routes, write_route, yahoo_symbol_for_card


def card(**fields):
    return {
        "id": "polizza",
        "primary_identifier": "Polizza di prova",
        "primary_identifier_type": "name",
        "instrument_type": "fund",
        "issue_date": "2023-03-10",
        "issue_price": 1.0,
        "fixed_yield": 2.5,
        **fields,
    }


def price_on(rows, day):
    return next(r["close"] for r in rows if r["trade_date"] == day)


class FixedYieldRowsTests(unittest.TestCase):
    def test_the_value_steps_up_at_each_anniversary_and_stays_flat_between(self):
        rows = fixed_yield_rows(card(), date(2025, 6, 30))
        self.assertEqual(rows[0], {**rows[0], "trade_date": "2023-03-10", "close": 1})
        self.assertEqual(price_on(rows, "2024-03-08"), 1)
        # Il primo anniversario cade di domenica: si vede il lunedi'.
        self.assertEqual(price_on(rows, "2024-03-11"), 1.025)
        self.assertEqual(price_on(rows, "2025-03-07"), 1.025)
        self.assertEqual(price_on(rows, "2025-03-10"), 1.050625)
        # 50.000 quote a 1,050625: il valore che mostra la compagnia.
        self.assertEqual(round(50000 * rows[-1]["close"], 2), 52531.25)
        self.assertEqual(rows[-1]["trade_date"], "2025-06-30")
        # Solo giorni feriali: lo storico vuole un prezzo almeno ogni settimana.
        self.assertTrue(
            all(date.fromisoformat(r["trade_date"]).weekday() < 5 for r in rows[1:])
        )

    def test_a_weekend_start_is_kept_and_maturity_stops_the_series(self):
        # 2023-09-23 era sabato: il primo prezzo c'e' lo stesso.
        rows = fixed_yield_rows(
            card(
                issue_date="2023-09-23",
                maturity_date="2025-09-23",
                issue_price=10,
                fixed_yield=3,
            ),
            date(2026, 1, 1),
        )
        self.assertEqual(price_on(rows, "2023-09-23"), 10)
        self.assertEqual(price_on(rows, "2024-09-20"), 10)
        self.assertEqual(price_on(rows, "2024-09-23"), 10.3)
        self.assertEqual(rows[-1]["trade_date"], "2025-09-23")
        self.assertEqual(rows[-1]["close"], 10.609)

    def test_a_leap_day_start_steps_on_february_28(self):
        rows = fixed_yield_rows(card(issue_date="2024-02-29"), date(2025, 3, 3))
        self.assertEqual(price_on(rows, "2025-02-27"), 1)
        self.assertEqual(price_on(rows, "2025-02-28"), 1.025)

    def test_routes_without_isin_never_ask_a_provider(self):
        unlisted = card(fixed_yield=None)
        self.assertIsNone(yahoo_symbol_for_card(unlisted))
        self.assertIsNone(write_route("polizza", unlisted))
        self.assertEqual(
            [(r.provider, r.symbol) for r in read_routes("polizza", unlisted)],
            [("manual", "polizza")],
        )
        computed = write_route("polizza", card())
        self.assertEqual((computed.provider, computed.symbol), ("computed", "polizza"))
        self.assertEqual(read_routes("polizza", card())[0], computed)


class UnlistedCardApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        today = date.today()
        # Decorrenza due anni e un mese fa: due rivalutazioni gia' consolidate.
        self.start = today.replace(year=today.year - 2) - timedelta(days=31)

    def create(self, **fields):
        payload = {
            "primary_identifier": "Polizza di prova",
            "primary_identifier_type": "name",
            "instrument_type": "fund",
            "name": "Polizza di prova",
            "currency": "EUR",
            "default_category": "bonds",
            "issue_date": self.start.isoformat(),
            "issue_price": 1,
            "fixed_yield": 2.5,
            **fields,
        }
        return self.client.post("/api/cards", json=payload)

    def test_a_policy_is_created_by_name_with_its_computed_prices(self):
        response = self.create()
        self.assertEqual(response.status_code, 200, response.text)
        created = response.json()
        self.assertEqual(created["primary_identifier_type"], "name")
        self.assertIsNone(created["isin"])
        self.assertIsNone(created["yahoo_symbol"])
        self.assertEqual(created["holdings_download_policy"], "not_applicable")
        self.assertEqual(created["status"], "active")
        sources = self.get(f"/cards/{created['id']}/prices/sources")
        self.assertEqual(sources["in_use"], "computed")
        rows = get_price_points(
            "computed", created["id"], date(1900, 1, 1), date.today()
        )
        self.assertAlmostEqual(rows[-1]["close"], 1.050625)

        # Il pulsante dei prezzi ricalcola, non chiama nessuna fonte.
        refresh = self.refresh_card_prices(created["id"])
        self.assertEqual(refresh.status_code, 200, refresh.text)
        self.assertEqual(refresh.json()["provider"], "computed")

        _, portfolio = self.create_real_portfolio(opening_balance=60000)
        bought = self.client.post(
            f"/api/portfolios/{portfolio}/transactions",
            json={
                "card_id": created["id"],
                "type": "buy",
                "trade_date": self.start.isoformat(),
                "quantity": 50000,
                "price": 1,
                "fees": 10,
            },
        )
        self.assertEqual(bought.status_code, 200, bought.text)
        self.assertAlmostEqual(bought.json()["amount_eur"], -50010)
        position = self.get(f"/cards/{created['id']}/position")
        self.assertAlmostEqual(position["total"]["market_value"], 52531.25, places=2)
        performance = self.get(f"/portfolios/{portfolio}/performance")
        held = next(
            p for p in performance["positions"] if p["card_id"] == created["id"]
        )
        self.assertAlmostEqual(held["market_value"], 52531.25, places=2)
        history = self.get(
            f"/portfolios/{portfolio}/history", start=self.start.isoformat()
        )
        # Lo storico non ha buchi: un prezzo ogni giorno feriale.
        self.assertTrue(history["value_complete"])
        self.assertEqual(history["warnings"], [])
        self.assertAlmostEqual(history["points"][-1]["value_eur"], 52531.25, places=2)

    def test_changing_the_rate_rewrites_the_series_and_removing_it_clears_it(self):
        created = self.create().json()
        url = f"/api/cards/{created['id']}"
        self.assertEqual(
            self.client.patch(url, json={"fixed_yield": 2}).status_code, 200
        )
        rows = get_price_points("computed", created["id"], self.start, date.today())
        self.assertAlmostEqual(rows[-1]["close"], 1.0404)
        self.assertEqual(
            self.client.patch(url, json={"fixed_yield": None}).status_code, 200
        )
        self.assertEqual(
            get_price_points("computed", created["id"], self.start, date.today()), []
        )
        # Senza tasso e senza ISIN non c'e' niente da scaricare: lo dice.
        refresh = self.refresh_card_prices(created["id"]).json()
        self.assertEqual(refresh["results"][0]["status"], "skipped")
        bad = self.client.patch(url, json={"fixed_yield": 3, "issue_date": None})
        self.assertEqual(bad.status_code, 400, bad.text)

    def test_refusals(self):
        self.assertEqual(self.create(issue_date=None).status_code, 400)
        self.assertEqual(self.create(instrument_type="etf").status_code, 400)
        self.assertEqual(self.create(isin="IE00B4L5Y983").status_code, 400)
        self.assertEqual(self.create().status_code, 200)
        duplicate = self.create(name="polizza di prova", primary_identifier="x")
        self.assertEqual(duplicate.status_code, 409, duplicate.text)


if __name__ == "__main__":
    unittest.main()
