"""Registro delle operazioni di un portafoglio reale: costo medio, proventi, rimborsi, split, trasferimenti e movimenti del conto."""

from __future__ import annotations

import datetime as dt
import unittest
from unittest import mock

import app.services.real_portfolio_transactions as transactions_module
from _portfolio_support import RealPortfolioTestCase
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.schemas.accounts import AccountCreateRequest
from app.schemas.portfolio import PortfolioCreateRequest, PortfolioUpdateRequest
from app.schemas.transactions import TransactionCreateRequest, TransactionUpdateRequest
from app.services.errors import ServiceError


class DividendFeesTests(RealPortfolioTestCase):
    def _dividend(self, amount: float, fees: float = 0.0):
        return self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=self.etf_id,
                type="dividend",
                trade_date=dt.date(2026, 3, 1),
                amount=amount,
                fees=fees,
            ),
        )

    def test_fees_reduce_the_dividend_cash_flow(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        created = self._dividend(amount=50.0, fees=2.0)

        self.assertAlmostEqual(created.amount_eur, 48.0, places=2)

    def test_bond_income_is_counted_as_coupons(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        self._buy(self.bond_id, 5, 1000, 100)
        self._dividend(amount=50.0, fees=2.0)
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=self.bond_id,
                type="dividend",
                trade_date=dt.date(2026, 3, 1),
                amount=20.0,
            ),
        )

        performance = self.service.performance(self.user_id, self.portfolio_id)

        self.assertAlmostEqual(performance.totals.dividends, 68.0, places=2)
        self.assertAlmostEqual(performance.totals.coupons, 20.0, places=2)
        coupons = {p.card_id: p.coupons for p in performance.positions}
        self.assertEqual(coupons, {self.etf_id: 0.0, self.bond_id: 20.0})

    def test_editing_a_dividend_does_not_subtract_fees_twice(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        created = self._dividend(amount=50.0, fees=2.0)

        updated = self.service.update_transaction(
            self.user_id,
            self.portfolio_id,
            created.id,
            TransactionUpdateRequest(note="cedola semestrale"),
        )

        self.assertAlmostEqual(updated.amount_eur, 48.0, places=2)


class WeightedAverageCostTests(RealPortfolioTestCase):
    def test_buy_buy_sell_average_cost(self) -> None:
        # 10 quote a 100 (+5 fee) e 10 quote a 120 (+5 fee): pmc = 110.5
        self._buy(self.etf_id, 5, 10, 100, fees=5)
        self._buy(self.etf_id, 10, 10, 120, fees=5)
        # Vendo 5 quote a 130 con 5 di fee: realizzato = 5*(130-110.5) - 5 = 92.5
        self._sell(self.etf_id, 20, 5, 130, fees=5)

        self._set_price("IE00B4L5Y983", 125)
        performance = self.service.performance(self.user_id, self.portfolio_id)
        self.assertEqual(len(performance.positions), 1)
        position = performance.positions[0]
        self.assertAlmostEqual(position.quantity, 15)
        self.assertAlmostEqual(position.avg_cost or 0, 110.5, places=4)
        self.assertAlmostEqual(position.cost_basis, 1657.5, places=2)
        self.assertAlmostEqual(position.realized_pnl, 92.5, places=2)
        self.assertAlmostEqual(position.market_value or 0, 1875.0, places=2)
        self.assertAlmostEqual(position.unrealized_pnl or 0, 217.5, places=2)

    def test_sell_more_than_held_is_rejected(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        with self.assertRaises(ServiceError):
            self._sell(self.etf_id, 10, 11, 100)
        # Anche retrodatando la vendita prima dell'acquisto.
        with self.assertRaises(ServiceError):
            self._sell(self.etf_id, 2, 5, 100)

    def test_same_day_purchase_counts_before_an_earlier_typed_sale(self) -> None:
        # La vendita del giorno 5 e' scritta prima dell'acquisto dello stesso
        # giorno: come in banca, l'acquisto si conta prima.
        self._buy(self.etf_id, 4, 10, 100)
        sale = self._sell(self.etf_id, 5, 10, 110)
        self._buy(self.etf_id, 5, 5, 104)
        self.service.update_transaction(
            self.user_id,
            self.portfolio_id,
            sale.id,
            TransactionUpdateRequest(quantity=15),
        )

        performance = self.service.performance(self.user_id, self.portfolio_id)
        self.assertEqual(performance.positions, [])
        self.assertAlmostEqual(performance.totals.realized_pnl, 15 * 110 - 1520, 2)

    def test_bond_uses_price_over_100(self) -> None:
        # 10.000 nominali a corso 98.5: esborso 9.850
        self._buy(self.bond_id, 5, 10000, 98.5)
        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]
        self.assertAlmostEqual(position.cost_basis, 9850.0, places=2)
        # Saldo conto: 10000 - 9850 = 150
        account = self.accounts.get(self.user_id, self.account_id)
        self.assertAlmostEqual(account.balance, 150.0, places=2)

    def test_bond_is_valued_with_its_yahoo_symbol(self) -> None:
        """Il ticker Yahoo di un'obbligazione deve arrivare fino alla valorizzazione.

        Una scheda obbligazione un 'canonical_symbol' non ce l'ha -- il ripiego che
        salva ETF e azioni qui non salva niente. Finche' il ticker non ha viaggiato
        con l'operazione, i prezzi scaricati da Yahoo restavano visibili sulla scheda
        e invisibili al portafoglio, che dichiarava "nessun prezzo in cache" con il
        prezzo in cache.
        """
        quoted_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0005611741",
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": "IT0005611741",
                    "name": "BTP quotato su Yahoo",
                    "currency": "EUR",
                    "issuer_type": "government",
                    "yahoo_symbol": "BTP.MI",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        upsert_prices(
            "yahoo",
            "BTP.MI",
            [
                {
                    "trade_date": "2026-02-01",
                    "close": 99.5,
                    "adj_close": 99.5,
                    "fetched_at": "2026-02-01T00:00:00Z",
                }
            ],
        )
        self._buy(quoted_id, 5, 10000, 98.0)
        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]
        self.assertAlmostEqual(position.last_price or 0, 99.5, places=2)
        self.assertEqual(position.price_date, "2026-02-01")
        # 10.000 nominali al corso 99,5: 9.950
        self.assertAlmostEqual(position.market_value or 0, 9950.0, places=2)
        self.assertEqual(position.warnings, [])

    def test_bond_is_valued_from_borsa_italiana(self) -> None:
        """Il MOT quota per ISIN, e l'ISIN e' la chiave in cache."""
        upsert_prices(
            "borsaitaliana",
            "IT0005425233",
            [
                {
                    "trade_date": "2026-02-01",
                    "close": 99.5,
                    "fetched_at": "2026-02-01T00:00:00Z",
                }
            ],
        )
        self._buy(self.bond_id, 5, 10000, 98.0)
        position = self.service.performance(self.user_id, self.portfolio_id).positions[
            0
        ]
        self.assertAlmostEqual(position.last_price or 0, 99.5, places=2)
        self.assertAlmostEqual(position.market_value or 0, 9950.0, places=2)

    def test_a_manual_price_does_not_shadow_the_whole_series(self) -> None:
        """Il manuale e' l'ultimo della fila: prosegue una serie, non la copre.

        Mescolare le fonti giorno per giorno mescolerebbe anche le convenzioni
        di prezzo, e un unico prezzo digitato -- magari vecchio, magari messo li'
        per prova -- non deve coprire una serie intera di Borsa Italiana. Vale
        solo dopo l'ultima chiusura del provider, ed e' segnalato: e' cio' che
        si registra quando la fonte e' ferma.
        """
        upsert_prices(
            "borsaitaliana",
            "IT0005425233",
            [
                {
                    "trade_date": "2026-02-01",
                    "close": 99.5,
                    "fetched_at": "2026-02-01T00:00:00Z",
                }
            ],
        )
        upsert_prices(
            "manual",
            self.bond_id,
            [
                {
                    "trade_date": "2026-01-31",
                    "close": 42.0,
                    "fetched_at": "2026-01-31T00:00:00Z",
                }
            ],
        )
        self._buy(self.bond_id, 5, 10000, 98.0)
        position = self.service.performance(self.user_id, self.portfolio_id).positions[
            0
        ]
        # Vince Borsa Italiana: il manuale e' piu' vecchio.
        self.assertAlmostEqual(position.last_price or 0, 99.5, places=2)
        self.assertFalse(any("fonte principale" in w for w in position.warnings))
        upsert_prices(
            "manual",
            self.bond_id,
            [
                {
                    "trade_date": "2026-02-02",
                    "close": 99.0,
                    "fetched_at": "2026-02-02T00:00:00Z",
                }
            ],
        )
        position = self.service.performance(self.user_id, self.portfolio_id).positions[
            0
        ]
        self.assertAlmostEqual(position.last_price or 0, 99.0, places=2)
        self.assertTrue(any("fonte principale" in w for w in position.warnings))

    def test_matured_bond_is_valued_at_redemption_price(self) -> None:
        matured_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0005217390",
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": "IT0005217390",
                    "name": "BTP scaduto",
                    "currency": "EUR",
                    "issuer_type": "government",
                    "maturity_date": "2025-06-01",
                    "redemption_price": 99.0,
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        self._buy(matured_id, 5, 10000, 98.0)
        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]
        # Nessun prezzo in cache: vale il corso di rimborso (99).
        self.assertAlmostEqual(position.last_price or 0, 99.0, places=2)
        self.assertEqual(position.price_date, "2025-06-01")
        self.assertAlmostEqual(position.market_value or 0, 9900.0, places=2)
        self.assertTrue(any("rimborso" in warning for warning in position.warnings))

    def test_matured_bond_is_not_also_flagged_as_stale(self) -> None:
        # Gli altri titoli quotano a febbraio 2026, il BTP e' fermo alla
        # scadenza: l'avviso di scadenza basta, "Prezzo fermo" lo ripeterebbe.
        matured_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0005217390",
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": "IT0005217390",
                    "name": "BTP scaduto",
                    "currency": "EUR",
                    "issuer_type": "government",
                    "maturity_date": "2025-06-01",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        self._buy(matured_id, 5, 10000, 98.0)
        self._buy(self.etf_id, 5, 10, 100)
        self._set_price("IE00B4L5Y983", 105)

        performance = self.service.performance(self.user_id, self.portfolio_id)
        bond = next(p for p in performance.positions if p.card_id == matured_id)
        self.assertIsNone(bond.price_lag_days)
        self.assertFalse(any("Prezzo fermo" in w for w in bond.warnings))
        self.assertTrue(any("scaduta" in w for w in bond.warnings))

    def test_closed_position_moves_to_closed_list(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        self._sell(self.etf_id, 10, 10, 110)
        performance = self.service.performance(self.user_id, self.portfolio_id)
        self.assertEqual(performance.positions, [])
        self.assertEqual(len(performance.closed_positions), 1)
        self.assertAlmostEqual(performance.closed_positions[0].realized_pnl, 100.0)


class MovementSyncTests(RealPortfolioTestCase):
    def test_transactions_generate_and_sync_movements(self) -> None:
        transaction = self._buy(self.etf_id, 5, 10, 100, fees=2)
        movements = self.accounts.list_movements(self.user_id, self.account_id)
        self.assertEqual(movements.total, 1)
        movement = movements.results[0]
        self.assertEqual(movement.transaction_id, transaction.id)
        self.assertAlmostEqual(movement.amount, -1002.0)
        self.assertAlmostEqual(movements.balance, 8998.0)

        # I movimenti derivati non sono modificabili a mano.
        from app.schemas.accounts import MovementUpdateRequest
        from app.services.accounts import AccountError

        with self.assertRaises(AccountError):
            self.accounts.update_movement(
                self.user_id,
                self.account_id,
                movement.id,
                MovementUpdateRequest(amount=-1),
            )

        # L'edit dell'operazione aggiorna il movimento.
        self.service.update_transaction(
            self.user_id,
            self.portfolio_id,
            transaction.id,
            TransactionUpdateRequest(price=90),
        )
        movements = self.accounts.list_movements(self.user_id, self.account_id)
        self.assertAlmostEqual(movements.results[0].amount, -902.0)

        # La cancellazione dell'operazione rimuove il movimento.
        self.service.delete_transaction(self.user_id, self.portfolio_id, transaction.id)
        self.assertEqual(
            self.accounts.list_movements(self.user_id, self.account_id).total, 0
        )

    def test_dividend_creates_income_movement(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=self.etf_id,
                type="dividend",
                trade_date=dt.date(2026, 1, 20),
                amount=35.5,
            ),
        )
        movements = self.accounts.list_movements(
            self.user_id, self.account_id, category="dividendo"
        )
        self.assertEqual(movements.total, 1)
        self.assertAlmostEqual(movements.results[0].amount, 35.5)

    def test_changing_account_moves_derived_movements(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        new_account_id = self.accounts.create(
            self.user_id, AccountCreateRequest(name="Conto B")
        ).id
        self.portfolios.update(
            self.user_id,
            self.portfolio_id,
            PortfolioUpdateRequest(account_id=new_account_id),
        )
        self.assertEqual(
            self.accounts.list_movements(self.user_id, self.account_id).total, 0
        )
        moved = self.accounts.list_movements(self.user_id, new_account_id)
        self.assertEqual(moved.total, 1)
        self.assertAlmostEqual(moved.results[0].amount, -1000.0)


class PositionMaterializationTests(RealPortfolioTestCase):
    def test_positions_follow_transactions(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        detail = self.portfolios.get(self.user_id, self.portfolio_id)
        self.assertEqual(len(detail.positions), 1)
        self.assertAlmostEqual(detail.positions[0].shares or 0, 10)

        self._sell(self.etf_id, 10, 10, 110)
        detail = self.portfolios.get(self.user_id, self.portfolio_id)
        self.assertEqual(detail.positions, [])

    def test_direct_position_edit_is_rejected(self) -> None:
        with self.assertRaises(ServiceError):
            self.portfolios.update(
                self.user_id,
                self.portfolio_id,
                PortfolioUpdateRequest(
                    positions=[{"card_id": self.etf_id, "shares": 5}]
                ),
            )


class ImplausibleTradeDateTests(RealPortfolioTestCase):
    """Due date che non stanno in piedi, e due risposte diverse.

    La differenza non e' di gravita' ma di certezza: del futuro la app sa che e'
    sbagliato, del dopo-scadenza sa solo che qualcosa non torna.
    """

    def _matured_bond(self) -> str:
        return str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0004356843",
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": "IT0004356843",
                    "name": "BTP scaduto nel 2023",
                    "currency": "EUR",
                    "issuer_type": "government",
                    "maturity_date": "2023-08-01",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )

    def test_a_trade_dated_tomorrow_is_refused(self) -> None:
        """Non c'e' una lettura legittima: cio' che non e' accaduto non e'
        un'operazione, e i versamenti programmati hanno il piano di ingresso."""
        with self.assertRaises(ServiceError) as caught:
            self.service.create_transaction(
                self.user_id,
                self.portfolio_id,
                TransactionCreateRequest(
                    card_id=self.etf_id,
                    type="buy",
                    trade_date=dt.date.today() + dt.timedelta(days=1),
                    quantity=10,
                    price=100.0,
                ),
            )
        self.assertIn("futuro", str(caught.exception))

    def test_today_is_still_allowed(self) -> None:
        # Il confine e' il futuro, non "l'ultima settimana": si registra un
        # eseguito il giorno stesso, ed e' anzi il caso normale.
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=self.etf_id,
                type="buy",
                trade_date=dt.date.today(),
                quantity=10,
                price=100.0,
            ),
        )
        self.assertEqual(
            len(
                self.service.list_transactions(self.user_id, self.portfolio_id).results
            ),
            1,
        )

    def test_editing_an_operation_into_the_future_is_refused_too(self) -> None:
        created = self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=self.etf_id,
                type="buy",
                trade_date=dt.date(2026, 1, 5),
                quantity=10,
                price=100.0,
            ),
        )
        with self.assertRaises(ServiceError):
            self.service.update_transaction(
                self.user_id,
                self.portfolio_id,
                created.id,
                TransactionUpdateRequest(
                    trade_date=dt.date.today() + dt.timedelta(days=30)
                ),
            )

    def test_buying_after_the_maturity_warns_without_blocking(self) -> None:
        """Avvisa e non rifiuta perche' non sa quale dei due campi sia sbagliato.

        Comprare un titolo gia' rimborsato e' impossibile, ma la scadenza sulla
        scheda potrebbe essere sbagliata *lei*: un blocco costringerebbe a
        correggere il campo che magari e' giusto.
        """
        card_id = self._matured_bond()
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=dt.date(2026, 1, 5),
                quantity=10000,
                price=98.0,
            ),
        )
        performance = self.service.performance(self.user_id, self.portfolio_id)
        avviso = [w for w in performance.warnings if "dopo la scadenza" in w]
        self.assertEqual(len(avviso), 1)
        self.assertIn("BTP scaduto nel 2023", avviso[0])

    def test_a_redemption_on_the_maturity_is_not_suspicious(self) -> None:
        """E' l'operazione *della* scadenza: normale registrarla quel giorno."""
        card_id = self._matured_bond()
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=dt.date(2023, 1, 5),
                quantity=10000,
                price=98.0,
            ),
        )
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="redemption",
                trade_date=dt.date(2023, 8, 1),
                quantity=10000,
                price=100.0,
            ),
        )
        performance = self.service.performance(self.user_id, self.portfolio_id)
        self.assertFalse([w for w in performance.warnings if "dopo la scadenza" in w])

    def test_an_instrument_without_a_maturity_is_never_late(self) -> None:
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=self.etf_id,
                type="buy",
                trade_date=dt.date(2026, 1, 5),
                quantity=10,
                price=100.0,
            ),
        )
        performance = self.service.performance(self.user_id, self.portfolio_id)
        self.assertFalse([w for w in performance.warnings if "dopo la scadenza" in w])


