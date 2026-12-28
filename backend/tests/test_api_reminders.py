"""Confine HTTP dei promemoria: il pallino conta cio' che le pagine gia' dicono.

Il servizio non calcola niente di suo -- interroga cedole, interessi e prezzi
con gli stessi servizi delle pagine -- quindi qui si verifica l'aggregazione:
le voci giuste, il conteggio giusto, l'ordine giusto, e nessun dato altrui.
"""

from __future__ import annotations

import datetime as dt
import unittest

from _api_support import ApiTestCase
from _data_support import etf_card
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_holding_snapshot


class ReminderApiTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.setup_and_login()

        self.account_id, self.portfolio_id = self.create_real_portfolio("Conto banca")

    def _buy(self, card_id: str, trade_date: str, quantity: float = 10) -> None:
        response = self.client.post(
            f"/api/portfolios/{self.portfolio_id}/transactions",
            json={
                "card_id": card_id,
                "type": "buy",
                "trade_date": trade_date,
                "quantity": quantity,
                "price": 100,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)

    def _price(self, isin: str, day: str) -> None:
        upsert_prices(
            "morningstar",
            isin,
            [
                {
                    "trade_date": day,
                    "close": 100.0,
                    "adj_close": 100.0,
                    "fetched_at": f"{day}T00:00:00Z",
                }
            ],
        )

    def _snapshot(self, card_id: str, as_of: str) -> None:
        insert_holding_snapshot(
            card_id=card_id,
            snapshot={
                "content_hash": f"hash-{as_of}",
                "source_type": "morningstar",
                "as_of": as_of,
                "fetched_at": f"{as_of}T10:00:00+00:00",
                "rows_count": 2,
                "weight_sum": 100.0,
                "status": "ok",
                "diagnostics": {},
                "raw_metadata": {},
            },
            rows=[
                {"position": 0, "name": "Titolo A", "weight_pct": 60.0},
                {"position": 1, "name": "Titolo B", "weight_pct": 40.0},
            ],
            set_as_selected=True,
        )

    def _reminders(self) -> dict:
        response = self.client.get("/api/reminders")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_nothing_to_do_is_an_empty_list(self) -> None:
        # Posizione con prezzo fresco: nessun promemoria da inventare.
        card = etf_card("IE00B4L5Y983", "iShares Core MSCI World")
        self._buy(card, "2026-01-05")
        self._price("IE00B4L5Y983", dt.date.today().isoformat())

        payload = self._reminders()
        self.assertEqual(payload["results"], [])
        self.assertEqual(payload["total"], 0)

    def test_coupons_and_stale_prices_are_counted_in_order(self) -> None:
        # Un'obbligazione comprata due anni fa: almeno una cedola e' maturata.
        bond = etf_card(
            "IT0005445306",
            "BTP 2030",
            instrument_type="bond",
            coupon_rate=4.0,
            coupon_frequency="annual",
            maturity_date="2030-06-30",
        )
        two_years_ago = (dt.date.today() - dt.timedelta(days=730)).isoformat()
        self._buy(bond, two_years_ago, quantity=1000)

        # E un ETF il cui prezzo piu' recente e' vecchio un mese.
        card = etf_card("IE00B4L5Y983", "iShares Core MSCI World")
        self._buy(card, two_years_ago)
        month_old = (dt.date.today() - dt.timedelta(days=30)).isoformat()
        self._price("IE00B4L5Y983", month_old)

        payload = self._reminders()
        kinds = [item["kind"] for item in payload["results"]]
        self.assertIn("coupon", kinds)
        self.assertIn("stale_prices", kinds)
        # Prima le azioni da registrare, poi gli aggiornamenti da fare.
        self.assertLess(kinds.index("coupon"), kinds.index("stale_prices"))

        by_kind = {item["kind"]: item for item in payload["results"]}
        self.assertGreaterEqual(by_kind["coupon"]["count"], 1)
        self.assertEqual(by_kind["coupon"]["portfolio_id"], self.portfolio_id)
        self.assertIn("cedol", by_kind["coupon"]["message"])
        self.assertEqual(by_kind["stale_prices"]["count"], 1)
        self.assertIn("Prezzi fermi", by_kind["stale_prices"]["message"])
        # Il pallino conta le cose da fare, non le voci dell'elenco.
        self.assertEqual(
            payload["total"],
            sum(item["count"] for item in payload["results"]),
        )

    def test_a_composition_frozen_for_months_is_a_reminder(self) -> None:
        """L'altro dato che invecchia: il prezzo fermo si vede nel controvalore,
        la composizione ferma no -- le distribuzioni continuano a disegnare una
        torta che sembra di oggi."""
        card = etf_card("IE00B4L5Y983", "iShares Core MSCI World")
        self._buy(card, "2026-01-05")
        self._price("IE00B4L5Y983", dt.date.today().isoformat())
        self._snapshot(card, (dt.date.today() - dt.timedelta(days=240)).isoformat())

        payload = self._reminders()
        by_kind = {item["kind"]: item for item in payload["results"]}
        self.assertIn("stale_holdings", by_kind)
        self.assertEqual(by_kind["stale_holdings"]["count"], 1)
        self.assertIn("composizione ferma", by_kind["stale_holdings"]["message"])
        self.assertEqual(by_kind["stale_holdings"]["portfolio_id"], self.portfolio_id)
        # I prezzi sono freschi: il promemoria e' solo l'altro.
        self.assertNotIn("stale_prices", by_kind)

    def test_a_composition_of_last_month_is_not_a_reminder(self) -> None:
        """Le fonti pubblicano in ritardo: un avviso a ogni ciclo mensile
        sarebbe rumore, e coprirebbe quello che conta."""
        card = etf_card("IE00B4L5Y983", "iShares Core MSCI World")
        self._buy(card, "2026-01-05")
        self._price("IE00B4L5Y983", dt.date.today().isoformat())
        self._snapshot(card, (dt.date.today() - dt.timedelta(days=40)).isoformat())

        self.assertEqual(self._reminders()["results"], [])

    def test_matured_interest_is_a_reminder(self) -> None:
        response = self.client.patch(
            f"/api/accounts/{self.account_id}",
            json={
                "interest_rate": 2.0,
                "interest_frequency": "quarterly",
                "interest_start_date": "2026-01-01",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)

        payload = self._reminders()
        by_kind = {item["kind"]: item for item in payload["results"]}
        self.assertIn("interest", by_kind)
        self.assertGreaterEqual(by_kind["interest"]["count"], 1)
        self.assertEqual(by_kind["interest"]["account_id"], self.account_id)
        self.assertIn("interessi", by_kind["interest"]["message"])

    def test_reminders_are_per_user(self) -> None:
        bond = etf_card(
            "IT0005445306",
            "BTP 2030",
            instrument_type="bond",
            coupon_rate=4.0,
            coupon_frequency="annual",
            maturity_date="2030-06-30",
        )
        self._buy(bond, "2024-07-01", quantity=1000)
        self.assertGreater(self._reminders()["total"], 0)

        self.switch_to_new_user()

        self.assertEqual(self._reminders()["total"], 0)


if __name__ == "__main__":
    unittest.main()
