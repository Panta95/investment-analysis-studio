"""Prossimi addebiti di un conto: imposte da addebitare e bollo stimato."""

from __future__ import annotations

import json
import unittest
from datetime import date

import _temp
from _api_support import ApiTestCase, HistoryApi
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.db.users import insert_user
from app.schemas.accounts import (
    AccountCreateRequest,
    AccountUpdateRequest,
    MovementCreateRequest,
)
from app.services.accounts import AccountService
from app.services.upcoming_charges import (
    expected_debit,
    period_bounds,
    upcoming_charges,
)


class PeriodTests(unittest.TestCase):
    def test_periods_and_expected_debit(self):
        self.assertEqual(
            period_bounds(date(2026, 8, 26), "quarterly"),
            (date(2026, 7, 1), date(2026, 9, 30)),
        )
        self.assertEqual(
            period_bounds(date(2026, 12, 1), "semiannual"),
            (date(2026, 7, 1), date(2026, 12, 31)),
        )
        self.assertEqual(
            period_bounds(date(2026, 2, 1), "annual"),
            (date(2026, 1, 1), date(2026, 12, 31)),
        )
        # Il 7/10/2026 è un mercoledì; il 7/3/2026 un sabato: si va al lunedì.
        self.assertEqual(expected_debit(date(2026, 9, 30)), date(2026, 10, 7))
        self.assertEqual(expected_debit(date(2026, 2, 28)), date(2026, 3, 9))


class UpcomingChargesTests(_temp.IsolatedDataTestCase):
    temp_name = "upcoming_charges"

    def setUp(self) -> None:
        super().setUp()
        self.user_id = str(
            insert_user(username="u", password_hash="x", role="admin")["id"]
        )
        self.accounts = AccountService()
        self.account = self.accounts.create(
            self.user_id, AccountCreateRequest(name="Broker", opening_balance=300)
        ).id

    def wallet(self, settlements, automatic=True):
        with get_connection() as c:
            c.execute(
                "INSERT INTO tax_wallets(id,user_id,name,revision,values_json,created_at,updated_at,automatic)"
                " VALUES('w',?,'Broker',1,?,'2026-01-01','2026-01-01',?)",
                (
                    self.user_id,
                    json.dumps({"account_id": self.account}),
                    int(automatic),
                ),
            )
            for i, values in enumerate(settlements):
                c.execute(
                    "INSERT INTO tax_settlements(id,wallet_id,values_json) VALUES(?,?,?)",
                    (
                        f"s{i}",
                        "w",
                        json.dumps(
                            {"account_id": self.account, "inline": False, **values}
                        ),
                    ),
                )

    def test_off_by_default_shows_only_pending_taxes(self):
        self.wallet(
            [
                {
                    "status": "pending",
                    "kind": "diverse",
                    "period": "2026-12",
                    "payment_date": "2027-01-29",
                    "amount": 89.84,
                },
                {
                    "status": "booked",
                    "kind": "diverse",
                    "period": "2026-10",
                    "payment_date": "2026-11-30",
                    "amount": 10,
                },
                {
                    "status": "pending",
                    "kind": "capital",
                    "period": "2026-12",
                    "payment_date": "2026-12-03",
                    "amount": 0,
                    "inline": True,
                },
            ]
        )
        result = upcoming_charges(self.user_id, self.account, today=date(2026, 12, 15))
        self.assertTrue(result.automatic_tax)
        self.assertIsNone(result.stamp_duty)
        self.assertEqual(
            [(c.label, c.date, c.amount) for c in result.charges],
            [("Imposta sulle plusvalenze di 12/2026", "2027-01-29", 89.84)],
        )
        self.assertIsNone(result.shortfall)

    def test_stamp_duty_estimate_previous_period_and_shortfall(self):
        self.accounts.update(
            self.user_id,
            self.account,
            AccountUpdateRequest(stamp_duty_period="quarterly", stamp_duty_fixed=34.2),
        )
        # Primi giorni del trimestre, bollo del trimestre prima non ancora arrivato.
        result = upcoming_charges(
            self.user_id,
            self.account,
            securities_value=1_000_000,
            today=date(2026, 10, 2),
        )
        current, previous = result.stamp_duty, result.previous_stamp_duty
        self.assertEqual(
            (current.start, current.end, current.days), ("2026-10-01", "2026-12-31", 92)
        )
        # 1.000.000 × 0,2% × 92/365 = 504,11; 34,20 × 92/365 = 8,62.
        self.assertEqual(
            (current.securities_amount, current.fixed_amount), (504.11, 8.62)
        )
        self.assertEqual(current.amount, 512.73)
        self.assertEqual(previous.expected_date, "2026-10-07")
        self.assertEqual(
            [c.label for c in result.charges],
            ["Bollo del trimestre chiuso", "Bollo del trimestre in corso"],
        )
        self.assertEqual(result.shortfall.date, "2026-10-07")
        self.assertEqual(result.shortfall.amount, round(previous.amount - 300, 2))
        # Il bollo registrato chiude il periodo prima.
        self.accounts.create_movement(
            self.user_id,
            self.account,
            MovementCreateRequest(
                movement_date="2026-10-07",
                amount=-512.73,
                category="imposte",
                description="Imposta bollo",
            ),
        )
        later = upcoming_charges(
            self.user_id,
            self.account,
            securities_value=1_000_000,
            today=date(2026, 10, 8),
        )
        self.assertIsNone(later.previous_stamp_duty)
        self.assertEqual(len(later.charges), 1)


class UpcomingChargesRouteTests(HistoryApi, ApiTestCase):
    def test_route_values_linked_portfolios_only_when_enabled(self):
        self.setup_and_login()
        account, portfolio = self.create_real_portfolio(opening_balance=100000)
        card = insert_instrument_card(
            {
                "primary_identifier": "IE0000000017",
                "primary_identifier_type": "isin",
                "isin": "IE0000000017",
                "instrument_type": "etf",
                "currency": "EUR",
                "name": "ETF anonimo",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )["id"]
        response = self.client.post(
            f"/api/portfolios/{portfolio}/transactions",
            json={
                "card_id": card,
                "type": "buy",
                "trade_date": "2026-01-05",
                "quantity": 100,
                "price": 500,
            },
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        response = self.client.post(
            f"/api/cards/{card}/prices/manual",
            json={"trade_date": "2026-01-05", "price": 500},
        )
        self.assertEqual(response.status_code, 200, response.text)
        off = self.get(f"/accounts/{account}/upcoming-charges")
        self.assertIsNone(off["stamp_duty"])
        self.assertEqual(off["charges"], [])
        response = self.client.patch(
            f"/api/accounts/{account}",
            json={"stamp_duty_period": "quarterly", "stamp_duty_fixed": 34.2},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["stamp_duty_period"], "quarterly")
        on = self.get(f"/accounts/{account}/upcoming-charges")
        self.assertEqual(on["stamp_duty"]["securities_value"], 50000)
        self.assertGreater(on["stamp_duty"]["amount"], 0)
        self.assertEqual(on["balance"], 50000)


if __name__ == "__main__":
    unittest.main()