class RedemptionTests(RealPortfolioTestCase):
    """Il rimborso a scadenza: una vendita nei conti, con il suo nome nel registro."""

    def _redeem(self, card_id: str, day: int, quantity: float, price: float):
        return self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="redemption",
                trade_date=dt.date(2026, 1, day),
                quantity=quantity,
                price=price,
            ),
        )

    def test_redemption_closes_the_position_and_realizes_the_result(self) -> None:
        # Bond comprato sotto la pari: 1000 nominale a corso 98 = 980 euro.
        self._buy(self.bond_id, 5, 1000, 98.0)
        self._redeem(self.bond_id, 20, 1000, 100.0)

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = next(
            p
            for p in [*performance.positions, *performance.closed_positions]
            if p.card_id == self.bond_id
        )
        self.assertEqual(position.quantity, 0)
        # Realizzato: 1000 x (1.00 - 0.98) = 20 euro (corso /100).
        self.assertAlmostEqual(position.realized_pnl, 20.0, places=2)

    def test_redemption_creates_a_movement_named_rimborso(self) -> None:
        self._buy(self.bond_id, 5, 1000, 98.0)
        self._redeem(self.bond_id, 20, 1000, 100.0)

        movements = self.accounts.list_movements(self.user_id, self.account_id)
        descriptions = [m.description or "" for m in movements.results]
        self.assertTrue(
            any(text.startswith("Rimborso") for text in descriptions), descriptions
        )
        # E il flusso e' un'entrata: 1000 euro tornati sul conto.
        incoming = next(
            m for m in movements.results if (m.description or "").startswith("Rimborso")
        )
        self.assertAlmostEqual(incoming.amount, 1000.0, places=2)

    def test_redeeming_more_than_held_is_rejected_with_its_own_words(self) -> None:
        self._buy(self.bond_id, 5, 1000, 98.0)
        with self.assertRaises(ServiceError) as context:
            self._redeem(self.bond_id, 20, 2000, 100.0)
        self.assertIn("Rimborso", str(context.exception))


