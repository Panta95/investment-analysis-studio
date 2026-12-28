from __future__ import annotations

import datetime as dt
import unittest
from unittest import mock

from pydantic import ValidationError

import _temp
import app.services.accounts as accounts_service_module
from app.db.cache import upsert_prices
from app.db.users import insert_user
from app.schemas.accounts import (
    AccountCreateRequest,
    AccountUpdateRequest,
    MovementCreateRequest,
    MovementUpdateRequest,
    TransferRequest,
)
from app.services.accounts import AccountError, AccountService
from app.services.errors import NotFoundError


class AccountTestCase(_temp.IsolatedDataTestCase):
    temp_name = "accounts"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        other = insert_user(username="other", password_hash="x", role="member")
        self.other_user_id = str(other["id"])
        self.service = AccountService()

    def _create_account(
        self, name: str = "Conto principale", opening: float = 1000
    ) -> str:
        account = self.service.create(
            self.user_id,
            AccountCreateRequest(name=name, opening_balance=opening),
        )
        return account.id


class AccountServiceTests(AccountTestCase):
    def test_create_list_update_delete(self) -> None:
        account_id = self._create_account()
        listed = self.service.list(self.user_id)
        self.assertEqual(listed.total, 1)
        self.assertEqual(listed.results[0].balance, 1000)
        self.assertEqual(listed.total_balance, 1000)

        updated = self.service.update(
            self.user_id,
            account_id,
            AccountUpdateRequest(name="Conto BancoPosta", opening_balance=1500),
        )
        self.assertEqual(updated.name, "Conto BancoPosta")
        self.assertEqual(updated.balance, 1500)

        self.service.delete(self.user_id, account_id)
        self.assertEqual(self.service.list(self.user_id).total, 0)

    def test_accounts_are_per_user(self) -> None:
        account_id = self._create_account()
        with self.assertRaises(NotFoundError):
            self.service.get(self.other_user_id, account_id)
        self.assertEqual(self.service.list(self.other_user_id).total, 0)

    def test_movements_update_balance(self) -> None:
        account_id = self._create_account(opening=100)
        self.service.create_movement(
            self.user_id,
            account_id,
            MovementCreateRequest(
                movement_date=dt.date(2026, 1, 10),
                amount=1500,
                category="stipendio",
            ),
        )
        spend = self.service.create_movement(
            self.user_id,
            account_id,
            MovementCreateRequest(
                movement_date=dt.date(2026, 1, 15),
                amount=-200.5,
                category="altre spese",
                description="Bolletta",
            ),
        )
        listed = self.service.list_movements(self.user_id, account_id)
        self.assertEqual(listed.total, 2)
        self.assertEqual(listed.balance, 1399.5)
        # Ordinati per data decrescente.
        self.assertEqual(listed.results[0].id, spend.id)

        updated = self.service.update_movement(
            self.user_id,
            account_id,
            spend.id,
            MovementUpdateRequest(amount=-300),
        )
        self.assertEqual(updated.amount, -300)
        self.assertEqual(self.service.get(self.user_id, account_id).balance, 1300)

        self.service.delete_movement(self.user_id, account_id, spend.id)
        self.assertEqual(self.service.get(self.user_id, account_id).balance, 1600)

    def test_movement_filters(self) -> None:
        account_id = self._create_account(opening=0)
        for day, amount, category in [
            (1, 100, "stipendio"),
            (5, -50, "altre spese"),
            (20, -30, "altre spese"),
        ]:
            self.service.create_movement(
                self.user_id,
                account_id,
                MovementCreateRequest(
                    movement_date=dt.date(2026, 2, day),
                    amount=amount,
                    category=category,
                ),
            )
        filtered = self.service.list_movements(
            self.user_id, account_id, category="altre spese"
        )
        self.assertEqual(filtered.total, 2)
        ranged = self.service.list_movements(
            self.user_id,
            account_id,
            date_from="2026-02-02",
            date_to="2026-02-10",
        )
        self.assertEqual(ranged.total, 1)
        self.assertEqual(ranged.results[0].amount, -50)

    def _move(self, account_id: str, day: dt.date, amount: float, category: str):
        return self.service.create_movement(
            self.user_id,
            account_id,
            MovementCreateRequest(movement_date=day, amount=amount, category=category),
        )

    def test_each_movement_carries_the_balance_after_it(self) -> None:
        account_id = self._create_account(opening=100)
        self._move(account_id, dt.date(2026, 3, 1), 50, "stipendio")
        self._move(account_id, dt.date(2026, 3, 5), -30.25, "altre spese")
        self._move(account_id, dt.date(2026, 3, 9), -20, "altre spese")

        listed = self.service.list_movements(self.user_id, account_id)
        self.assertEqual(
            [m.balance_after for m in listed.results], [99.75, 119.75, 150]
        )
        # L'ultima riga porta il saldo del conto.
        self.assertEqual(listed.results[0].balance_after, listed.balance)
        self.assertIsNone(listed.first_negative)

    def test_the_balance_after_ignores_filters_and_pages(self) -> None:
        account_id = self._create_account(opening=100)
        self._move(account_id, dt.date(2026, 3, 1), 50, "stipendio")
        self._move(account_id, dt.date(2026, 3, 5), -30, "altre spese")
        self._move(account_id, dt.date(2026, 3, 9), -20, "altre spese")

        filtered = self.service.list_movements(
            self.user_id, account_id, category="altre spese"
        )
        self.assertEqual([m.balance_after for m in filtered.results], [100, 120])
        ranged = self.service.list_movements(
            self.user_id, account_id, date_from="2026-03-02", date_to="2026-03-06"
        )
        self.assertEqual([m.balance_after for m in ranged.results], [120])
        paged = self.service.list_movements(self.user_id, account_id, limit=1, offset=2)
        self.assertEqual([m.balance_after for m in paged.results], [150])

    def test_on_the_same_day_income_comes_before_expenses(self) -> None:
        # L'acquisto inserito prima della vendita che lo paga: in banca il conto
        # non va in rosso, quindi nemmeno qui.
        account_id = self._create_account(opening=0)
        buy = self._move(account_id, dt.date(2026, 4, 1), -1000, "altre spese")
        sale = self._move(account_id, dt.date(2026, 4, 1), 1200, "altre entrate")

        listed = self.service.list_movements(self.user_id, account_id)
        self.assertEqual([m.id for m in listed.results], [buy.id, sale.id])
        self.assertEqual([m.balance_after for m in listed.results], [200, 1200])
        self.assertIsNone(listed.first_negative)

    def test_the_first_negative_balance_points_to_the_gap(self) -> None:
        account_id = self._create_account(opening=100)
        self._move(account_id, dt.date(2026, 5, 2), -80, "altre spese")
        self._move(account_id, dt.date(2026, 5, 10), -45.5, "altre spese")
        self._move(account_id, dt.date(2026, 5, 20), 500, "stipendio")
        self._move(account_id, dt.date(2026, 6, 1), -600, "altre spese")

        listed = self.service.list_movements(self.user_id, account_id)
        # Il primo rosso, non l'ultimo: da li' in poi manca qualcosa.
        self.assertIsNotNone(listed.first_negative)
        self.assertEqual(listed.first_negative.movement_date, "2026-05-10")
        self.assertEqual(listed.first_negative.balance, -25.5)
        # Non dipende dai filtri: e' una proprieta' del conto.
        filtered = self.service.list_movements(
            self.user_id, account_id, category="stipendio"
        )
        self.assertEqual(filtered.first_negative, listed.first_negative)

    def test_transfer_creates_paired_movements(self) -> None:
        source_id = self._create_account("Conto A", opening=500)
        target_id = self._create_account("Conto B", opening=0)
        response = self.service.transfer(
            self.user_id,
            TransferRequest(
                from_account_id=source_id,
                to_account_id=target_id,
                movement_date=dt.date(2026, 3, 1),
                amount=200,
            ),
        )
        self.assertEqual(len(response.movements), 2)
        self.assertEqual(self.service.get(self.user_id, source_id).balance, 300)
        self.assertEqual(self.service.get(self.user_id, target_id).balance, 200)

        # I singoli lati del giroconto non si eliminano da soli.
        outgoing = next(m for m in response.movements if m.amount < 0)
        with self.assertRaises(AccountError):
            self.service.delete_movement(self.user_id, source_id, outgoing.id)

        self.service.delete_transfer(self.user_id, response.transfer_group)
        self.assertEqual(self.service.get(self.user_id, source_id).balance, 500)
        self.assertEqual(self.service.get(self.user_id, target_id).balance, 0)

    def test_movements_say_their_origin_and_filter_by_it(self) -> None:
        source_id = self._create_account("Conto A", opening=500)
        target_id = self._create_account("Conto B", opening=0)
        self.service.transfer(
            self.user_id,
            TransferRequest(
                from_account_id=source_id,
                to_account_id=target_id,
                movement_date=dt.date(2026, 3, 1),
                amount=200,
            ),
        )
        self._move(source_id, dt.date(2026, 3, 2), -20, "altre spese")

        listed = self.service.list_movements(self.user_id, source_id).results
        transfer = next(m for m in listed if m.transfer_group)
        self.assertEqual(transfer.transfer_account_id, target_id)
        self.assertEqual(transfer.transfer_account_name, "Conto B")
        self.assertEqual(
            self.service.list_movements(
                self.user_id, source_id, origin="transfer"
            ).total,
            1,
        )
        manual = self.service.list_movements(self.user_id, source_id, origin="manual")
        self.assertEqual([m.amount for m in manual.results], [-20])
        self.assertEqual(
            self.service.list_movements(self.user_id, source_id, origin="tax").total, 0
        )
        self.assertEqual(
            self.service.get(self.user_id, source_id).last_movement_date, "2026-03-02"
        )

    def test_the_balance_history_is_the_end_of_each_day(self) -> None:
        account_id = self._create_account(opening=100)
        self._move(account_id, dt.date(2026, 3, 1), 50, "stipendio")
        self._move(account_id, dt.date(2026, 3, 1), -10, "altre spese")
        self._move(account_id, dt.date(2026, 3, 9), -20, "altre spese")

        points = self.service.balance_history(self.user_id, account_id).points
        self.assertEqual(
            [(p.date, p.balance) for p in points],
            [("2026-03-01", 140), ("2026-03-09", 120)],
        )
        # Dal periodo scelto: il primo punto e' il saldo della sera prima.
        since = self.service.balance_history(
            self.user_id, account_id, "2026-03-05"
        ).points
        self.assertEqual(
            [(p.date, p.balance) for p in since],
            [("2026-03-05", 140), ("2026-03-09", 120)],
        )
        before = self.service.balance_history(
            self.user_id, account_id, "2026-02-01"
        ).points
        self.assertEqual(before[0].balance, 100)

    def test_transfer_requires_distinct_accounts(self) -> None:
        account_id = self._create_account()
        with self.assertRaises(AccountError):
            self.service.transfer(
                self.user_id,
                TransferRequest(
                    from_account_id=account_id,
                    to_account_id=account_id,
                    movement_date=dt.date(2026, 3, 1),
                    amount=100,
                ),
            )


