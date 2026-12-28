from __future__ import annotations

import datetime as dt
import unittest

import _temp
from app.db.users import insert_user
from app.schemas.accounts import (
    AccountCreateRequest,
    AccountUpdateRequest,
    MovementCreateRequest,
)
from app.services.accounts import AccountService
from app.services.interest import InterestService, accrued_interest, period_ends


class PureInterestTests(unittest.TestCase):
    """Il calcolo, senza database. E' il nucleo, ed e' dove si sbaglia."""

    def test_constant_balance_earns_the_annual_rate(self) -> None:
        gross, average = accrued_interest(
            opening_balance=10_000,
            movements=[],
            start=dt.date(2026, 1, 1),
            end=dt.date(2026, 12, 31),
            annual_rate=2.0,
        )

        # 10.000 x 2% x 365/365 = 200 esatti.
        self.assertAlmostEqual(gross, 200.0, places=6)
        self.assertAlmostEqual(average, 10_000.0, places=6)

    def test_a_deposit_halfway_earns_only_for_the_days_that_remain(self) -> None:
        """Il test che distingue il calcolo giusto da una media pigra.

        Chi facesse la media fra saldo iniziale e finale (15.000) otterrebbe 300. Chi
        usasse il saldo finale (20.000) otterrebbe 400. Il numero vero e' un altro, e lo
        sa solo chi conta i giorni.
        """
        gross, average = accrued_interest(
            opening_balance=10_000,
            movements=[(dt.date(2026, 7, 1), 10_000)],
            start=dt.date(2026, 1, 1),
            end=dt.date(2026, 12, 31),
            annual_rate=2.0,
        )

        # 10.000 per 181 giorni (1 gen - 30 giu), poi 20.000 per 184 (1 lug - 31 dic).
        numbers = 10_000 * 181 + 20_000 * 184
        self.assertAlmostEqual(gross, numbers * 2.0 / 100 / 365, places=6)
        self.assertAlmostEqual(average, numbers / 365, places=6)
        # E non e' nessuno dei due numeri sbagliati.
        self.assertNotAlmostEqual(gross, 300.0, places=2)
        self.assertNotAlmostEqual(gross, 400.0, places=2)

    def test_a_movement_earns_from_the_day_itself(self) -> None:
        gross, _ = accrued_interest(
            opening_balance=0,
            movements=[(dt.date(2026, 1, 1), 36_500)],
            start=dt.date(2026, 1, 1),
            end=dt.date(2026, 1, 1),
            annual_rate=1.0,
        )

        # Un solo giorno, estremi inclusi: 36.500 x 1% / 365 = 1,00.
        self.assertAlmostEqual(gross, 1.0, places=6)

    def test_days_in_the_red_earn_nothing(self) -> None:
        gross, _ = accrued_interest(
            opening_balance=-5_000,
            movements=[],
            start=dt.date(2026, 1, 1),
            end=dt.date(2026, 12, 31),
            annual_rate=2.0,
        )

        # Un conto in rosso non e' un fido, e un accredito negativo sarebbe assurdo.
        self.assertAlmostEqual(gross, 0.0, places=6)

    def test_periods_follow_the_civil_calendar_not_the_start_date(self) -> None:
        # Conto aperto a febbraio: i trimestri restano marzo/giugno/settembre/dicembre,
        # perche' e' cosi' che chiude la banca -- non tre mesi dopo l'apertura.
        ends = period_ends(
            step_months=3,
            start=dt.date(2026, 2, 10),
            today=dt.date(2026, 12, 1),
        )

        self.assertEqual(
            ends,
            [dt.date(2026, 3, 31), dt.date(2026, 6, 30), dt.date(2026, 9, 30)],
        )

    def test_the_open_period_is_not_proposed(self) -> None:
        # Siamo a meta' del trimestre che chiude il 31 dicembre: non e' ancora maturato,
        # e proporlo significherebbe proporre un numero che domani sara' diverso.
        ends = period_ends(
            step_months=3,
            start=dt.date(2026, 1, 1),
            today=dt.date(2026, 11, 15),
        )

        self.assertNotIn(dt.date(2026, 12, 31), ends)
        self.assertEqual(ends[-1], dt.date(2026, 9, 30))