class TransactionAtomicityTests(RealPortfolioTestCase):
    def test_failed_position_rebuild_rolls_back_transaction(self) -> None:
        """Se la rimaterializzazione delle posizioni fallisce, l'operazione
        non deve risultare salvata (prima erano commit separati)."""
        with mock.patch.object(
            transactions_module,
            "replace_positions",
            side_effect=RuntimeError("guasto simulato sulle posizioni"),
        ):
            with self.assertRaises(RuntimeError):
                self._buy(self.etf_id, 5, 10, 100)

        self.assertEqual(
            self.service.list_transactions(self.user_id, self.portfolio_id).total, 0
        )
        # Nemmeno il movimento derivato sul conto collegato deve esistere.
        movements = self.accounts.list_movements(self.user_id, self.account_id)
        self.assertEqual(movements.total, 0)

    def test_failed_movement_sync_rolls_back_everything(self) -> None:
        """Errore sull'ultima scrittura (movimento derivato): rollback totale."""
        with mock.patch.object(
            transactions_module,
            "insert_movement",
            side_effect=RuntimeError("guasto simulato sul movimento"),
        ):
            with self.assertRaises(RuntimeError):
                self._buy(self.etf_id, 5, 10, 100)

        self.assertEqual(
            self.service.list_transactions(self.user_id, self.portfolio_id).total, 0
        )