class CategoryValidationTests(AccountTestCase):
    def test_a_category_outside_the_list_is_refused(self) -> None:
        account_id = self._create_account()

        # Era testo libero, e con gli anni un campo cosi' diventa 'Spesa', 'spesa' e
        # 'supermercato': tre categorie per la stessa cosa, e un grafico illeggibile.
        with self.assertRaises(ValidationError):
            self.service.create_movement(
                self.user_id,
                account_id,
                MovementCreateRequest(
                    movement_date=dt.date(2026, 3, 1),
                    amount=-40,
                    category="supermercato",
                ),
            )


class TransferAtomicityTests(AccountTestCase):
    def test_failed_second_write_leaves_no_movements(self) -> None:
        """Se la seconda gamba del giroconto fallisce, non deve restare la prima.

        Prima della unit-of-work ogni insert committava da solo: un errore fra
        le due scritture lasciava un'uscita senza l'entrata corrispondente.
        """
        source_id = self._create_account("Conto A", opening=500)
        target_id = self._create_account("Conto B", opening=0)

        real_insert = accounts_service_module.insert_movement
        calls = {"count": 0}

        def failing_second_insert(account_id: str, data: dict):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("guasto simulato sulla seconda scrittura")
            return real_insert(account_id, data)

        with mock.patch.object(
            accounts_service_module, "insert_movement", failing_second_insert
        ):
            with self.assertRaises(RuntimeError):
                self.service.transfer(
                    self.user_id,
                    TransferRequest(
                        from_account_id=source_id,
                        to_account_id=target_id,
                        movement_date=dt.date(2026, 3, 1),
                        amount=200,
                    ),
                )

        # Rollback completo: saldi intatti e nessun movimento orfano.
        self.assertEqual(self.service.get(self.user_id, source_id).balance, 500)
        self.assertEqual(self.service.get(self.user_id, target_id).balance, 0)
        self.assertEqual(self.service.list_movements(self.user_id, source_id).total, 0)
        self.assertEqual(self.service.list_movements(self.user_id, target_id).total, 0)


