"""Cedole proposte e rateo delle obbligazioni di un portafoglio reale."""

from __future__ import annotations

import datetime as dt
import unittest

from _portfolio_support import RealPortfolioTestCase
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.schemas.transactions import TransactionCreateRequest


class CouponSuggestionTests(RealPortfolioTestCase):
    def _create_coupon_bond(self, maturity: dt.date, frequency: str = "annual") -> str:
        return str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0005514473",
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": "IT0005514473",
                    "name": "BTP con cedola",
                    "currency": "EUR",
                    "issuer_type": "government",
                    "coupon_rate": 3.0,
                    "coupon_frequency": frequency,
                    "maturity_date": maturity.isoformat(),
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )

    def test_elapsed_coupons_are_suggested_with_net_estimate(self) -> None:
        today = dt.date.today()
        # Scadenza tra ~23 mesi: l'unica cedola annuale maturata cade ~1 mese fa.
        maturity = today + dt.timedelta(days=700)
        bond_id = self._create_coupon_bond(maturity)
        buy_date = today - dt.timedelta(days=100)
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=bond_id,
                type="buy",
                trade_date=buy_date,
                quantity=10000,
                price=98.0,
            ),
        )

        suggestions = self.service.coupon_suggestions(self.user_id, self.portfolio_id)
        self.assertEqual(suggestions.total, 1)
        suggestion = suggestions.results[0]
        self.assertEqual(suggestion.card_id, bond_id)
        # 10.000 × 3% / 1 stacco = 300 lordi; netto al 12,5% = 262,50.
        self.assertAlmostEqual(suggestion.gross_amount, 300.0, places=2)
        self.assertAlmostEqual(suggestion.suggested_tax_rate, 12.5)
        self.assertAlmostEqual(suggestion.net_amount, 262.5, places=2)

    def test_buying_on_the_coupon_date_settles_after_it(self) -> None:
        # Cedole semestrali 1/3 e 1/9: l'acquisto del 1/9/2026 regola il 3/9, dopo
        # lo stacco, e la cedola non è sua; quello del 27/8 regola il 31/8 e la prende.
        bond_id = self._create_coupon_bond(dt.date(2030, 9, 1), "semiannual")
        for day, quantity in (
            (dt.date(2026, 9, 1), 25000),
            (dt.date(2026, 8, 27), 10000),
        ):
            self.service.create_transaction(
                self.user_id,
                self.portfolio_id,
                TransactionCreateRequest(
                    card_id=bond_id,
                    type="buy",
                    trade_date=day,
                    quantity=quantity,
                    price=98.0,
                ),
            )
        due = {
            s.coupon_date: s.quantity
            for s in self.service.coupon_suggestions(
                self.user_id, self.portfolio_id
            ).results
        }
        self.assertEqual(due["2026-09-01"], 10000)

    def test_registered_dividend_near_coupon_date_satisfies_suggestion(self) -> None:
        today = dt.date.today()
        maturity = today + dt.timedelta(days=700)
        bond_id = self._create_coupon_bond(maturity)
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=bond_id,
                type="buy",
                trade_date=today - dt.timedelta(days=100),
                quantity=10000,
                price=98.0,
            ),
        )
        suggestion = self.service.coupon_suggestions(
            self.user_id, self.portfolio_id
        ).results[0]
        # Cedola registrata pochi giorni dopo la data attesa: proposta soddisfatta.
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=bond_id,
                type="dividend",
                trade_date=dt.date.fromisoformat(suggestion.coupon_date)
                + dt.timedelta(days=3),
                amount=262.5,
            ),
        )
        self.assertEqual(
            self.service.coupon_suggestions(self.user_id, self.portfolio_id).total, 0
        )

    def test_dismissed_coupon_is_not_suggested_again(self) -> None:
        from app.schemas.transactions import CouponDismissRequest

        today = dt.date.today()
        maturity = today + dt.timedelta(days=700)
        bond_id = self._create_coupon_bond(maturity)
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=bond_id,
                type="buy",
                trade_date=today - dt.timedelta(days=100),
                quantity=10000,
                price=98.0,
            ),
        )
        suggestion = self.service.coupon_suggestions(
            self.user_id, self.portfolio_id
        ).results[0]
        self.service.dismiss_coupon(
            self.user_id,
            self.portfolio_id,
            CouponDismissRequest(
                card_id=bond_id,
                coupon_date=dt.date.fromisoformat(suggestion.coupon_date),
            ),
        )
        self.assertEqual(
            self.service.coupon_suggestions(self.user_id, self.portfolio_id).total, 0
        )

    def test_no_suggestions_before_purchase_or_for_etf(self) -> None:
        today = dt.date.today()
        maturity = today + dt.timedelta(days=700)
        bond_id = self._create_coupon_bond(maturity, frequency="semiannual")
        # Acquisto ieri: nessuna cedola maturata dopo l'acquisto.
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=bond_id,
                type="buy",
                trade_date=today - dt.timedelta(days=1),
                quantity=10000,
                price=98.0,
            ),
        )
        # Anche un ETF in portafoglio non genera proposte.
        self._buy(self.etf_id, 5, 10, 100)
        self.assertEqual(
            self.service.coupon_suggestions(self.user_id, self.portfolio_id).total, 0
        )


