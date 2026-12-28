from __future__ import annotations

import unittest

from app.services.broker_costs import (
    MAX_FEE_INCIDENCE_PCT,
    allows_fractions,
    commission,
    fee_incidence_pct,
    has_costs,
    is_worth_executing,
    total_commission,
)


def account(**fields) -> dict:
    base = {
        "fee_fixed": 0.0,
        "fee_pct": 0.0,
        "fee_min": 0.0,
        "fee_max": None,
        "fractional_shares": True,
    }
    return {**base, **fields}


#: I tre broker veri su cui la formula deve reggere.
FINECO = account(fee_pct=0.19, fee_min=2.95, fee_max=19.0)
DIRECTA = account(fee_fixed=5.0)
DEGIRO = account(fee_fixed=2.0, fee_pct=0.03)
NON_CONFIGURATO = account()


class BrokerCostsTestCase(unittest.TestCase):
    def test_a_percentage_broker_with_a_floor_and_a_ceiling(self) -> None:
        """Fineco: 0,19% con minimo 2,95 e massimo 19."""
        self.assertEqual(
            commission(500, FINECO), 2.95
        )  # scatta il minimo (0,95 < 2,95)
        self.assertEqual(commission(5_000, FINECO), 9.5)  # in mezzo: 0,19% pieno
        self.assertEqual(commission(50_000, FINECO), 19.0)  # scatta il massimo

    def test_a_fixed_broker_charges_the_same_whatever_you_buy(self) -> None:
        self.assertEqual(commission(500, DIRECTA), 5.0)
        self.assertEqual(commission(50_000, DIRECTA), 5.0)

    def test_a_mixed_broker_adds_the_percentage_to_the_fixed_part(self) -> None:
        self.assertEqual(commission(1_000, DEGIRO), 2.3)  # 2 + 0,30
        self.assertEqual(commission(10_000, DEGIRO), 5.0)  # 2 + 3,00

    def test_an_unconfigured_account_costs_nothing(self) -> None:
        """Il caso che tiene ferma tutta la app: chi non dichiara le commissioni
        ottiene esattamente il comportamento di prima, non un costo inventato."""
        self.assertEqual(commission(5_000, NON_CONFIGURATO), 0.0)
        self.assertEqual(commission(5_000, None), 0.0)
        self.assertFalse(has_costs(NON_CONFIGURATO))
        self.assertTrue(has_costs(FINECO))

    def test_the_ceiling_is_absent_not_zero(self) -> None:
        """Un tetto a zero azzererebbe la parte percentuale: 'nessun tetto' e' None."""
        self.assertEqual(commission(50_000, DEGIRO), 17.0)  # 2 + 15, nessun tetto

    def test_a_sale_costs_as_much_as_a_purchase(self) -> None:
        self.assertEqual(commission(-5_000, FINECO), commission(5_000, FINECO))

    def test_nothing_bought_costs_nothing(self) -> None:
        self.assertEqual(commission(0, FINECO), 0.0)

    def test_every_execution_pays_its_own_commission(self) -> None:
        """E' questo che rende lo spalmare non gratuito: sei rate, sei commissioni."""
        self.assertEqual(total_commission([1_000] * 6, FINECO), 17.7)  # 6 x 2,95
        self.assertEqual(total_commission([6_000], FINECO), 11.4)  # una volta sola

    def test_a_purchase_that_does_not_repay_its_own_commission(self) -> None:
        # 2,95 su 40 euro sono il 7,4%: non vale la pena.
        self.assertFalse(is_worth_executing(40, FINECO))
        self.assertEqual(fee_incidence_pct(40, FINECO), 7.38)
        # Su 100 euro sono il 2,95%: sotto la soglia, si esegue.
        self.assertTrue(is_worth_executing(100, FINECO))
        self.assertLessEqual(fee_incidence_pct(100, FINECO), MAX_FEE_INCIDENCE_PCT)

    def test_without_commissions_everything_is_worth_executing(self) -> None:
        self.assertTrue(is_worth_executing(1, NON_CONFIGURATO))
        self.assertIsNone(fee_incidence_pct(1, NON_CONFIGURATO))

    def test_fractions_are_allowed_unless_stated_otherwise(self) -> None:
        self.assertTrue(allows_fractions(NON_CONFIGURATO))
        self.assertTrue(allows_fractions(None))
        self.assertFalse(allows_fractions(account(fractional_shares=False)))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
