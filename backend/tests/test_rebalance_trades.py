"""Da euro a quote eseguibili: quantita' suggerite, commissioni e quote intere (services/rebalance_trades.py)."""

from __future__ import annotations

import itertools
import unittest

from _portfolio_support import RebalanceTestCase
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.schemas.accounts import AccountCreateRequest
from app.schemas.portfolio import (
    PortfolioUpdateRequest,
)
from app.services.accounts import AccountService


class SuggestedQuantityTests(RebalanceTestCase):
    """La quantita' indicativa era `delta / last_price`: euro diviso valuta estera.

    Nessuno se n'era accorto perche' il numero sembrava plausibile. Su Microsoft
    sbagliava del 14% (il cambio USD); su un'obbligazione, che quota in corso, di cento
    volte. L'invariante che la inchioda e' semplice: **la quantita' suggerita, comprata
    al prezzo con cui abbiamo valorizzato la posizione, deve costare esattamente il
    delta in euro**.
    """

    def _foreign_card(self, isin: str, name: str, price: float, currency: str) -> str:
        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": isin,
                    "primary_identifier_type": "isin",
                    "instrument_type": "stock",
                    "isin": isin,
                    "name": name,
                    "currency": currency,
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        upsert_prices(
            "morningstar",
            isin,
            [
                {
                    "trade_date": "2026-01-30",
                    "close": price,
                    "adj_close": price,
                    "fetched_at": "2026-01-30T00:00:00Z",
                }
            ],
        )
        return card_id

    def _bond_card(self, isin: str, name: str, corso: float) -> str:
        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": isin,
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": isin,
                    "name": name,
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                    "maturity_date": "2035-01-01",
                }
            )["id"]
        )
        upsert_prices(
            "morningstar",
            isin,
            [
                {
                    "trade_date": "2026-01-30",
                    "close": corso,
                    "adj_close": corso,
                    "fetched_at": "2026-01-30T00:00:00Z",
                }
            ],
        )
        return card_id

    def _usd_rate(self, rate: float) -> None:
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": "2026-01-30",
                    "close": rate,
                    "adj_close": rate,
                    "fetched_at": "2026-01-30T00:00:00Z",
                }
            ],
        )

    def _unit_value(self, result, name: str) -> float:
        position = next(
            p
            for p in self.transactions.performance(
                self.user_id, self.portfolio_id
            ).positions
            if p.card_name == name
        )
        return (position.market_value or 0.0) / position.quantity

    def test_the_suggested_quantity_costs_exactly_the_delta(self) -> None:
        # Un titolo in dollari: il delta e' in euro, il prezzo in dollari. Dividere l'uno
        # per l'altro sbagliava esattamente del cambio.
        self._usd_rate(0.8746)
        euro = self._card("IE00B4L5Y983", "Azionario euro", price=100.0)
        usd = self._foreign_card(
            "US5949181045", "Microsoft", price=385.10, currency="USD"
        )
        self._buy(euro, 100, 100.0)
        self._buy(usd, 10, 385.10)
        model = self._model({euro: 50, usd: 50})

        row = self._by_name(self._rebalance(model))["Microsoft"]
        unit_value = self._unit_value(row, "Microsoft")

        self.assertIsNotNone(row.suggested_quantity)
        # L'invariante: quantita' x valore unitario in euro = delta in euro.
        self.assertAlmostEqual(
            row.suggested_quantity * unit_value, row.delta_value, places=1
        )
        # E il prezzo mostrato resta quello di quotazione, in dollari.
        self.assertAlmostEqual(row.last_price or 0, 385.10)

    def test_a_bond_quantity_is_the_nominal_not_the_price(self) -> None:
        # Le obbligazioni quotano in corso: 98,5 vuol dire il 98,5% del nominale. Per
        # investirci 10.000 euro servono ~10.152 di nominale, non 101.
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bond = self._bond_card("IT0005001234", "BTP 2035", corso=98.5)
        self._buy(equity, 200, 100.0)  # 20.000 euro
        self._buy(bond, 10000, 98.5)  # 9.850 euro di controvalore
        model = self._model({equity: 50, bond: 50})

        row = self._by_name(self._rebalance(model))["BTP 2035"]

        self.assertGreater(row.delta_value, 0)  # il bond e' sotto peso
        # Il nominale da comprare: delta / (corso/100). Con l'errore era 100 volte meno.
        expected = row.delta_value / (98.5 / 100.0)
        self.assertAlmostEqual(row.suggested_quantity or 0, expected, places=0)
        self.assertGreater(row.suggested_quantity or 0, row.delta_value)

    def test_a_position_not_yet_held_has_no_suggested_quantity(self) -> None:
        # Senza posizione non c'e' un valore unitario da cui ricavare la quantita':
        # meglio nessun numero che uno inventato.
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 100, 100.0)
        model = self._model({equity: 60, bonds: 40})

        row = self._by_name(self._rebalance(model))["Obbligazionario"]

        self.assertGreater(row.delta_value, 0)
        self.assertIsNone(row.suggested_quantity)


