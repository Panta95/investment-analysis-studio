"""Piano d'ingresso: una somma spalmata in rate lungo un orizzonte (services/entry_plan.py)."""

from __future__ import annotations

import datetime as dt
import itertools
import unittest

from _portfolio_support import CashFixture, RebalanceTestCase
from app.services.rebalancing import RebalanceError


class EntryPlanTests(RebalanceTestCase):
    def _plan(
        self, model_id: str, amount: float, instalments: int = 1, months: int = 0
    ):
        return self._entry_plan(
            model_id,
            amount=amount,
            instalments=instalments,
            months=months,
        )

    def _empty_model(self) -> tuple[str, str, str]:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        return equity, bonds, self._model({equity: 60, bonds: 40})

    def test_the_instalments_add_up_to_the_sum_to_the_cent(self) -> None:
        # 1.000 in 3 farebbe 333,33 tre volte e ne mancherebbe un centesimo: un piano
        # che non somma alla cifra che si voleva investire non e' un piano.
        _, _, model = self._empty_model()

        plan = self._plan(model, amount=1000.0, instalments=3, months=6)

        self.assertEqual(len(plan.steps), 3)
        self.assertAlmostEqual(
            sum(step.amount for step in plan.steps), 1000.0, places=2
        )

    def test_each_instalment_buys_only_what_is_underweight(self) -> None:
        # Portafoglio tutto azionario, modello 60/40: le prime rate devono andare
        # all'obbligazionario, non spartirsi 60/40 (comprare in proporzione non
        # riallineerebbe niente).
        equity, _bonds, model = self._empty_model()
        self._buy(equity, 100, 100.0)  # 10.000 di solo azionario

        plan = self._plan(model, amount=4000.0, instalments=2, months=2)

        first = {buy.card_name: buy.amount for buy in plan.steps[0].buys}
        self.assertEqual(list(first), ["Obbligazionario"])
        self.assertAlmostEqual(first["Obbligazionario"], 2000.0, places=2)

    def test_the_plan_walks_the_portfolio_towards_the_model(self) -> None:
        equity, _bonds, model = self._empty_model()
        self._buy(equity, 100, 100.0)

        plan = self._plan(model, amount=10000.0, instalments=4, months=8)

        drifts = [
            plan.max_drift_pct,
            *[step.max_drift_pct_after for step in plan.steps],
        ]
        # Ogni rata avvicina, nessuna allontana. Vale perche' qui gli strumenti sono
        # divisibili (nessun intermediario collegato): con le quote intere questa
        # monotonia non e' piu' garantita -- vedi il test sulle quote indivisibili.
        for before, after in itertools.pairwise(drifts):
            self.assertLessEqual(after, before + 0.01)
        self.assertLess(plan.final_drift_pct, plan.max_drift_pct)

    def test_enough_money_lands_exactly_on_the_model(self) -> None:
        # 10.000 di solo azionario: per fare 60/40 senza vendere servono 6.666,67 di
        # obbligazionario (10.000 / 0,6 = 16.666,67 di totale).
        equity, _bonds, model = self._empty_model()
        self._buy(equity, 100, 100.0)

        plan = self._plan(model, amount=6666.67, instalments=2, months=4)

        self.assertAlmostEqual(plan.final_drift_pct, 0.0, places=1)
        self.assertEqual(plan.warnings, [])

    def test_too_little_money_leaves_a_gap_and_says_so(self) -> None:
        # Comprando non si scende: se l'azionario e' sopra peso, 100 euro non bastano,
        # e tacerlo lascerebbe credere che il piano porti all'obiettivo.
        equity, _bonds, model = self._empty_model()
        self._buy(equity, 100, 100.0)

        plan = self._plan(model, amount=100.0, instalments=1, months=0)

        self.assertGreater(plan.final_drift_pct, 1.0)
        self.assertTrue(any("sopra peso" in w for w in plan.warnings))

    def test_the_dates_are_spread_over_the_horizon(self) -> None:
        _, _, model = self._empty_model()

        plan = self._plan(model, amount=1200.0, instalments=3, months=12)

        today = dt.date.today()
        self.assertEqual(plan.steps[0].date, today)
        # Tre acquisti in dodici mesi: oggi, fra sei mesi, fra dodici.
        self.assertEqual(plan.steps[1].date.month, ((today.month - 1 + 6) % 12) + 1)
        self.assertEqual(plan.steps[2].date.month, today.month)
        self.assertEqual(plan.steps[2].date.year, today.year + 1)

    def test_a_single_instalment_is_today(self) -> None:
        _, _, model = self._empty_model()

        plan = self._plan(model, amount=5000.0, instalments=1, months=0)

        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].date, dt.date.today())
        # Con un unico acquisto non ha senso avvisare che spalmare costa rendimento.
        self.assertFalse(any("tutto subito" in note for note in plan.notes))

    def test_staggering_warns_that_it_is_not_free(self) -> None:
        _, _, model = self._empty_model()

        plan = self._plan(model, amount=5000.0, instalments=5, months=10)

        self.assertTrue(any("tutto subito" in note for note in plan.notes))

    def test_several_instalments_need_a_horizon(self) -> None:
        _, _, model = self._empty_model()

        with self.assertRaises(RebalanceError):
            self._plan(model, amount=5000.0, instalments=5, months=0)

    def test_a_plan_without_money_is_refused(self) -> None:
        _, _, model = self._empty_model()

        with self.assertRaises(RebalanceError):
            self._plan(model, amount=0.0, instalments=1, months=0)