class AccessoryAmountCurrencyTests(RealPortfolioTestCase):
    """Commissioni e imposta stanno dove il broker le ha addebitate.

    Il prezzo e' sempre nella valuta del titolo; commissioni e imposta no, perche' un
    broker italiano su un titolo americano addebita spesso in euro, e Interactive
    Brokers in dollari. Prima erano sempre e solo in euro, e chi pagava in dollari
    doveva convertirsele a mano.
    """

    def _usd_card(self) -> str:
        return str(
            insert_instrument_card(
                {
                    "primary_identifier": "US0378331005",
                    "primary_identifier_type": "isin",
                    "instrument_type": "stock",
                    "isin": "US0378331005",
                    "name": "Apple",
                    "currency": "USD",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )

    def test_fees_in_dollars_pass_through_the_exchange_rate(self) -> None:
        card_id = self._usd_card()
        created = self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=dt.date(2026, 1, 5),
                quantity=10,
                price=100,
                fees=5,
                fees_currency="USD",
                fx_rate=0.9,
            ),
        )

        # 10 x 100 x 0,90 = 900 euro di titoli, piu' 5 dollari = 4,50 euro di commissioni.
        self.assertAlmostEqual(created.amount_eur, -904.50, places=2)
        self.assertAlmostEqual(created.fees_eur, 4.50, places=2)

    def test_fees_in_euro_do_not_pass_through_the_exchange_rate(self) -> None:
        card_id = self._usd_card()
        created = self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=dt.date(2026, 1, 5),
                quantity=10,
                price=100,
                fees=5,
                fees_currency="EUR",
                fx_rate=0.9,
            ),
        )

        # Gli stessi 5, ma addebitati in euro: restano 5 euro, non 4,50.
        self.assertAlmostEqual(created.amount_eur, -905.00, places=2)
        self.assertAlmostEqual(created.fees_eur, 5.00, places=2)

    def test_fees_in_a_third_currency_are_refused(self) -> None:
        card_id = self._usd_card()
        with self.assertRaises(ServiceError) as caught:
            self.service.create_transaction(
                self.user_id,
                self.portfolio_id,
                TransactionCreateRequest(
                    card_id=card_id,
                    type="buy",
                    trade_date=dt.date(2026, 1, 5),
                    quantity=10,
                    price=100,
                    fees=5,
                    fees_currency="GBP",
                    fx_rate=0.9,
                ),
            )
        self.assertIn("GBP", str(caught.exception))

    def test_fees_in_dollars_enter_the_cost_basis(self) -> None:
        card_id = self._usd_card()
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=dt.date(2026, 1, 5),
                quantity=10,
                price=100,
                fees=5,
                fees_currency="USD",
                fx_rate=0.9,
            ),
        )

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = next(p for p in performance.positions if p.card_id == card_id)

        self.assertAlmostEqual(position.cost_basis, 904.50, places=2)