class BrokerCostTests(RebalanceTestCase):
    """Il consiglio deve essere eseguibile: e' questo che cambia quando l'intermediario
    dichiara quanto costa un eseguito."""

    def setUp(self) -> None:
        super().setUp()
        self.accounts = AccountService()

    def _with_broker(self, **costs) -> None:
        """Collega il portafoglio a un intermediario che dichiara i suoi costi."""
        account_id = self.accounts.create(
            self.user_id,
            AccountCreateRequest(name="Broker", opening_balance=0, **costs),
        ).id
        self.portfolios.update(
            self.user_id,
            self.portfolio_id,
            PortfolioUpdateRequest(account_id=account_id),
        )

    def _two_funds(self) -> tuple[str, str, str]:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 80, 100.0)
        self._buy(bonds, 20, 100.0)
        return equity, bonds, self._model({equity: 60, bonds: 40})

    # -- il versamento comprende le commissioni ------------------------

    def test_the_contribution_pays_for_the_instruments_and_the_commissions(
        self,
    ) -> None:
        """La proprieta' che regge tutto: quello che compri piu' quello che paghi al
        broker fa esattamente quello che hai versato. Altrimenti il consiglio non si
        potrebbe eseguire -- in cassa servirebbe piu' di quanto hai."""
        self._with_broker(fee_fixed=5.0)
        _, _, model = self._two_funds()

        result = self._rebalance(model, contribution=5000.0, mode="buy_only")

        self.assertGreater(result.total_commission, 0)
        self.assertAlmostEqual(
            result.invested + result.total_commission + result.residual_cash,
            result.contribution,
            places=2,
        )
        self.assertLess(result.invested, result.contribution)

    def test_without_a_broker_nothing_changes(self) -> None:
        """Un portafoglio senza conto collegato non ha costi noti, e la app non se li
        inventa: si comporta esattamente come prima."""
        _, _, model = self._two_funds()

        result = self._rebalance(model, contribution=5000.0, mode="buy_only")

        self.assertEqual(result.total_commission, 0.0)
        self.assertEqual(result.invested, 5000.0)
        self.assertEqual(result.residual_cash, 0.0)

    def test_an_unconfigured_account_costs_nothing_either(self) -> None:
        self._with_broker()  # conto collegato, ma senza commissioni dichiarate
        _, _, model = self._two_funds()

        result = self._rebalance(model, contribution=5000.0, mode="buy_only")

        self.assertEqual(result.total_commission, 0.0)
        self.assertEqual(result.invested, 5000.0)
        self.assertTrue(any("non entrano nel conto" in note for note in result.notes))

    # -- la banda di tolleranza ----------------------------------------

    def test_inside_the_band_the_advice_is_to_do_nothing(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        # 62/38 contro un obiettivo 60/40: due punti di scostamento.
        self._buy(equity, 62, 100.0)
        self._buy(bonds, 38, 100.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._build(model, tolerance_pct=5.0)

        self.assertTrue(result.within_band)
        self.assertEqual(result.total_buy, 0.0)
        self.assertEqual(result.total_sell, 0.0)
        self.assertTrue(all(row.delta_value == 0 for row in result.rows))
        self.assertTrue(
            any("dentro la banda" in warning for warning in result.warnings)
        )

    def test_outside_the_band_the_operations_come_back(self) -> None:
        _, _, model = self._two_funds()  # 80/20 contro 60/40: venti punti

        result = self._build(model, tolerance_pct=5.0)

        self.assertFalse(result.within_band)
        self.assertGreater(result.total_buy, 0.0)

    def test_a_contribution_is_invested_even_inside_the_band(self) -> None:
        """La banda dice se c'e' da riallineare, non se investire: i soldi in cassa non
        aspettano che lo scostamento cresca."""
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        self._buy(equity, 62, 100.0)
        self._buy(bonds, 38, 100.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._build(
            model,
            contribution=1000.0,
            mode="buy_only",
            tolerance_pct=5.0,
        )

        self.assertFalse(result.within_band)
        self.assertAlmostEqual(result.invested, 1000.0, places=2)

    # -- accorpamento dei micro-acquisti -------------------------------

    def test_a_purchase_that_does_not_repay_its_commission_is_merged_away(self) -> None:
        """Con un broker caro e un versamento piccolo, comprare qualche decina di euro
        del secondo strumento vorrebbe dire regalare il 7% al broker. Quei soldi vanno
        tutti a chi e' piu' indietro."""
        self._with_broker(fee_fixed=2.95)
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        # 58/42 contro 60/40: al secondo strumento toccherebbero pochi euro.
        self._buy(equity, 58, 100.0)
        self._buy(bonds, 42, 100.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._build(
            model,
            contribution=200.0,
            mode="buy_only",
        )

        buys = [row for row in result.rows if row.delta_value > 0]
        self.assertEqual(len(buys), 1)  # un solo acquisto, non due micro-acquisti
        self.assertEqual(buys[0].card_name, "Azionario")
        # E il versamento resta interamente investito, al netto della commissione.
        self.assertAlmostEqual(
            result.invested + result.total_commission + result.residual_cash,
            200.0,
            places=2,
        )

    def test_the_last_purchase_is_made_even_if_it_is_expensive(self) -> None:
        """Se resta un solo strumento lo si compra comunque: non comprare niente non e'
        un'alternativa migliore, e il versamento va investito."""
        self._with_broker(fee_fixed=2.95)
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(equity, 10, 100.0)
        model = self._model({equity: 100})

        result = self._build(model, contribution=30.0, mode="buy_only")

        buys = [row for row in result.rows if row.delta_value > 0]
        self.assertEqual(len(buys), 1)
        self.assertGreater(result.total_commission, 0)
        # E lo dice: quella commissione pesa piu' del dieci per cento.
        self.assertGreater(buys[0].fee_incidence_pct or 0, 10.0)

    # -- quantita' intere ----------------------------------------------

    def test_a_broker_without_fractions_rounds_down_and_declares_the_change(
        self,
    ) -> None:
        self._with_broker(fractional_shares=False)
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(equity, 10, 100.0)
        model = self._model({equity: 100})

        result = self._build(model, contribution=350.0, mode="buy_only")

        row = result.rows[0]
        self.assertEqual(
            row.suggested_quantity, 3.0
        )  # non 3,5: le frazioni non si comprano
        self.assertEqual(row.effective_value, 300.0)
        self.assertEqual(row.residual, 50.0)
        self.assertEqual(result.invested, 300.0)
        self.assertEqual(
            result.residual_cash, 50.0
        )  # il resto torna in cassa, e si dice
        self.assertTrue(any("in cassa" in warning for warning in result.warnings))

    def test_fractions_stay_fractional_when_the_broker_allows_them(self) -> None:
        self._with_broker(fractional_shares=True)
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(equity, 10, 100.0)
        model = self._model({equity: 100})

        result = self._build(model, contribution=350.0, mode="buy_only")

        self.assertEqual(result.rows[0].suggested_quantity, 3.5)
        self.assertEqual(result.residual_cash, 0.0)

    # -- i lotti minimi delle obbligazioni -----------------------------

    def _bond(self, isin: str, name: str, price: float, min_lot: float | None) -> str:
        """Un'obbligazione quota in CORSO: 100 vuol dire il 100% del nominale, e la
        quantita' e' il nominale, non un numero di pezzi."""
        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": isin,
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": isin,
                    "name": name,
                    "currency": "EUR",
                    "issuer_type": "government",
                    "min_lot": min_lot,
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        upsert_prices(
            "morningstar",
            isin,
            [
                {
                    "trade_date": "2026-01-30",
                    "close": price,
                    "adj_close": price,
                    "fetched_at": "2026-01-30T00:00:00Z",
                }
            ],
        )
        return card_id

    def test_a_bond_is_bought_in_multiples_of_its_lot(self) -> None:
        # Corso 100: un nominale di 1.000 costa 1.000 euro.
        bond = self._bond("IT0005425233", "BTP", price=100.0, min_lot=1000)
        self._buy(bond, 1000, 100.0)
        model = self._model({bond: 100})

        result = self._build(model, contribution=2500.0, mode="buy_only")

        row = result.rows[0]
        self.assertEqual(row.suggested_quantity, 2000.0)  # non 2.500: si va a lotti
        self.assertEqual(row.effective_value, 2000.0)
        self.assertEqual(row.residual, 500.0)
        self.assertEqual(result.residual_cash, 500.0)

    def test_without_a_declared_lot_nothing_changes(self) -> None:
        """La app non indovina un taglio che non le hai detto: resta come prima."""
        bond = self._bond("IT0005425233", "BTP", price=100.0, min_lot=None)
        self._buy(bond, 1000, 100.0)
        model = self._model({bond: 100})

        result = self._build(model, contribution=2500.0, mode="buy_only")

        self.assertEqual(result.rows[0].suggested_quantity, 2500.0)
        self.assertEqual(result.residual_cash, 0.0)

    def test_a_purchase_too_small_for_one_lot_is_merged_away(self) -> None:
        """Un acquisto da 400 euro su un titolo dal taglio 1.000 non e' un'operazione
        piccola: e' impossibile. Quei soldi devono andare da un'altra parte, altrimenti
        il versamento non si spende tutto."""
        bond = self._bond("IT0005425233", "BTP", price=100.0, min_lot=1000)
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(bond, 5000, 100.0)
        self._buy(equity, 50, 100.0)
        # Il modello vuole meta' e meta': all'obbligazione toccherebbero pochi euro.
        model = self._model({bond: 50, equity: 50})

        result = self._build(model, contribution=800.0, mode="buy_only")

        rows = self._by_name(result)
        self.assertEqual(rows["BTP"].delta_value, 0.0)  # non si puo' comprare: si salta
        self.assertEqual(rows["Azionario"].delta_value, 800.0)  # tutto all'azionario
        self.assertAlmostEqual(
            result.invested + result.total_commission + result.residual_cash,
            800.0,
            places=2,
        )

    # -- i certificati si comprano a pezzi ------------------------------

    def _certificate(self, price: float, min_lot: float | None = None) -> str:
        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": "XS2725065580",
                    "primary_identifier_type": "isin",
                    "instrument_type": "certificate",
                    "isin": "XS2725065580",
                    "name": "Certificato",
                    "currency": "EUR",
                    "min_lot": min_lot,
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        upsert_prices(
            "borsaitaliana",
            "XS2725065580",
            [
                {
                    "trade_date": "2026-01-30",
                    "close": price,
                    "adj_close": price,
                    "fetched_at": "2026-01-30T00:00:00Z",
                }
            ],
        )
        return card_id

    def test_a_certificate_is_bought_whole_even_without_a_declared_lot(self) -> None:
        """Dove un'obbligazione resta frazionaria, un certificato no.

        Un nominale si divide, un pezzo no: e' come e' fatto il titolo, non
        un'assunzione sull'intermediario. Senza questa distinzione la app
        consiglierebbe di comprare 24,79 certificati.
        """
        certificate = self._certificate(price=120.9)
        self._buy(certificate, 10, 120.9)
        model = self._model({certificate: 100})

        result = self._build(
            model,
            contribution=3000.0,
            mode="buy_only",
        )

        row = result.rows[0]
        self.assertEqual(row.suggested_quantity, 24.0)  # non 24,81
        self.assertAlmostEqual(row.effective_value, 2901.6, places=2)
        self.assertAlmostEqual(result.residual_cash, 98.4, places=2)

    def test_a_declared_lot_still_wins_on_a_certificate(self) -> None:
        certificate = self._certificate(price=100.0, min_lot=10)
        self._buy(certificate, 10, 100.0)
        model = self._model({certificate: 100})

        result = self._build(
            model,
            contribution=2500.0,
            mode="buy_only",
        )

        self.assertEqual(result.rows[0].suggested_quantity, 20.0)  # non 25
        self.assertEqual(result.residual_cash, 500.0)

    # -- il piano di ingresso ------------------------------------------

    def test_an_indivisible_share_can_push_a_single_instalment_the_wrong_way(
        self,
    ) -> None:
        """Una quota che costa piu' della fetta che le tocca non e' un acquisto piccolo:
        e' un acquisto impossibile. I soldi vanno dove si possono spendere, e per una
        rata lo scostamento puo' persino risalire.

        Non e' un difetto, e' aritmetica -- e va scritto, perche' la monotonia rata dopo
        rata era una proprieta' vera finche' le quantita' erano euro divisibili. Cio' che
        resta vero e' che il piano, nel suo insieme, avvicina all'obiettivo.
        """
        self._with_broker(fractional_shares=False)
        # Una quota da 1.000 euro e una da 10: la prima non entra in una rata piccola.
        big = self._card("IE00B4L5Y983", "Grosso", price=1000.0)
        small = self._card("IE00BDBRDM35", "Piccolo", price=10.0)
        self._buy(big, 8, 1000.0)  # 8.000
        self._buy(small, 200, 10.0)  # 2.000
        model = self._model({big: 50, small: 50})

        plan = self._entry_plan(
            model,
            amount=3000.0,
            instalments=6,
            months=6,
        )

        drifts = [step.max_drift_pct_after for step in plan.steps]
        # Qualche rata allontana: 500 euro non comprano una quota da 1.000.
        self.assertTrue(any(b < a for a, b in itertools.pairwise(drifts)))
        # Ma il piano nel suo insieme avvicina, ed e' questo che deve reggere.
        self.assertLess(plan.final_drift_pct, plan.max_drift_pct)

    def test_the_plan_says_in_euros_how_much_spreading_costs(self) -> None:
        """Finora la app diceva a parole che spalmare non e' gratis. Ora lo dice con un
        numero: sei rate sono sei commissioni, una sola e' una."""
        self._with_broker(fee_fixed=5.0)
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(equity, 10, 100.0)
        model = self._model({equity: 100})

        plan = self._entry_plan(
            model,
            amount=6000.0,
            instalments=6,
            months=6,
        )

        self.assertEqual(plan.single_purchase_commission, 5.0)
        self.assertEqual(plan.total_commission, 30.0)  # 6 rate x 5 €
        self.assertAlmostEqual(
            plan.invested + plan.total_commission, plan.amount, places=2
        )
        self.assertTrue(any("costo certo" in note for note in plan.notes))


class PacModeTests(RebalanceTestCase):
    """La modalita' PAC: rata fissa, quote intere per scelta.

    Le quote intere qui non sono un vincolo del broker ma della modalita':
    valgono anche senza conto collegato, e anche dove il broker vende frazioni.
    Cio' che si investe davvero e' quel che le intere permettono; il resto
    torna in cassa e si somma alla rata del mese dopo.
    """

    def setUp(self) -> None:
        super().setUp()
        self.accounts = AccountService()

    def _with_broker(self, **costs) -> None:
        account_id = self.accounts.create(
            self.user_id,
            AccountCreateRequest(name="Broker", opening_balance=0, **costs),
        ).id
        self.portfolios.update(
            self.user_id,
            self.portfolio_id,
            PortfolioUpdateRequest(account_id=account_id),
        )

    def _pac(self, model_id: str, instalment: float):
        return self._build(
            model_id,
            contribution=instalment,
            mode="buy_only",
            whole_quantities=True,
        )

    def test_whole_quantities_even_without_a_broker(self) -> None:
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(equity, 10, 100.0)
        model = self._model({equity: 100})

        result = self._pac(model, instalment=350.0)
        row = result.rows[0]

        self.assertTrue(result.whole_quantities)
        self.assertEqual(row.suggested_quantity, 3.0)  # non 3,5: quote intere
        self.assertEqual(row.effective_value, 300.0)
        self.assertEqual(result.invested, 300.0)
        self.assertEqual(result.residual_cash, 50.0)
        self.assertTrue(any("mese prossimo" in w for w in result.warnings))

    def test_whole_quantities_even_where_the_broker_sells_fractions(self) -> None:
        self._with_broker(fractional_shares=True)
        equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self._buy(equity, 10, 100.0)
        model = self._model({equity: 100})

        result = self._pac(model, instalment=350.0)

        # Senza la modalita' la stessa richiesta darebbe 3,5 quote (c'e' un
        # test apposta): qui le intere sono una scelta, non un vincolo.
        self.assertEqual(result.rows[0].suggested_quantity, 3.0)
        self.assertEqual(result.invested, 300.0)
        self.assertEqual(result.residual_cash, 50.0)

    def test_the_instalment_identity_holds_with_costs(self) -> None:
        """Cio' che compri, piu' il broker, piu' il resto, fa esattamente la rata."""
        self._with_broker(fee_fixed=2.95, fractional_shares=True)
        equity = self._card("IE00B4L5Y983", "Azionario", price=97.0)
        bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=41.0)
        self._buy(equity, 60, 97.0)
        self._buy(bonds, 40, 41.0)
        model = self._model({equity: 60, bonds: 40})

        result = self._pac(model, instalment=500.0)

        self.assertAlmostEqual(
            result.invested + result.total_commission + result.residual_cash,
            500.0,
            places=2,
        )
        # E l'investito e' davvero fatto di quote intere ai prezzi correnti.
        for row in result.rows:
            if row.suggested_quantity:
                self.assertEqual(row.suggested_quantity % 1, 0)


if __name__ == "__main__":
    unittest.main()