class EntryPlanFromCashTests(CashFixture):
    """Senza importo, il piano investe la liquidita' oltre la sua quota nel modello."""

    def test_the_amount_is_the_cash_above_its_target(self) -> None:
        _equity, _bonds = self._setup()  # 15.000: 8.000 + 2.000 + 5.000 di liquidita'
        plan = self.service.entry_plan(
            self.user_id, self.portfolio_id, amount=None, instalments=12, months=12
        )
        self.assertEqual(plan.source, "cash")
        self.assertEqual(plan.cash_before, 5000.0)
        self.assertEqual(plan.cash_target, 1500.0)
        self.assertEqual(plan.amount, 3500.0)
        self.assertEqual(len(plan.steps), 12)
        self.assertEqual(plan.cash_after, 1500.0)
        self.assertEqual(plan.future_total_value, 15000.0)
        self.assertEqual(plan.final_drift_pct, 0.0)
        self.assertEqual(plan.overweight, [])
        # Una rata al mese, la prima oggi: nessun mese saltato.
        months = [
            (step.date.year - plan.steps[0].date.year) * 12
            + step.date.month
            - plan.steps[0].date.month
            for step in plan.steps
        ]
        self.assertEqual(months, list(range(12)))

    def test_an_overweight_position_is_named_with_what_to_sell(self) -> None:
        self._with_account(15000.0)
        equity, bonds = self._two_funds()
        # Azionario al 40%: con 8.000 su 15.000 resta sopra peso anche dopo il piano.
        self._target(
            [
                {
                    "category_id": "equity",
                    "weight_pct": 40,
                    "instruments": [{"card_id": equity, "weight_pct": 100}],
                },
                {
                    "category_id": "bonds",
                    "weight_pct": 50,
                    "instruments": [{"card_id": bonds, "weight_pct": 100}],
                },
                {"category_id": "cash", "weight_pct": 10, "instruments": []},
            ],
            {equity: "equity", bonds: "bonds"},
        )
        plan = self.service.entry_plan(
            self.user_id, self.portfolio_id, amount=None, instalments=6, months=6
        )
        self.assertEqual([item.card_id for item in plan.overweight], [equity])
        self.assertEqual(plan.overweight[0].excess_value, 2000.0)
        self.assertTrue(any("sopra peso" in w for w in plan.warnings))

    def test_cash_already_at_target_is_a_clear_error(self) -> None:
        self._setup(opening=11000.0)  # restano 1.000 su 11.000: sotto il 10%
        with self.assertRaises(RebalanceError) as raised:
            self.service.entry_plan(
                self.user_id, self.portfolio_id, amount=None, instalments=3, months=3
            )
        self.assertIn("non supera la sua quota", str(raised.exception))

    def test_without_cash_in_the_weights_an_amount_is_required(self) -> None:
        equity, bonds = self._two_funds()
        self._target(
            [
                {
                    "category_id": "equity",
                    "weight_pct": 60,
                    "instruments": [{"card_id": equity, "weight_pct": 100}],
                },
                {
                    "category_id": "bonds",
                    "weight_pct": 40,
                    "instruments": [{"card_id": bonds, "weight_pct": 100}],
                },
            ],
            {equity: "equity", bonds: "bonds"},
        )
        with self.assertRaises(RebalanceError) as raised:
            self.service.entry_plan(
                self.user_id, self.portfolio_id, amount=None, instalments=3, months=3
            )
        self.assertIn("Indica quanto vuoi investire", str(raised.exception))

    def test_an_amount_above_the_cash_is_flagged(self) -> None:
        self._setup()
        plan = self.service.entry_plan(
            self.user_id, self.portfolio_id, amount=6000.0, instalments=2, months=1
        )
        self.assertEqual(plan.source, "amount")
        self.assertTrue(any("supera la liquidità" in w for w in plan.warnings))


if __name__ == "__main__":
    unittest.main()
