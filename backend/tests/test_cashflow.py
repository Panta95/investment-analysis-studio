from __future__ import annotations

import datetime as dt
import unittest

import _temp
from app.db.users import insert_user
from app.schemas.accounts import (
    AccountCreateRequest,
    MovementCreateRequest,
    TransferRequest,
)
from app.services.accounts import AccountService
from app.services.cashflow import CashflowService


class CashflowTestCase(_temp.IsolatedDataTestCase):
    temp_name = "cashflow"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.accounts = AccountService()
        self.service = CashflowService()

        self.account_id = self.accounts.create(
            self.user_id, AccountCreateRequest(name="Conto corrente", opening_balance=0)
        ).id

    def _movement(
        self,
        amount: float,
        category: str,
        day: dt.date = dt.date(2026, 3, 10),
        account_id: str | None = None,
    ) -> None:
        self.accounts.create_movement(
            self.user_id,
            account_id or self.account_id,
            MovementCreateRequest(movement_date=day, amount=amount, category=category),
        )

    def _overview(
        self,
        date_from: dt.date = dt.date(2026, 1, 1),
        date_to: dt.date = dt.date(2026, 12, 31),
        account_id: str | None = None,
    ):
        return self.service.overview(self.user_id, date_from, date_to, account_id)


class NeutralCategoriesTests(CashflowTestCase):
    """Il test che protegge il numero piu' facile da sbagliare."""

    def test_a_transfer_is_neither_income_nor_expense(self) -> None:
        other_id = self.accounts.create(
            self.user_id, AccountCreateRequest(name="Deposito", opening_balance=5_000)
        ).id
        self._movement(2_000, "stipendio")
        self._movement(-300, "alimentari")
        self.accounts.transfer(
            self.user_id,
            TransferRequest(
                from_account_id=other_id,
                to_account_id=self.account_id,
                movement_date=dt.date(2026, 3, 15),
                amount=1_000,
            ),
        )

        overview = self._overview()

        # Il giroconto ha creato -1000 su un conto e +1000 sull'altro. Contarli
        # significherebbe dire che in marzo hai incassato 3.000 e speso 1.300: numeri che
        # non sono mai esistiti.
        self.assertAlmostEqual(overview.income, 2_000.0, places=2)
        self.assertAlmostEqual(overview.expense, 300.0, places=2)
        self.assertAlmostEqual(overview.net, 1_700.0, places=2)
        self.assertNotIn(
            "giroconto", [item.category for item in overview.expense_by_category]
        )
        self.assertNotIn(
            "giroconto", [item.category for item in overview.income_by_category]
        )

    def test_buying_securities_is_not_an_expense(self) -> None:
        self._movement(2_000, "stipendio")
        self._movement(-5_000, "investimento")

        overview = self._overview()

        # Comprare un ETF non e' consumo: e' risparmio che cambia forma. Metterlo nella
        # torta accanto alla spesa del supermercato risponderebbe a un'altra domanda.
        self.assertAlmostEqual(overview.expense, 0.0, places=2)
        self.assertAlmostEqual(overview.net, 2_000.0, places=2)
        self.assertEqual(overview.expense_by_category, [])

    def test_a_dividend_is_real_income(self) -> None:
        self._movement(50, "dividendo")

        overview = self._overview()

        # I dividendi invece sono reddito vero, e contano.
        self.assertAlmostEqual(overview.income, 50.0, places=2)
        self.assertIn("dividendo", [i.category for i in overview.income_by_category])


class BreakdownTests(CashflowTestCase):
    def test_expenses_are_split_by_category_with_their_share(self) -> None:
        self._movement(-300, "alimentari")
        self._movement(-100, "trasporti")

        overview = self._overview()
        by_category = {item.category: item for item in overview.expense_by_category}

        self.assertAlmostEqual(overview.expense, 400.0, places=2)
        # Gli importi sono positivi: sono valori, non flussi. Il verso lo dice 'kind'.
        self.assertAlmostEqual(by_category["alimentari"].total, 300.0, places=2)
        self.assertAlmostEqual(by_category["alimentari"].share_pct, 75.0, places=2)
        self.assertEqual(by_category["alimentari"].kind, "expense")
        # Ordinate dalla piu' grossa: la domanda e' "dove vanno i soldi", e la risposta
        # si legge dall'alto.
        self.assertEqual(overview.expense_by_category[0].category, "alimentari")

    def test_an_empty_month_is_a_zero_and_not_a_hole(self) -> None:
        self._movement(-100, "svago", day=dt.date(2026, 1, 10))
        self._movement(-200, "svago", day=dt.date(2026, 3, 10))

        overview = self._overview(dt.date(2026, 1, 1), dt.date(2026, 3, 31))
        months = {item.month: item for item in overview.months}

        # Febbraio non ha movimenti, ma deve esserci: un grafico che salta i mesi vuoti
        # comprime l'asse e fa sembrare continuo cio' che non lo e'.
        self.assertEqual(
            [item.month for item in overview.months], ["2026-01", "2026-02", "2026-03"]
        )
        self.assertAlmostEqual(months["2026-02"].expense, 0.0, places=2)
        self.assertAlmostEqual(months["2026-03"].expense, 200.0, places=2)

    def test_the_monthly_net_says_if_you_are_putting_money_aside(self) -> None:
        self._movement(2_000, "stipendio", day=dt.date(2026, 4, 1))
        self._movement(-1_500, "casa", day=dt.date(2026, 4, 5))

        overview = self._overview()
        april = next(item for item in overview.months if item.month == "2026-04")

        self.assertAlmostEqual(april.net, 500.0, places=2)

    def test_months_span_the_turn_of_the_year(self) -> None:
        self._movement(-50, "svago", day=dt.date(2025, 12, 20))
        self._movement(-70, "svago", day=dt.date(2026, 1, 8))

        overview = self._overview(dt.date(2025, 12, 1), dt.date(2026, 1, 31))

        self.assertEqual(
            [item.month for item in overview.months], ["2025-12", "2026-01"]
        )

    def test_a_single_account_can_be_isolated(self) -> None:
        other_id = self.accounts.create(
            self.user_id, AccountCreateRequest(name="Secondo", opening_balance=0)
        ).id
        self._movement(-100, "svago")
        self._movement(-900, "svago", account_id=other_id)

        self.assertAlmostEqual(self._overview().expense, 1_000.0, places=2)
        self.assertAlmostEqual(
            self._overview(account_id=self.account_id).expense, 100.0, places=2
        )


if __name__ == "__main__":
    unittest.main()