class NonFiniteAmountTests(unittest.TestCase):
    """NaN e Infinity non devono superare la validazione dei campi monetari.

    Senza allow_inf_nan=False Pydantic li accetta: Infinity finiva su SQLite e
    faceva esplodere la serializzazione JSON della risposta DOPO il commit.
    """

    def test_movement_amount_rejects_non_finite(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValidationError):
                MovementCreateRequest(movement_date=dt.date(2026, 1, 1), amount=bad)

    def test_opening_balance_rejects_non_finite(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValidationError):
                AccountCreateRequest(name="Conto", opening_balance=bad)

    def test_transfer_amount_rejects_non_finite(self) -> None:
        for bad in (float("nan"), float("inf")):
            with self.assertRaises(ValidationError):
                TransferRequest(
                    from_account_id="a",
                    to_account_id="b",
                    movement_date=dt.date(2026, 1, 1),
                    amount=bad,
                )


class WithholdingOnMovementsTests(AccountTestCase):
    def test_the_balance_uses_the_net_and_the_gross_is_derived(self) -> None:
        account_id = self._create_account(opening=0)

        movement = self.service.create_movement(
            self.user_id,
            account_id,
            MovementCreateRequest(
                movement_date=dt.date(2026, 3, 31),
                amount=74,  # netto accreditato
                tax=26,  # ritenuta gia' trattenuta: sul conto non e' mai entrata
                category="interessi",
            ),
        )

        self.assertAlmostEqual(movement.amount, 74.0, places=2)
        self.assertAlmostEqual(movement.tax, 26.0, places=2)
        self.assertAlmostEqual(movement.gross, 100.0, places=2)
        # Il saldo segue il netto: e' quello che la banca ti ha messo in tasca.
        self.assertAlmostEqual(
            self.service.get(self.user_id, account_id).balance, 74.0, places=2
        )