class InterestServiceTests(_temp.IsolatedDataTestCase):
    temp_name = "interest"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.accounts = AccountService()
        self.service = InterestService()

    def _deposit_account(
        self,
        rate: float | None = 4.0,
        frequency: str | None = "quarterly",
        tax_rate: float = 26.0,
        opening: float = 10_000,
    ) -> str:
        return self.accounts.create(
            self.user_id,
            AccountCreateRequest(
                name="Conto deposito",
                opening_balance=opening,
                interest_rate=rate,
                interest_frequency=frequency,
                interest_tax_rate=tax_rate,
                # Un anno fa e passa: i trimestri del 2025 sono tutti chiusi.
                interest_start_date=dt.date(2025, 1, 1),
            ),
        ).id

    def test_an_account_without_a_rate_proposes_nothing(self) -> None:
        account_id = self._deposit_account(rate=None, frequency=None)

        suggestions = self.service.suggestions(self.user_id, account_id)

        # Il caso normale: un conto corrente non rende, e non deve dire niente.
        self.assertEqual(suggestions.total, 0)

    def test_the_withholding_uses_the_rate_of_the_account(self) -> None:
        account_id = self._deposit_account(rate=4.0, tax_rate=26.0)

        suggestions = self.service.suggestions(self.user_id, account_id)
        first = suggestions.results[-1]  # il piu' vecchio: 1 gen - 31 mar 2025

        self.assertEqual(first.period_start, "2025-01-01")
        self.assertEqual(first.period_end, "2025-03-31")
        self.assertEqual(first.days, 90)
        self.assertAlmostEqual(first.average_balance, 10_000.0, places=2)
        # 10.000 x 4% x 90/365 = 98,63
        self.assertAlmostEqual(first.gross_amount, 98.63, places=2)
        self.assertAlmostEqual(first.tax_amount, 25.64, places=2)  # 26%
        self.assertAlmostEqual(first.net_amount, 72.99, places=2)

    def test_a_registered_interest_is_not_proposed_again(self) -> None:
        account_id = self._deposit_account()
        before = self.service.suggestions(self.user_id, account_id)
        target = before.results[-1]  # 31 marzo 2025

        # La banca accredita qualche giorno dopo la chiusura del periodo.
        self.accounts.create_movement(
            self.user_id,
            account_id,
            MovementCreateRequest(
                movement_date=dt.date(2025, 4, 3),
                amount=target.net_amount,
                tax=target.tax_amount,
                category="interessi",
            ),
        )

        after = self.service.suggestions(self.user_id, account_id)

        self.assertEqual(after.total, before.total - 1)
        self.assertNotIn("2025-03-31", [item.period_end for item in after.results])

    def test_an_interest_paid_long_before_does_not_close_the_period(self) -> None:
        account_id = self._deposit_account()

        # Un accredito di due mesi prima della chiusura non e' l'interesse di QUEL
        # periodo: la banca non paga in anticipo. Il periodo resta da registrare.
        self.accounts.create_movement(
            self.user_id,
            account_id,
            MovementCreateRequest(
                movement_date=dt.date(2025, 1, 20),
                amount=50,
                category="interessi",
            ),
        )

        suggestions = self.service.suggestions(self.user_id, account_id)

        self.assertIn("2025-03-31", [item.period_end for item in suggestions.results])

    def test_a_dismissed_period_disappears_and_the_others_stay(self) -> None:
        account_id = self._deposit_account()
        before = self.service.suggestions(self.user_id, account_id)

        self.service.dismiss(self.user_id, account_id, dt.date(2025, 3, 31))

        after = self.service.suggestions(self.user_id, account_id)

        self.assertEqual(after.total, before.total - 1)
        self.assertNotIn("2025-03-31", [item.period_end for item in after.results])

    def test_the_proposal_follows_the_real_balance(self) -> None:
        account_id = self._deposit_account(opening=10_000)
        # Meta' trimestre: preleva 5.000 il 15 febbraio 2025.
        self.accounts.create_movement(
            self.user_id,
            account_id,
            MovementCreateRequest(
                movement_date=dt.date(2025, 2, 15),
                amount=-5_000,
                category="altre spese",
            ),
        )

        suggestions = self.service.suggestions(self.user_id, account_id)
        first = next(i for i in suggestions.results if i.period_end == "2025-03-31")

        # 10.000 per 45 giorni (1 gen - 14 feb), poi 5.000 per 45 (15 feb - 31 mar).
        numbers = 10_000 * 45 + 5_000 * 45
        self.assertAlmostEqual(
            first.gross_amount, round(numbers * 4.0 / 100 / 365, 2), places=2
        )
        self.assertAlmostEqual(first.average_balance, round(numbers / 90, 2), places=2)

    def test_the_start_date_stops_the_retroactive_proposals(self) -> None:
        """La colonna che sembra superflua e non lo e'.

        Senza, impostare oggi il tasso su un conto con anni di movimenti alle spalle
        produrrebbe una raffica di proposte per periodi gia' incassati e registrati a
        mano. Il punto zero lo decide l'utente.
        """
        account_id = self._deposit_account()
        many = self.service.suggestions(self.user_id, account_id).total

        self.accounts.update(
            self.user_id,
            account_id,
            AccountUpdateRequest(interest_start_date=dt.date.today()),
        )
        few = self.service.suggestions(self.user_id, account_id).total

        self.assertGreater(many, 1)
        self.assertEqual(few, 0)


if __name__ == "__main__":
    unittest.main()
