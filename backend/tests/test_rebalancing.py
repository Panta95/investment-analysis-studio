from __future__ import annotations

import datetime as dt
import unittest

from _portfolio_support import CashFixture, CategoryTargetFixture, RebalanceTestCase
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.schemas.equivalents import EquivalentGroupUpdate, EquivalentGroupValues
from app.schemas.portfolio import (
    PortfolioCreateRequest,
    PortfolioPositionInput,
    PortfolioUpdateRequest,
)
from app.schemas.target_models import TargetModelValues
from app.schemas.transactions import TransactionCreateRequest
from app.services.equivalents import save_group
from app.services.errors import NotFoundError, ServiceError
from app.services.rebalancing import RebalanceError
from app.services.target_comparison import get_comparison


class DriftTests(RebalanceTestCase):
    def test_it_measures_how_far_the_portfolio_has_drifted(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        # 8.000 e 2.000: 80/20, mentre il modello vuole 60/40.
        self._buy(equity, 80, 100.0)
        self._buy(bonds, 20, 100.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._rebalance(model)

        rows = self._by_name(result)
        self.assertEqual(result.total_value, 10_000.0)
        self.assertEqual(rows["Azionario"].current_weight_pct, 80.0)
        self.assertEqual(rows["Azionario"].drift_pct, 20.0)
        self.assertEqual(rows["Obbligazionario"].drift_pct, -20.0)
        self.assertEqual(result.max_drift_pct, 20.0)

    def test_the_model_weights_are_normalised(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 50, 100.0)
        self._buy(bonds, 50, 100.0)
        # Pesi che non fanno 100: il consiglio non deve dipendere da un
        # arrotondamento fatto altrove.
        model = self._model({equity: 30, bonds: 10})

        result = self._rebalance(model)

        rows = self._by_name(result)
        self.assertEqual(rows["Azionario"].target_weight_pct, 75.0)
        self.assertEqual(rows["Obbligazionario"].target_weight_pct, 25.0)

    def test_a_switched_off_position_is_not_a_target(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        gold = self._card("IE00B4ND3602", "Oro", price=100.0)
        self._buy(equity, 50, 100.0)
        self._buy(bonds, 50, 100.0)
        model = self.portfolios.create(
            self.user_id,
            PortfolioCreateRequest(
                name="50/30/20 con l'oro spento",
                kind="benchmark",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(card_id=equity, weight_pct=50),
                    PortfolioPositionInput(card_id=bonds, weight_pct=30),
                    PortfolioPositionInput(card_id=gold, weight_pct=20, enabled=False),
                ],
            ),
        ).id

        result = self._rebalance(model)

        rows = self._by_name(result)
        # 50 e 30 dei soli accesi, riportati a 100: 62,5 e 37,5. L'oro spento non
        # diventa un obiettivo da raggiungere comprando.
        self.assertEqual(rows["Azionario"].target_weight_pct, 62.5)
        self.assertEqual(rows["Obbligazionario"].target_weight_pct, 37.5)
        self.assertNotIn("Oro", rows)


class FullRebalanceTests(RebalanceTestCase):
    def test_buys_and_sells_bring_every_weight_back(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 80, 100.0)
        self._buy(bonds, 20, 100.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._rebalance(model)

        rows = self._by_name(result)
        # Da 8.000 a 6.000: vendi 2.000. Da 2.000 a 4.000: compra 2.000.
        self.assertEqual(rows["Azionario"].delta_value, -2000.0)
        self.assertEqual(rows["Obbligazionario"].delta_value, 2000.0)
        self.assertEqual(rows["Azionario"].suggested_quantity, -20.0)

    def test_the_trades_add_up_to_the_contribution(self) -> None:
        """L'invariante: si investe quello che si versa, ne' piu' ne' meno."""
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 80, 100.0)
        self._buy(bonds, 20, 100.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._rebalance(model, contribution=1000.0)

        self.assertAlmostEqual(
            sum(row.delta_value for row in result.rows), 1000.0, places=2
        )
        self.assertEqual(result.future_total_value, 11_000.0)

    def test_a_position_outside_the_model_is_sold_off(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        stray = self._card("IE00BK5BQT80", "Fuori dal modello", price=100.0)
        self._buy(equity, 90, 100.0)
        self._buy(stray, 10, 100.0)
        model = self._model({equity: 100})

        result = self._rebalance(model)

        rows = self._by_name(result)
        self.assertFalse(rows["Fuori dal modello"].in_model)
        self.assertEqual(rows["Fuori dal modello"].target_weight_pct, 0.0)
        self.assertEqual(rows["Fuori dal modello"].delta_value, -1000.0)


class BuyOnlyTests(RebalanceTestCase):
    def test_the_whole_contribution_is_invested_and_nothing_is_sold(self) -> None:
        """Le due promesse della sola aggiunta, insieme."""
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 80, 100.0)
        self._buy(bonds, 20, 100.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._rebalance(model, contribution=1000.0, mode="buy_only")

        self.assertAlmostEqual(result.total_buy, 1000.0, places=2)
        self.assertEqual(result.total_sell, 0.0)
        for row in result.rows:
            self.assertGreaterEqual(row.delta_value, 0.0)

    def test_the_money_goes_where_the_gap_is(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 80, 100.0)
        self._buy(bonds, 20, 100.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._rebalance(model, contribution=1000.0, mode="buy_only")

        rows = self._by_name(result)
        # L'azionario e' sopra peso: comprarne altro allontanerebbe dall'obiettivo.
        # Comprare "in proporzione ai pesi" ne comprerebbe 600, e sarebbe sbagliato.
        self.assertEqual(rows["Azionario"].delta_value, 0.0)
        self.assertAlmostEqual(rows["Obbligazionario"].delta_value, 1000.0, places=2)

    def test_it_gets_closer_to_the_target_than_buying_proportionally(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 80, 100.0)
        self._buy(bonds, 20, 100.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._rebalance(model, contribution=1000.0, mode="buy_only")

        rows = self._by_name(result)
        bond_value = (
            rows["Obbligazionario"].current_value + rows["Obbligazionario"].delta_value
        )
        equity_value = rows["Azionario"].current_value + rows["Azionario"].delta_value
        total = bond_value + equity_value
        # Prima: 80/20 (scostamento 20 punti). Dopo: 72,7/27,3, quindi 12,7 punti.
        # Comprando in proporzione si resterebbe a 80/20, senza avvicinarsi di nulla.
        self.assertAlmostEqual(equity_value / total * 100.0, 72.73, places=1)
        self.assertLess(abs(equity_value / total * 100.0 - 60.0), 20.0)

    def test_a_big_enough_contribution_hits_the_target_exactly(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 80, 100.0)
        self._buy(bonds, 20, 100.0)
        model = self._model({equity: 60, bonds: 40})

        # Con 8.000 in piu' il livello sale tanto da riportare entrambi a bersaglio
        # senza vendere niente: azionario 8.000 su 18.000 non basta... serve che
        # 60% di 18.000 = 10.800 > 8.000, quindi si compra anche l'azionario.
        result = self._rebalance(model, contribution=8000.0, mode="buy_only")

        rows = self._by_name(result)
        total = 18_000.0
        equity_value = rows["Azionario"].current_value + rows["Azionario"].delta_value
        bond_value = (
            rows["Obbligazionario"].current_value + rows["Obbligazionario"].delta_value
        )
        self.assertAlmostEqual(equity_value / total * 100.0, 60.0, places=2)
        self.assertAlmostEqual(bond_value / total * 100.0, 40.0, places=2)
        self.assertAlmostEqual(result.total_buy, 8000.0, places=2)

    def _three_thirds(self) -> str:
        """6.000 / 3.000 / 1.000 con obiettivo un terzo ciascuno. Torna il modello."""
        first = self._card("IE00B4L5Y983", "Primo", price=100.0)
        second = self._card("IE00BDBRDM35", "Secondo", price=100.0)
        third = self._card("IE00BK5BQT80", "Terzo", price=100.0)
        self._buy(first, 60, 100.0)
        self._buy(second, 30, 100.0)
        self._buy(third, 10, 100.0)
        return self._model({first: 100 / 3, second: 100 / 3, third: 100 / 3})

    def test_a_small_contribution_goes_all_to_the_neediest(self) -> None:
        """Non si divide il versamento fra tutti: si colma il buco piu' profondo."""
        model = self._three_thirds()

        result = self._rebalance(model, contribution=1200.0, mode="buy_only")

        rows = self._by_name(result)
        self.assertEqual(rows["Primo"].delta_value, 0.0)
        # Tutto al Terzo: anche portandolo a 2.200 resta il piu' indietro
        # (19,6% contro il 26,8% del Secondo), quindi dargli tutto e' ancora la
        # mossa che avvicina di piu'. Il Secondo comincia a ricevere solo quando
        # il Terzo lo ha raggiunto: e' il senso del livellamento.
        self.assertEqual(rows["Secondo"].delta_value, 0.0)
        self.assertAlmostEqual(rows["Terzo"].delta_value, 1200.0, places=2)
        self.assertAlmostEqual(result.total_buy, 1200.0, places=2)

    def test_a_bigger_contribution_starts_sharing(self) -> None:
        model = self._three_thirds()

        # Con 3.000 il Terzo raggiunge il Secondo (entrambi a 3.500) e da li' in
        # poi salgono insieme: 2.500 al Terzo, 500 al Secondo, niente al Primo.
        result = self._rebalance(model, contribution=3000.0, mode="buy_only")

        rows = self._by_name(result)
        self.assertEqual(rows["Primo"].delta_value, 0.0)
        self.assertAlmostEqual(rows["Terzo"].delta_value, 2500.0, places=2)
        self.assertAlmostEqual(rows["Secondo"].delta_value, 500.0, places=2)
        self.assertAlmostEqual(result.total_buy, 3000.0, places=2)

    def test_a_position_outside_the_model_is_left_alone(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        stray = self._card("IE00BK5BQT80", "Fuori dal modello", price=100.0)
        self._buy(equity, 90, 100.0)
        self._buy(stray, 10, 100.0)
        model = self._model({equity: 100})

        result = self._rebalance(model, contribution=500.0, mode="buy_only")

        rows = self._by_name(result)
        # Non si vende, quindi resta: ma non lo si compra, e lo si dice.
        self.assertEqual(rows["Fuori dal modello"].delta_value, 0.0)
        self.assertTrue(any("Fuori dal modello" in w for w in result.warnings))

    def test_without_new_money_there_is_nothing_to_do(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 80, 100.0)
        self._buy(bonds, 20, 100.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._rebalance(model, contribution=0.0, mode="buy_only")

        # Senza vendere e senza versare non si puo' riallineare nulla: e' onesto
        # dire zero, non inventare un'operazione.
        self.assertEqual(result.total_buy, 0.0)
        self.assertEqual(result.total_sell, 0.0)
        # Ma lo scostamento si vede lo stesso: e' la ragione per cui si guarda.
        self.assertEqual(result.max_drift_pct, 20.0)


class RefusalTests(RebalanceTestCase):
    def test_an_unvalued_position_refuses_the_advice(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        # Nessun prezzo in cache: il controvalore non esiste.
        mystery = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IE00BK5BQT80",
                    "primary_identifier_type": "isin",
                    "instrument_type": "etf",
                    "isin": "IE00BK5BQT80",
                    "name": "Senza prezzo",
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        self._buy(equity, 80, 100.0)
        self._buy(mystery, 20, 100.0)
        model = self._model({equity: 60, mystery: 40})

        # Escludere la posizione falserebbe *tutti* i pesi, e un peso sbagliato
        # porta a comprare la cosa sbagliata: meglio nessun consiglio.
        with self.assertRaises(RebalanceError):
            self._rebalance(model)

    def test_a_model_by_shares_has_no_target_weights(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(equity, 80, 100.0)
        model = self._model({equity: 100})
        self._follow(model)
        # Associato quand'era a pesi, poi passato a quote: il legame resta, i pesi no.
        with get_connection() as connection:
            connection.execute(
                "UPDATE portfolios SET allocation_mode = 'shares' WHERE id = ?",
                (model,),
            )
            connection.commit()

        with self.assertRaisesRegex(ServiceError, "a quote"):
            self.service.build(self.user_id, self.portfolio_id)

    def test_a_real_portfolio_cannot_be_a_model(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(equity, 80, 100.0)
        other = self.portfolios.create(
            self.user_id, PortfolioCreateRequest(name="Altro reale", kind="real")
        ).id

        with self.assertRaises(ServiceError):
            self._rebalance(other)

    def test_without_an_associated_model_there_is_no_advice(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(equity, 80, 100.0)

        with self.assertRaisesRegex(ServiceError, "modello obiettivo"):
            self.service.build(self.user_id, self.portfolio_id)
        with self.assertRaises(NotFoundError):
            self.service.build(self.user_id, "portafoglio-inesistente")

    def test_a_negative_contribution_is_refused(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(equity, 80, 100.0)
        model = self._model({equity: 100})

        with self.assertRaises(RebalanceError):
            self._rebalance(model, contribution=-500.0)


if __name__ == "__main__":
    unittest.main()


class CategoryTargetTests(CategoryTargetFixture):
    """Un target per categorie si insegue come un modello a strumenti.

    Prima il riallineamento capiva solo i modelli a strumenti: con un target per
    categorie associato, Pesi e target mostrava gli scostamenti e il pannello delle
    azioni chiedeva un altro modello. Ora leggono lo stesso target.
    """

    def test_rebalance_and_weights_comparison_measure_the_same_distance(self) -> None:
        equity, bonds = self._two_funds()
        model_id = self._target(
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

        result = self.service.build(self.user_id, self.portfolio_id)
        comparison = get_comparison(self.user_id, self.portfolio_id)

        self.assertEqual(result.model_id, model_id)
        self.assertEqual(result.model_kind, "categories")
        rows = {row.card_id: row for row in result.rows}
        self.assertEqual(rows[equity].target_weight_pct, 60.0)
        self.assertEqual(rows[equity].delta_value, -2000.0)
        self.assertEqual(rows[bonds].delta_value, 2000.0)
        for row in comparison.rows:
            if row.kind == "instrument":
                self.assertAlmostEqual(row.delta_value, rows[row.id].delta_value)

    def test_the_free_share_follows_the_current_mix(self) -> None:
        equity, bonds = self._two_funds()
        other = self._card("IE00BKM4GZ66", "Emergenti", price=100.0)
        self._buy(other, 20, 100.0)  # Azionario 8.000 + 2.000, in rapporto 4 a 1
        self._target(
            [
                {"category_id": "equity", "weight_pct": 60},
                {
                    "category_id": "bonds",
                    "weight_pct": 40,
                    "instruments": [{"card_id": bonds, "weight_pct": 100}],
                },
            ],
            {equity: "equity", other: "equity", bonds: "bonds"},
        )

        rows = {
            row.card_id: row
            for row in self.service.build(self.user_id, self.portfolio_id).rows
        }

        # Il 60% libero dell'azionario si divide fra i due posseduti come oggi: 4 a 1.
        self.assertEqual(rows[equity].target_weight_pct, 48.0)
        self.assertEqual(rows[other].target_weight_pct, 12.0)
        self.assertEqual(rows[bonds].target_weight_pct, 40.0)

    def test_a_free_share_with_nothing_to_buy_is_refused(self) -> None:
        equity, bonds = self._two_funds()
        self._target(
            [
                {
                    "category_id": "equity",
                    "weight_pct": 60,
                    "instruments": [{"card_id": equity, "weight_pct": 100}],
                },
                {"category_id": "bonds", "weight_pct": 30},
                {"category_id": "commodities", "weight_pct": 10},
            ],
            {equity: "equity", bonds: "bonds"},
        )

        with self.assertRaisesRegex(ServiceError, r"Materie prime \(10,00%\)"):
            self.service.build(self.user_id, self.portfolio_id)

    def test_a_holding_without_a_category_is_refused(self) -> None:
        _equity, bonds = self._two_funds()
        self._target(
            [
                {"category_id": "equity", "weight_pct": 60},
                {
                    "category_id": "bonds",
                    "weight_pct": 40,
                    "instruments": [{"card_id": bonds, "weight_pct": 100}],
                },
            ],
            {bonds: "bonds"},
        )

        with self.assertRaisesRegex(ServiceError, "Da classificare: Azionario"):
            self.service.build(self.user_id, self.portfolio_id)

    def test_a_category_left_out_of_the_target_is_sold_off(self) -> None:
        equity, bonds = self._two_funds()
        self._target(
            [
                {
                    "category_id": "equity",
                    "weight_pct": 100,
                    "instruments": [{"card_id": equity, "weight_pct": 100}],
                }
            ],
            {equity: "equity", bonds: "bonds"},
        )

        rows = {
            row.card_id: row
            for row in self.service.build(self.user_id, self.portfolio_id).rows
        }

        self.assertFalse(rows[bonds].in_model)
        self.assertEqual(rows[bonds].delta_value, -2000.0)

    def test_the_entry_plan_follows_the_same_target(self) -> None:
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

        plan = self.service.entry_plan(
            self.user_id, self.portfolio_id, amount=10000.0, instalments=2, months=1
        )

        self.assertEqual(plan.model_kind, "categories")
        self.assertEqual(plan.final_drift_pct, 0.0)
        self.assertEqual(plan.invested, 10000.0)


class CashRowTests(CashFixture):
    """La liquidita' del conto e' una riga del portafoglio, con il suo obiettivo.

    Entra nei pesi solo se il conto e' di quel portafoglio soltanto; non si compra
    ne' si vende: cambia di quanto spendono le altre operazioni.
    """

    def test_the_comparison_counts_the_cash_of_a_dedicated_account(self) -> None:
        self._setup()
        comparison = get_comparison(self.user_id, self.portfolio_id)

        self.assertTrue(comparison.cash_included)
        self.assertEqual(comparison.cash_value, 5000.0)
        self.assertEqual(comparison.total_market_value, 15000.0)
        cash = next(r for r in comparison.rows if r.is_cash)
        self.assertEqual(cash.id, "liquidita")
        self.assertEqual(cash.category_id, "cash")
        self.assertAlmostEqual(cash.portfolio_pct, 100 / 3, places=6)
        category = next(r for r in comparison.rows if r.id == "cash")
        self.assertEqual(category.target_pct, 10.0)
        self.assertAlmostEqual(category.actual_pct, 100 / 3, places=6)
        self.assertEqual(category.status, "no_band")

    def test_a_full_rebalance_moves_the_excess_cash_into_instruments(self) -> None:
        equity, bonds = self._setup()
        result = self.service.build(self.user_id, self.portfolio_id)

        rows = {row.card_id: row for row in result.rows}
        self.assertEqual(result.future_total_value, 15000.0)
        self.assertEqual(rows[equity].delta_value, 1000.0)
        self.assertEqual(rows[bonds].delta_value, 2500.0)
        self.assertTrue(rows["liquidita"].is_cash)
        self.assertIsNone(rows["liquidita"].suggested_quantity)
        self.assertEqual(rows["liquidita"].delta_value, -3500.0)
        self.assertEqual(result.cash_after, 1500.0)
        self.assertEqual(result.total_buy, 3500.0)
        # A somma zero: gli acquisti sono la liquidita' che scende.
        self.assertAlmostEqual(sum(r.delta_value for r in result.rows), 0.0, places=2)

    def test_buying_spends_the_cash_and_never_buys_it(self) -> None:
        equity, bonds = self._setup()
        result = self.service.build(
            self.user_id, self.portfolio_id, contribution=3500.0, mode="buy_only"
        )

        rows = {row.card_id: row for row in result.rows}
        self.assertEqual(result.future_total_value, 15000.0)
        self.assertEqual(rows[equity].delta_value, 1000.0)
        self.assertEqual(rows[bonds].delta_value, 2500.0)
        self.assertEqual(result.cash_after, 1500.0)
        self.assertFalse(any("supera la liquidità" in w for w in result.warnings))

    def test_a_contribution_above_the_cash_is_flagged(self) -> None:
        self._setup()
        result = self.service.build(
            self.user_id, self.portfolio_id, contribution=6000.0, mode="buy_only"
        )
        self.assertTrue(any("supera la liquidità" in w for w in result.warnings))
        self.assertLess(result.cash_after, 0)

    def test_a_shared_account_keeps_its_cash_out_of_the_weights(self) -> None:
        account_id = self._with_account()
        equity, bonds = self._two_funds()
        self._target_with_cash(equity, bonds)
        other = self.portfolios.create(
            self.user_id, PortfolioCreateRequest(name="Altro", kind="real")
        ).id
        self.portfolios.update(
            self.user_id, other, PortfolioUpdateRequest(account_id=account_id)
        )

        comparison = get_comparison(self.user_id, self.portfolio_id)
        self.assertFalse(comparison.cash_included)
        self.assertEqual(comparison.cash_value, 5000.0)
        self.assertEqual(comparison.total_market_value, 10000.0)
        self.assertFalse(any(r.is_cash and r.market_value for r in comparison.rows))
        self.assertTrue(
            any("anche ad altri portafogli" in w for w in comparison.warnings)
        )
        # La quota di Liquidita' non ha niente da riempire: il messaggio dice perche'.
        with self.assertRaises(ServiceError) as raised:
            self.service.build(self.user_id, self.portfolio_id)
        self.assertIn("anche ad altri portafogli", str(raised.exception))

    def test_a_negative_balance_stays_out_with_a_warning(self) -> None:
        self._setup(opening=0.0)
        comparison = get_comparison(self.user_id, self.portfolio_id)
        self.assertFalse(comparison.cash_included)
        self.assertEqual(comparison.total_market_value, 10000.0)
        self.assertTrue(any("è negativo" in w for w in comparison.warnings))

    def test_the_cash_can_be_named_in_the_target(self) -> None:
        self._with_account()
        equity, bonds = self._two_funds()
        model_id = self._target_with_cash(
            equity, bonds, [{"card_id": "liquidita", "weight_pct": 100}]
        )
        from app.services.target_models import get_target_model

        model = get_target_model(self.user_id, model_id)
        self.assertEqual(model.categories[2].instruments[0].card_id, "liquidita")
        self.assertIn("liquidita", model.instrument_names)
        result = self.service.build(self.user_id, self.portfolio_id)
        self.assertEqual(result.cash_after, 1500.0)

    def test_the_cash_belongs_only_to_the_cash_category(self) -> None:
        with self.assertRaises(ValueError):
            TargetModelValues(
                name="Sbagliato",
                categories=[
                    {
                        "category_id": "equity",
                        "weight_pct": 100,
                        "instruments": [{"card_id": "liquidita", "weight_pct": 10}],
                    }
                ],
            )

    def test_the_entry_plan_spends_the_cash_without_growing_the_total(self) -> None:
        self._setup()
        plan = self.service.entry_plan(
            self.user_id, self.portfolio_id, amount=3500.0, instalments=3, months=2
        )
        self.assertEqual(plan.future_total_value, 15000.0)
        self.assertEqual(plan.invested, 3500.0)
        self.assertEqual(plan.final_drift_pct, 0.0)


class ModelBandTests(CategoryTargetFixture):
    """Le bande del target fanno da innesco: dentro tutte, non c'e' niente da fare."""

    def _banded(self, band: dict) -> tuple[str, str]:
        equity, bonds = self._two_funds()  # 80% / 20%
        self._target(
            [
                {
                    "category_id": "equity",
                    "weight_pct": 75,
                    "instruments": [{"card_id": equity, "weight_pct": 100}],
                    **band,
                },
                {
                    "category_id": "bonds",
                    "weight_pct": 25,
                    "instruments": [{"card_id": bonds, "weight_pct": 100}],
                    **band,
                },
            ],
            {equity: "equity", bonds: "bonds"},
        )
        return equity, bonds

    def test_inside_every_band_there_is_nothing_to_do(self) -> None:
        self._banded({"tolerance_pp": 6})
        result = self.service.build(self.user_id, self.portfolio_id, model_bands=True)
        self.assertTrue(result.model_has_bands)
        self.assertTrue(result.within_band)
        self.assertEqual(result.total_buy, 0.0)
        self.assertTrue(any("bande del modello" in w for w in result.warnings))

    def test_the_relative_band_can_be_the_one_that_triggers(self) -> None:
        # ±6 p.p. assoluti, ma il 10% di 25 e' ±2,5: Obbligazionario al 20% e' fuori.
        # Sull'Azionario il 10% di 75 e' ±7,5: vale l'assoluta, e l'80% e' dentro.
        self._banded({"tolerance_pp": 6, "tolerance_rel_pct": 10})
        result = self.service.build(self.user_id, self.portfolio_id, model_bands=True)
        self.assertFalse(result.within_band)
        self.assertIn("Obbligazionario", result.outside_band)
        self.assertEqual(result.total_buy, 500.0)

    def test_without_the_option_the_model_bands_do_not_decide(self) -> None:
        self._banded({"tolerance_pp": 6})
        result = self.service.build(self.user_id, self.portfolio_id)
        self.assertTrue(result.model_has_bands)
        self.assertFalse(result.model_bands)
        self.assertFalse(result.within_band)

    def test_a_contribution_is_invested_even_inside_the_bands(self) -> None:
        self._banded({"tolerance_pp": 6})
        result = self.service.build(
            self.user_id,
            self.portfolio_id,
            contribution=1000.0,
            mode="buy_only",
            model_bands=True,
        )
        self.assertFalse(result.within_band)
        self.assertEqual(result.invested, 1000.0)


class EquivalentGroupRebalanceTests(CategoryTargetFixture):
    """Un gruppo di strumenti equivalenti si riallinea come una posizione sola.

    Due ETF MSCI World: A comprato a 80 (in guadagno del 25%), B comprato dopo a
    120 (in perdita). Valgono entrambi 100 oggi.
    """

    def setUp(self) -> None:
        super().setUp()
        self.a = self._card("IE00B4L5Y983", "World A", price=100.0)
        self.b = self._card("IE00BJ0KDQ92", "World B", price=100.0)
        self.bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy_on(self.a, 40, 80.0, dt.date(2026, 1, 10))
        self._buy_on(self.b, 40, 120.0, dt.date(2026, 1, 20))
        self._buy_on(self.bonds, 20, 100.0, dt.date(2026, 1, 20))
        self.group = save_group(
            self.user_id,
            EquivalentGroupValues(name="MSCI World", card_ids=[self.a, self.b]),
        ).id

    def _buy_on(self, card_id, quantity, price, day) -> None:
        self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=day,
                quantity=quantity,
                price=price,
            ),
        )

    def _equity(self, weight: float) -> None:
        self._target(
            [
                {
                    "category_id": "equity",
                    "weight_pct": weight,
                    "instruments": [{"card_id": self.group, "weight_pct": 100}],
                },
                {
                    "category_id": "bonds",
                    "weight_pct": 100 - weight,
                    "instruments": [{"card_id": self.bonds, "weight_pct": 100}],
                },
            ],
            {self.a: "equity", self.b: "equity", self.bonds: "bonds"},
        )

    def _row(self, result, card_id):
        return next(row for row in result.rows if row.card_id == card_id)

    def test_the_group_is_one_row_and_matches_the_comparison(self) -> None:
        self._equity(60)
        result = self.service.build(self.user_id, self.portfolio_id)
        self.assertNotIn(self.a, {row.card_id for row in result.rows})
        row = self._row(result, self.group)
        self.assertTrue(row.is_group)
        self.assertEqual(row.card_name, "MSCI World")
        self.assertEqual(row.current_value, 8000.0)
        self.assertEqual(row.delta_value, -2000.0)
        self.assertEqual([m.card_id for m in row.members], [self.a, self.b])
        comparison = get_comparison(self.user_id, self.portfolio_id)
        group = next(r for r in comparison.rows if r.id == self.group)
        self.assertAlmostEqual(group.delta_value, row.delta_value)

    def test_a_sale_starts_from_the_least_taxed_member(self) -> None:
        self._equity(60)
        row = self._row(self.service.build(self.user_id, self.portfolio_id), self.group)
        self.assertEqual([leg.card_id for leg in row.legs], [self.b])
        self.assertEqual(row.legs[0].suggested_quantity, -20.0)
        self.assertEqual(row.suggested_quantity, -20.0)
        self.assertLess(row.legs[0].unrealized_gain_pct, 0)
        self.assertIsNone(row.sell_card_id)

    def test_a_chosen_member_is_sold_first(self) -> None:
        self._equity(60)
        result = self.service.build(self.user_id, self.portfolio_id, sell_with=[self.a])
        row = self._row(result, self.group)
        self.assertEqual(row.sell_card_id, self.a)
        self.assertEqual([leg.card_id for leg in row.legs], [self.a])

    def test_a_large_sale_is_split_and_says_so(self) -> None:
        self._equity(20)  # da 8.000 a 2.000: B (4.000) per intero, poi 2.000 di A
        result = self.service.build(self.user_id, self.portfolio_id)
        row = self._row(result, self.group)
        self.assertEqual(
            [(leg.card_id, leg.delta_value) for leg in row.legs],
            [(self.b, -4000.0), (self.a, -2000.0)],
        )
        self.assertIsNone(row.suggested_quantity)
        self.assertEqual(row.effective_value, -6000.0)
        self.assertTrue(any("si divide su 2 strumenti" in w for w in result.warnings))

    def test_buys_go_to_the_last_purchase_or_to_the_chosen_member(self) -> None:
        self._equity(90)
        result = self.service.build(
            self.user_id, self.portfolio_id, contribution=1000.0, mode="buy_only"
        )
        row = self._row(result, self.group)
        self.assertEqual((row.buy_card_id, row.buy_reason), (self.b, "last_purchase"))
        self.assertEqual([leg.card_id for leg in row.legs], [self.b])
        chosen = self._row(
            self.service.build(
                self.user_id,
                self.portfolio_id,
                contribution=1000.0,
                mode="buy_only",
                buy_with=[self.a],
            ),
            self.group,
        )
        self.assertEqual((chosen.buy_card_id, chosen.buy_reason), (self.a, "chosen"))
        self.assertEqual([leg.card_id for leg in chosen.legs], [self.a])
        self.assertEqual(chosen.suggested_quantity, 10.0)

    def test_a_member_not_yet_held_gets_a_quantity_from_its_price(self) -> None:
        c = self._card("IE00BFY0GT14", "World C", price=50.0)
        save_group(
            self.user_id,
            EquivalentGroupUpdate(
                name="MSCI World",
                card_ids=[self.a, self.b, c],
                expected_revision=1,
            ),
            self.group,
        )
        self._equity(90)
        row = self._row(
            self.service.build(
                self.user_id,
                self.portfolio_id,
                contribution=1000.0,
                mode="buy_only",
                whole_quantities=True,
                buy_with=[c],
            ),
            self.group,
        )
        self.assertEqual(row.legs[0].card_id, c)
        self.assertEqual(row.legs[0].suggested_quantity, 20.0)
        self.assertEqual(row.legs[0].last_price, 50.0)

    def test_choices_must_be_members_one_per_group(self) -> None:
        self._equity(60)
        with self.assertRaisesRegex(ServiceError, "non fa parte"):
            self.service.build(self.user_id, self.portfolio_id, buy_with=[self.bonds])
        with self.assertRaisesRegex(ServiceError, "un solo strumento"):
            self.service.build(
                self.user_id, self.portfolio_id, sell_with=[self.a, self.b]
            )

    def test_the_entry_plan_buys_the_proposed_member(self) -> None:
        self._equity(90)
        plan = self.service.entry_plan(self.user_id, self.portfolio_id, 1000.0)
        buy = next(b for b in plan.steps[0].buys if b.card_id == self.group)
        self.assertEqual((buy.buy_card_id, buy.buy_card_name), (self.b, "World B"))