class CrossCurrencyTransferTests(AccountTestCase):
    def test_a_transfer_between_currencies_needs_the_credited_amount(self) -> None:
        euro_id = self._create_account("Conto euro", opening=1000)
        dollar_id = self.service.create(
            self.user_id,
            AccountCreateRequest(
                name="Conto dollari", currency="USD", opening_balance=0
            ),
        ).id

        # Accreditava lo stesso identico numero senza guardare la valuta: 100 dollari che
        # escono diventavano 100 euro che entrano, e i saldi si corrompevano in silenzio.
        with self.assertRaises(AccountError) as caught:
            self.service.transfer(
                self.user_id,
                TransferRequest(
                    from_account_id=euro_id,
                    to_account_id=dollar_id,
                    movement_date=dt.date(2026, 3, 1),
                    amount=100,
                ),
            )
        self.assertIn("USD", str(caught.exception))

        # Con l'importo accreditato è un cambio: escono euro, entrano dollari.
        response = self.service.transfer(
            self.user_id,
            TransferRequest(
                from_account_id=euro_id,
                to_account_id=dollar_id,
                movement_date=dt.date(2026, 3, 1),
                amount=100,
                target_amount=108.5,
            ),
        )
        self.assertIn("1 EUR = 1,085 USD", response.movements[0].description)
        self.assertEqual(self.service.get(self.user_id, euro_id).balance, 900)
        self.assertEqual(self.service.get(self.user_id, dollar_id).balance, 108.5)

    def test_the_same_currency_moves_the_same_amount(self) -> None:
        first = self._create_account("Primo", opening=1000)
        second = self._create_account("Secondo", opening=0)
        with self.assertRaises(AccountError):
            self.service.transfer(
                self.user_id,
                TransferRequest(
                    from_account_id=first,
                    to_account_id=second,
                    movement_date=dt.date(2026, 3, 1),
                    amount=100,
                    target_amount=99,
                ),
            )


class BalanceInEuroTests(AccountTestCase):
    def test_the_detail_of_a_foreign_account_shows_the_euro_value(self) -> None:
        account_id = self.service.create(
            self.user_id,
            AccountCreateRequest(
                name="Conto dollari", currency="USD", opening_balance=1000
            ),
        ).id
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": "2026-03-01",
                    "close": 0.9,
                    "adj_close": 0.9,
                    "fetched_at": "2026-03-01T00:00:00Z",
                }
            ],
        )

        # Lo popolava solo la 'list': nel dettaglio mancava, e la pagina di un conto in
        # dollari mostrava un saldo senza dire quanto valesse.
        detail = self.service.get(self.user_id, account_id)

        self.assertAlmostEqual(detail.balance, 1000.0, places=2)
        self.assertAlmostEqual(detail.balance_eur or 0, 900.0, places=2)


if __name__ == "__main__":
    unittest.main()