class AccruedInterestTests(RealPortfolioTestCase):
    """Il rateo e' interesse, non capitale: da questo discende tutto il resto."""

    def _bond(self, quotation_mode: str | None = None) -> str:
        return str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0005611741",
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": "IT0005611741",
                    "name": "BTP con rateo",
                    "currency": "EUR",
                    "issuer_type": "government",
                    "quotation_mode": quotation_mode,
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )

    def _buy_bond(
        self, card_id: str, accrued: float, day: int = 5, price: float = 98.0
    ):
        return self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=dt.date(2026, 1, day),
                quantity=10000,
                price=price,
                accrued_interest=accrued,
            ),
        )

    def _position(self, card_id: str):
        performance = self.service.performance(self.user_id, self.portfolio_id)
        return next(
            p
            for p in [*performance.positions, *performance.closed_positions]
            if p.card_id == card_id
        )

    def test_the_carrying_cost_ignores_the_accrued(self) -> None:
        """L'invariante che conta: carico e plusvalenza identici col rateo e senza.

        Se il rateo entrasse nel carico, il prezzo medio salirebbe e con esso una
        minusvalenza latente che non esiste -- il titolo non e' costato di piu',
        si e' solo anticipato un interesse.
        """
        senza, con = self._bond(), self.bond_id
        self._buy_bond(senza, accrued=0)
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=con,
                type="buy",
                trade_date=dt.date(2026, 1, 5),
                quantity=10000,
                price=98.0,
                accrued_interest=62.5,
            ),
        )
        self.assertEqual(
            self._position(senza).cost_basis, self._position(con).cost_basis
        )
        self.assertAlmostEqual(self._position(con).cost_basis, 9800.0, places=2)

    def test_the_cash_leaves_the_account(self) -> None:
        """Quei soldi escono davvero: il conto lo deve sapere."""
        card_id = self._bond()
        self._buy_bond(card_id, accrued=62.5)
        # 10.000 x 98/100 = 9.800, piu' 62,50 di rateo.
        account = self.accounts.get(self.user_id, self.account_id)
        self.assertAlmostEqual(account.balance, 10000 - 9862.50, places=2)

    def test_selling_takes_the_accrued_back(self) -> None:
        card_id = self._bond()
        self._buy_bond(card_id, accrued=62.5)
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="sell",
                trade_date=dt.date(2026, 3, 5),
                quantity=10000,
                price=99.0,
                accrued_interest=20.0,
            ),
        )
        position = self._position(card_id)
        # Anticipato 62,50 e riavuto 20: netto 42,50 ancora da recuperare.
        self.assertAlmostEqual(position.accrued_interest, 42.5, places=2)
        # La plusvalenza e' tutta e sola capitale: 10.000 x (99-98)/100.
        self.assertAlmostEqual(position.realized_pnl, 100.0, places=2)

    def test_the_total_result_nets_the_accrued_against_the_coupons(self) -> None:
        """Sommare le cedole senza togliere il rateo conterebbe due volte lo
        stesso interesse: una volta anticipandolo, una incassandolo."""
        card_id = self._bond()
        # Senza un prezzo la posizione non e' valorizzata e il totale non si
        # calcola affatto: qui interessa il totale, quindi il prezzo serve.
        upsert_prices(
            "borsaitaliana",
            "IT0005611741",
            [
                {
                    "trade_date": "2026-03-02",
                    "close": 98.0,
                    "fetched_at": "2026-03-02T00:00:00Z",
                }
            ],
        )
        self._buy_bond(card_id, accrued=62.5)
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="dividend",
                trade_date=dt.date(2026, 3, 1),
                amount=175.0,
            ),
        )
        totals = self.service.performance(self.user_id, self.portfolio_id).totals
        self.assertAlmostEqual(totals.dividends, 175.0, places=2)
        self.assertAlmostEqual(totals.accrued_interest, 62.5, places=2)
        # L'interesse vero del periodo e' 175 - 62,50.
        self.assertAlmostEqual(
            (totals.total_pnl or 0) - (totals.unrealized_pnl or 0), 112.5, places=2
        )

    def test_coupons_stay_positive_while_another_bond_awaits_its_first(
        self,
    ) -> None:
        """Il caso della Panoramica a -192: cedole incassate su un titolo, rateo
        alto pagato su un altro che non ha ancora staccato. I totali li tengono
        separati; la riga "Cedole" li mostra separati (splitIncome)."""
        self._buy_bond(self.bond_id, accrued=0)
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=self.bond_id,
                type="dividend",
                trade_date=dt.date(2026, 2, 1),
                amount=600.0,
                tax=156.0,
            ),
        )
        self._buy_bond(self._bond(), accrued=697.25, day=20)
        totals = self.service.performance(self.user_id, self.portfolio_id).totals
        self.assertAlmostEqual(totals.coupons, 444.0, places=2)
        self.assertAlmostEqual(totals.accrued_interest, 697.25, places=2)

    def test_a_coupon_cannot_carry_an_accrued(self) -> None:
        """Il rateo e' la cedola in maturazione: una gia' staccata non ne ha."""
        card_id = self._bond()
        self._buy_bond(card_id, accrued=0)
        self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="dividend",
                trade_date=dt.date(2026, 3, 1),
                amount=175.0,
                accrued_interest=99.0,
            ),
        )
        self.assertAlmostEqual(self._position(card_id).accrued_interest, 0.0, places=2)

    def test_on_a_dirty_quote_the_accrued_is_carved_out_not_added(self) -> None:
        """Tel quel: il corso comprende gia' il rateo.

        Sommarlo alla cassa lo conterebbe due volte; lasciarlo nel carico
        farebbe passare per capitale un anticipo di interessi. Le due cose sono
        la stessa scelta vista da due lati, ed e' il campo letto dalla scheda a
        deciderla.
        """
        card_id = self._bond(quotation_mode="dirty")
        self._buy_bond(card_id, accrued=62.5)

        # La cassa: solo il corso, perche' il rateo e' gia' dentro.
        account = self.accounts.get(self.user_id, self.account_id)
        self.assertAlmostEqual(account.balance, 10000 - 9800.0, places=2)
        # Il carico: il corso meno il rateo.
        position = self._position(card_id)
        self.assertAlmostEqual(position.cost_basis, 9737.5, places=2)
        self.assertAlmostEqual(position.accrued_interest, 62.5, places=2)

    def test_the_internal_rate_of_return_sees_it_without_being_told(self) -> None:
        """TIR e movimento di conto leggono amount_eur, che e' gia' giusto.
        Verificarlo costa un test e vale piu' di darlo per scontato."""
        card_id = self._bond()
        self._buy_bond(card_id, accrued=62.5)
        movements = self.accounts.list_movements(self.user_id, self.account_id)
        acquisto = next(m for m in movements.results if m.amount < 0)
        self.assertAlmostEqual(acquisto.amount, -9862.50, places=2)