class SplitTests(RealPortfolioTestCase):
    """Uno split moltiplica le quote all'indietro, non in avanti.

    I prezzi storici di Yahoo sono gia' rettificati su tutta la serie: se le quantita'
    restassero quelle possedute allora, il controvalore di prima dello split
    risulterebbe diviso per il rapporto. Il costo di carico in euro, invece, non si
    muove: uno split non fa guadagnare nulla.
    """

    def _split(self, card_id: str, day: int, ratio: float):
        return self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="split",
                trade_date=dt.date(2026, 1, day),
                split_ratio=ratio,
            ),
        )

    def test_split_multiplies_the_quantity_and_leaves_the_cost_basis(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)  # 1000 euro
        self._split(self.etf_id, 10, 4)

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]

        self.assertAlmostEqual(position.quantity, 40.0, places=6)
        self.assertAlmostEqual(position.cost_basis, 1000.0, places=2)
        # Il prezzo medio di carico si divide da solo: 1000 / 40.
        self.assertAlmostEqual(position.avg_cost or 0, 25.0, places=4)

    def test_split_does_not_move_money(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        created = self._split(self.etf_id, 10, 4)

        self.assertAlmostEqual(created.amount_eur, 0.0, places=2)
        # E non genera un movimento sul conto: non e' uscito ne' entrato un euro.
        movements = self.accounts.list_movements(self.user_id, self.account_id)
        self.assertFalse(
            [m for m in movements.results if "Split" in (m.description or "")],
            [m.description for m in movements.results],
        )

    def test_a_purchase_after_the_split_is_not_adjusted(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)  # pre-split: diventano 40
        self._split(self.etf_id, 10, 4)
        self._buy(self.etf_id, 20, 10, 25)  # post-split: restano 10

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]

        self.assertAlmostEqual(position.quantity, 50.0, places=6)
        self.assertAlmostEqual(position.cost_basis, 1250.0, places=2)

    def test_selling_after_the_split_uses_the_adjusted_quantity(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)  # 1000 euro, poi 40 quote a 25
        self._split(self.etf_id, 10, 4)
        self._sell(self.etf_id, 20, 40, 30)  # vendo tutto a 30: 1200

        performance = self.service.performance(self.user_id, self.portfolio_id)
        closed = performance.closed_positions[0]

        # Senza la rettifica, vendere 40 quote avrebbe dato "ne possiedi solo 10".
        self.assertAlmostEqual(closed.quantity, 0.0, places=6)
        self.assertAlmostEqual(closed.realized_pnl, 200.0, places=2)

    def test_a_ratio_of_one_is_refused(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        with self.assertRaises(ServiceError):
            self._split(self.etf_id, 10, 1)


class TransferInTests(RealPortfolioTestCase):
    """Un titolo che arriva da un altro intermediario, col suo costo storico.

    Entra al costo di carico (e' quello che conta per il fisco, e la plusvalenza
    latente resta quella vera), e quel costo pesa sul capitale investito: il denaro
    l'hai messo tu, anche se e' uscito da un altro conto. Ma non e' un movimento di
    questo conto, e il saldo non deve muoversi.
    """

    def _transfer_in(self, card_id: str, day: int, quantity: float, price: float):
        return self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="transfer_in",
                trade_date=dt.date(2026, 1, day),
                quantity=quantity,
                price=price,
            ),
        )

    def test_transfer_in_carries_its_cost_basis(self) -> None:
        self._transfer_in(self.etf_id, 5, 10, 100)
        self._set_price("IE00B4L5Y983", 150.0)

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]

        self.assertAlmostEqual(position.quantity, 10.0, places=6)
        self.assertAlmostEqual(position.cost_basis, 1000.0, places=2)
        self.assertAlmostEqual(position.market_value or 0, 1500.0, places=2)
        # La plusvalenza latente e' quella vera: non viene azzerata dal trasferimento.
        self.assertAlmostEqual(position.unrealized_pnl or 0, 500.0, places=2)

    def test_transfer_in_counts_as_invested_capital(self) -> None:
        self._transfer_in(self.etf_id, 5, 10, 100)
        self._set_price("IE00B4L5Y983", 150.0)

        performance = self.service.performance(self.user_id, self.portfolio_id)

        # Senza, il capitale trasferito sembrerebbe apparso dal nulla e il rendimento
        # risulterebbe gonfiato.
        self.assertAlmostEqual(performance.totals.invested, 1000.0, places=2)

    def test_transfer_in_does_not_touch_the_account_balance(self) -> None:
        balance_before = self.accounts.get(self.user_id, self.account_id).balance
        self._transfer_in(self.etf_id, 5, 10, 100)
        balance_after = self.accounts.get(self.user_id, self.account_id).balance

        # Il denaro e' uscito da un altro conto, anni fa: da questo non esce nulla.
        self.assertAlmostEqual(balance_after, balance_before, places=2)

    def test_a_buy_still_touches_the_account_balance(self) -> None:
        balance_before = self.accounts.get(self.user_id, self.account_id).balance
        self._buy(self.etf_id, 5, 10, 100)
        balance_after = self.accounts.get(self.user_id, self.account_id).balance

        self.assertAlmostEqual(balance_after, balance_before - 1000.0, places=2)

    def test_portfolio_value_includes_the_cash_of_its_own_account(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        self._set_price("IE00B4L5Y983", 150.0)

        performance = self.service.performance(self.user_id, self.portfolio_id)

        self.assertAlmostEqual(performance.cash_value or 0, 9000.0, places=2)
        self.assertFalse(performance.cash_shared)
        self.assertAlmostEqual(performance.total_value or 0, 10500.0, places=2)

    def test_a_shared_account_leaves_the_cash_out_of_the_value(self) -> None:
        self.portfolios.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Altro", kind="real", account_id=self.account_id
            ),
        )
        self._buy(self.etf_id, 5, 10, 100)
        self._set_price("IE00B4L5Y983", 150.0)

        performance = self.service.performance(self.user_id, self.portfolio_id)

        self.assertIsNone(performance.cash_value)
        self.assertTrue(performance.cash_shared)
        self.assertAlmostEqual(performance.total_value or 0, 1500.0, places=2)

    def test_transferred_shares_can_be_sold(self) -> None:
        self._transfer_in(self.etf_id, 5, 10, 100)
        self._sell(self.etf_id, 20, 10, 130)

        performance = self.service.performance(self.user_id, self.portfolio_id)
        closed = performance.closed_positions[0]

        self.assertAlmostEqual(closed.realized_pnl, 300.0, places=2)


if __name__ == "__main__":
    unittest.main()