class AccruedInterestPreviewTests(RealPortfolioTestCase):
    def _bond(self, **extra: object) -> str:
        data = {
            "primary_identifier": "IT0005611741",
            "primary_identifier_type": "isin",
            "instrument_type": "bond",
            "isin": "IT0005611741",
            "name": "BTP 1,7% St51",
            "currency": "EUR",
            "issuer_type": "government",
            "coupon_rate": 1.7,
            "coupon_frequency": "semiannual",
            "maturity_date": "2051-09-01",
            "day_count_convention": "ACT/ACT (PERIODIC BASIS)",
            "morningstar_item_range": 0,
            "status": "active",
        }
        data.update(extra)
        return str(insert_instrument_card(data)["id"])

    def test_the_preview_carries_the_period_it_was_computed_on(self) -> None:
        """Un campo precompilato che non si puo' controllare e' peggio di uno
        vuoto: il periodo e i giorni viaggiano col numero."""
        preview = self.service.accrued_interest_preview(
            self.user_id,
            self.portfolio_id,
            self._bond(),
            dt.date(2026, 7, 23),
            quantity=10000,
        )
        assert preview is not None
        self.assertAlmostEqual(preview.amount, 68.37, places=2)
        self.assertEqual(preview.period_start, "2026-03-01")
        self.assertEqual(preview.period_end, "2026-09-01")
        self.assertEqual(preview.days_accrued, 148)
        # Il regolamento e' due giorni lavorativi dopo l'ordine, e il rateo si
        # conta li'.
        self.assertEqual(preview.value_date, "2026-07-27")

    def test_a_card_that_cannot_say_returns_nothing(self) -> None:
        self.assertIsNone(
            self.service.accrued_interest_preview(
                self.user_id,
                self.portfolio_id,
                self._bond(coupon_rate=None),
                dt.date(2026, 7, 24),
                quantity=10000,
            )
        )

    def test_an_indexed_bond_declares_that_the_number_is_a_floor(self) -> None:
        """L'avviso deve comparire dove il numero si legge: nell'anteprima e
        sulla posizione. E' lo stesso testo, scritto in un posto solo."""
        card_id = self._bond(bond_structure="Titoli Indicizzati All'inflazione")
        preview = self.service.accrued_interest_preview(
            self.user_id, self.portfolio_id, card_id, dt.date(2026, 7, 24), 10000
        )
        assert preview is not None
        self.assertTrue(any("inflazione" in w for w in preview.warnings))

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
        position = self.service.performance(self.user_id, self.portfolio_id).positions[
            0
        ]
        self.assertTrue(any("inflazione" in w for w in position.warnings))
        # Il controvalore e' il numero piu' lontano dal vero: va detto.
        self.assertTrue(
            any("coefficiente di indicizzazione" in w for w in position.warnings)
        )

    def test_a_plain_vanilla_position_stays_silent(self) -> None:
        card_id = self._bond(bond_structure="Plain Vanilla")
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
        position = self.service.performance(self.user_id, self.portfolio_id).positions[
            0
        ]
        self.assertFalse(any("inflazione" in w for w in position.warnings))


if __name__ == "__main__":
    unittest.main()
