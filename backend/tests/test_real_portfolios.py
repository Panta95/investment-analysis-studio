from __future__ import annotations

import datetime as dt
import unittest

from _portfolio_support import RealPortfolioTestCase
from app.db.cache import upsert_prices
from app.db.connection import transaction
from app.db.instrument_cards import insert_instrument_card
from app.db.transactions import list_transactions
from app.schemas.portfolio import PortfolioCreateRequest
from app.schemas.transactions import TransactionCreateRequest, TransactionUpdateRequest
from app.services.position_replay import RealPortfolioError
from app.services.real_portfolios import RealPortfolioService
from app.services.xirr import xirr


class DistributingInstrumentValuationTests(RealPortfolioTestCase):
    def test_position_is_valued_at_nav_not_total_return(self) -> None:
        # Valori inventati per distinguere il NAV dal rendimento con dividendi.
        self._buy(self.etf_id, 5, 10, 150)
        self._set_price_and_total_return(
            "IE00B4L5Y983", nav=162.75, total_return=201.25
        )

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]

        self.assertAlmostEqual(position.last_price or 0, 162.75, places=4)
        self.assertAlmostEqual(position.market_value or 0, 1627.50, places=2)
        self.assertAlmostEqual(position.unrealized_pnl or 0, 127.50, places=2)


class ForeignCurrencyValuationTests(RealPortfolioTestCase):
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

    def _seed_usd_rate(self, rate: float = 0.8744) -> None:
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": "2026-02-01",
                    "close": rate,
                    "adj_close": rate,
                    "fetched_at": "2026-02-01T00:00:00Z",
                }
            ],
        )

    def test_position_in_usd_is_valued_in_euro(self) -> None:
        card_id = self._usd_card()
        self._buy(card_id, 5, 10, 100, fx_rate=0.9)  # cambio della contabile
        self._set_price("US0378331005", 200.0)
        self._seed_usd_rate(0.8744)

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]

        self.assertAlmostEqual(position.last_price or 0, 200.0)  # quotazione nativa
        self.assertAlmostEqual(position.market_value or 0, 1748.80, places=2)
        self.assertAlmostEqual(performance.totals.market_value or 0, 1748.80, places=2)
        # The only rate is from 2026-02-01: months old, and the position says so.
        self.assertTrue(
            any("Cambio USD/EUR fermo al 2026-02-01" in w for w in position.warnings),
            position.warnings,
        )

    def test_missing_rate_excludes_the_position_and_warns(self) -> None:
        card_id = self._usd_card()
        self._buy(card_id, 5, 10, 100, fx_rate=0.9)
        self._set_price("US0378331005", 200.0)
        # nessun tasso USD/EUR in cache

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]

        self.assertIsNone(position.market_value)
        self.assertTrue(
            any("cambio" in w for w in position.warnings), position.warnings
        )
        self.assertIsNone(performance.totals.market_value)
        self.assertTrue(
            any("USD" in w for w in performance.warnings), performance.warnings
        )

    def test_euro_positions_are_unaffected(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        self._set_price("IE00B4L5Y983", 120.0)

        performance = self.service.performance(self.user_id, self.portfolio_id)

        self.assertAlmostEqual(performance.totals.market_value or 0, 1200.0, places=2)

    def test_foreign_buy_without_fx_rate_takes_the_rate_of_the_day(self) -> None:
        card_id = self._usd_card()
        # Tasso in cache al giorno dell'operazione (5 gennaio).
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": "2026-01-05",
                    "close": 0.90,
                    "adj_close": 0.90,
                    "fetched_at": "2026-01-05T00:00:00Z",
                }
            ],
        )
        self._buy(card_id, 5, 10, 100)  # nessun fx_rate: deve prenderlo dalla cache

        rows = list_transactions(self.portfolio_id)
        row = next(r for r in rows if str(r["card_id"]) == card_id)
        self.assertAlmostEqual(float(row["fx_rate"]), 0.90, places=4)
        # 10 * 100 * 0,90 = 900 euro spesi, non 1000 a cambio 1:1.
        self.assertAlmostEqual(float(row["amount_eur"]), -900.0, places=2)

    def test_a_card_without_a_saved_ticker_finds_its_listing_prices(self) -> None:
        # Older cards have no yahoo_symbol: the read path rebuilds 'ENEL.MI' from
        # symbol and exchange, so the replay must carry the exchange along.
        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0003128367",
                    "primary_identifier_type": "isin",
                    "instrument_type": "stock",
                    "isin": "IT0003128367",
                    "canonical_symbol": "ENEL",
                    "exchange": "Borsa Italiana",
                    "name": "Enel",
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        upsert_prices(
            "yahoo",
            "ENEL.MI",
            [
                {
                    "trade_date": "2026-02-01",
                    "close": 8.0,
                    "adj_close": 8.0,
                    "fetched_at": "2026-02-01T00:00:00Z",
                }
            ],
        )
        self._buy(card_id, 5, 100, 7)
        position = self.service.performance(self.user_id, self.portfolio_id).positions[
            0
        ]
        self.assertAlmostEqual(position.market_value or 0, 800.0)

    def test_average_price_is_in_the_unit_of_the_last_price(self) -> None:
        # Next to a last price in dollars, the average must be in dollars too,
        # and per share: 100 + 2.50 EUR of fees / 0.9 / 10 shares.
        card_id = self._usd_card()
        self._buy(card_id, 5, 10, 100, fees=2.5, fx_rate=0.9)
        self._set_price("US0378331005", 120.0)
        self._seed_usd_rate(0.9)
        position = self.service.performance(self.user_id, self.portfolio_id).positions[
            0
        ]
        self.assertAlmostEqual(position.avg_price or 0, 100.277778, places=5)
        self.assertAlmostEqual(position.avg_cost or 0, 90.25, places=5)  # EUR

    def test_average_price_of_a_bond_is_a_percentage_of_par(self) -> None:
        bond = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0005611741",
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": "IT0005611741",
                    "name": "BTP",
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        self._buy(bond, 5, 10000, 98.75, fees=5)
        self._sell(bond, 10, 4000, 99)
        position = self.service.performance(self.user_id, self.portfolio_id).positions[
            0
        ]
        # 98.75 + 5 EUR of fees on 10,000 nominal, unchanged by a partial sale.
        self.assertAlmostEqual(position.avg_price or 0, 98.80, places=6)
        self.assertAlmostEqual(position.avg_cost or 0, 0.9880, places=6)

    def test_foreign_buy_without_rate_in_cache_is_refused(self) -> None:
        card_id = self._usd_card()
        # Nessun tasso in cache alla data: un costo salvato a 1:1 resterebbe
        # sbagliato anche dopo aver scaricato i cambi.
        with self.assertRaises(RealPortfolioError) as raised:
            self._buy(card_id, 5, 10, 100)
        self.assertIn("Nessun cambio USD/EUR", str(raised.exception))
        self.assertEqual(list_transactions(self.portfolio_id), [])
        self._buy(card_id, 5, 10, 100, fx_rate=0.9)  # col cambio della contabile
        warnings = self.service.performance(self.user_id, self.portfolio_id).warnings
        self.assertFalse(any("cambio 1" in w for w in warnings), warnings)
        # Un'operazione salvata prima della regola resta visibile come errore.
        with transaction() as c:
            c.execute("UPDATE portfolio_transactions SET fx_rate=1")
        warnings = self.service.performance(self.user_id, self.portfolio_id).warnings
        self.assertTrue(any("registrate con cambio 1" in w for w in warnings), warnings)

    def test_an_inverted_rate_is_refused(self) -> None:
        card_id = self._usd_card()
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": "2026-01-05",
                    "close": 0.92,
                    "adj_close": 0.92,
                    "fetched_at": "2026-01-05T00:00:00Z",
                }
            ],
        )
        with self.assertRaises(RealPortfolioError) as raised:
            self._buy(card_id, 5, 10, 100, fx_rate=1.087)  # dollari per euro
        self.assertIn("euro per 1 USD", str(raised.exception))
        self._buy(card_id, 5, 10, 100, fx_rate=0.93)  # la contabile, non la cache


class XirrTests(unittest.TestCase):
    def test_portfolio_reinvestment_rate_and_ambiguous_warning(self) -> None:
        service = RealPortfolioService()
        for amounts, expected in (
            ([-1000, 100, -500, 1400], 0.0),
            ([-100, 600, -1100, 600], None),
        ):
            with self.subTest(amounts=amounts):
                transactions = [
                    {
                        "trade_date": (
                            dt.date(2020, 1, 1) + dt.timedelta(days=365 * i)
                        ).isoformat(),
                        "amount_eur": amount,
                    }
                    for i, amount in enumerate(amounts)
                ]
                warnings = []
                self.assertEqual(service._xirr_pct(transactions, 0, warnings), expected)
                if expected is None:
                    self.assertEqual(len(warnings), 1)
                    self.assertIn(
                        "non è stato possibile verificare un tasso unico", warnings[0]
                    )
                    self.assertIn("TWR", warnings[0])
                else:
                    self.assertEqual(warnings, [])

    def test_known_xirr_value(self) -> None:
        # Esempio classico: -1000 il 1/1, +1100 il 31/12 -> ~10%
        flows = [
            (dt.date(2025, 1, 1), -1000.0),
            (dt.date(2025, 12, 31), 1100.0),
        ]
        rate = xirr(flows)
        self.assertIsNotNone(rate)
        assert rate is not None
        self.assertAlmostEqual(rate, 0.1003, places=3)

    def test_same_sign_flows_return_none(self) -> None:
        flows = [
            (dt.date(2025, 1, 1), -1000.0),
            (dt.date(2025, 6, 1), -500.0),
        ]
        self.assertIsNone(xirr(flows))

    def test_extreme_return_above_1000_percent(self) -> None:
        # Un rendimento oltre il vecchio tetto fisso del bracket (+1000%):
        # -1 diventa 100 in un anno (bisestile: t=366/365.25), tasso ~9806%.
        # Prima tornava None.
        flows = [
            (dt.date(2024, 1, 1), -1.0),
            (dt.date(2025, 1, 1), 100.0),
        ]
        rate = xirr(flows)
        self.assertIsNotNone(rate)
        assert rate is not None
        self.assertAlmostEqual(rate, 98.06, delta=0.1)

    def test_short_period_gain_stays_computable(self) -> None:
        # Guadagno modesto ma su una settimana: annualizzato supera di molto
        # il 1000% e deve comunque produrre un numero, non None.
        flows = [
            (dt.date(2025, 1, 1), -100.0),
            (dt.date(2025, 1, 8), -100.0),
            (dt.date(2025, 1, 15), 230.0),
        ]
        rate = xirr(flows)
        self.assertIsNotNone(rate)
        assert rate is not None
        self.assertGreater(rate, 10.0)


class OverviewTests(RealPortfolioTestCase):
    def test_overview_aggregates_accounts_and_portfolios(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        self._set_price("IE00B4L5Y983", 120)
        overview = self.service.overview(self.user_id)
        self.assertEqual(len(overview.accounts), 1)
        self.assertAlmostEqual(overview.accounts_total_balance, 9000.0)
        self.assertEqual(len(overview.portfolios), 1)
        self.assertAlmostEqual(overview.portfolios_total_value, 1200.0)
        self.assertAlmostEqual(overview.total_wealth, 10200.0)
        self.assertIsNotNone(overview.xirr_pct)
        self.assertIsNotNone(overview.composition)
        assert overview.composition is not None
        self.assertAlmostEqual(
            overview.composition.total_market_value or 0, 1200.0, places=2
        )


class OverviewPartialCoverageTests(RealPortfolioTestCase):
    def test_unpriceable_position_does_not_fake_a_loss(self) -> None:
        """Una posizione senza prezzo non deve produrre una perdita inventata.

        Il totale sommava il carico di TUTTI i portafogli ma il controvalore
        solo di quelli prezzabili: mv 1200 contro carico 1200+500 mostrava
        -500 di minusvalenza dove c'era solo un dato mancante.
        """
        # Portafoglio 1: ETF prezzato, in guadagno.
        self._buy(self.etf_id, 5, 10, 100)
        self._set_price("IE00B4L5Y983", 120)

        # Portafoglio 2: posizione senza alcun prezzo in cache.
        second_portfolio = self.portfolios.create(
            self.user_id,
            PortfolioCreateRequest(name="Secondo", kind="real"),
        ).id
        self.service.create_transaction(
            self.user_id,
            second_portfolio,
            TransactionCreateRequest(
                card_id=self.bond_id,
                type="buy",
                trade_date=dt.date(2026, 1, 5),
                quantity=500,
                price=100,
            ),
        )

        overview = self.service.overview(self.user_id)
        # Il carico resta la somma vera di tutti i portafogli.
        self.assertGreater(overview.totals.cost_basis, 1000.0)
        # Il controvalore parziale si mostra, ma il P&L non si inventa.
        self.assertIsNotNone(overview.totals.market_value)
        self.assertIsNone(overview.totals.unrealized_pnl)
        self.assertIsNone(overview.totals.unrealized_pnl_pct)
        self.assertIsNone(overview.totals.total_pnl)
        # La riga del portafoglio non prezzabile dice "n.d." anche lei.
        second_item = next(
            item for item in overview.portfolios if item.name == "Secondo"
        )
        self.assertIsNone(second_item.unrealized_pnl)
        # E almeno un warning spiega la copertura incompleta.
        self.assertTrue(overview.warnings)

    def test_full_coverage_still_computes_pnl(self) -> None:
        self._buy(self.etf_id, 5, 10, 100)
        self._set_price("IE00B4L5Y983", 120)
        overview = self.service.overview(self.user_id)
        self.assertIsNotNone(overview.totals.unrealized_pnl)
        self.assertAlmostEqual(overview.totals.unrealized_pnl or 0, 200.0, places=2)


class ArchivedCardCurrencyTests(RealPortfolioTestCase):
    def test_an_archived_card_still_held_keeps_its_currency(self) -> None:
        # L'elenco delle valute alimenta l'aggiornamento dei cambi. Escludeva le schede
        # archiviate: archiviare una scheda in dollari che si possiede ancora spegneva
        # il tasso USD/EUR, e senza il tasso quella posizione perdeva il controvalore.
        # Archiviare, che dovrebbe essere innocuo, cancellava un pezzo di patrimonio.
        from app.db.instrument_cards import list_card_currencies, update_instrument_card

        card_id = str(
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
        self._buy(card_id, 5, 10, 100, fx_rate=0.9)
        update_instrument_card(card_id, {"status": "archived"}, {"status"})

        self.assertIn("USD", list_card_currencies())


class MaturedInstrumentTests(RealPortfolioTestCase):
    def _matured_card(self, kind: str, redemption: float | None) -> str:
        payload = {
            "primary_identifier": "IE00BYXYYK40",
            "primary_identifier_type": "isin",
            "instrument_type": kind,
            "isin": "IE00BYXYYK40",
            "name": "iBonds 2026",
            "currency": "EUR",
            "morningstar_item_range": 0,
            "status": "active",
            "maturity_date": "2026-01-20",
        }
        if redemption is not None:
            payload["redemption_price"] = redemption
        return str(insert_instrument_card(payload)["id"])

    def test_a_matured_etf_without_a_redemption_price_is_not_valued(self) -> None:
        # Un ETF a scadenza liquida al NAV finale, e quel NAV non si inventa. Meglio
        # nessun controvalore che uno falso: l'ultimo prezzo di borsa non e' il rimborso.
        card_id = self._matured_card("etf", redemption=None)
        self._buy(card_id, 5, 100, 5.0)
        self._set_price("IE00BYXYYK40", 4.90, day="2026-01-19")

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]

        self.assertIsNone(position.market_value)
        self.assertTrue(
            any("prezzo di rimborso" in w for w in position.warnings), position.warnings
        )
        self.assertIsNone(performance.totals.market_value)

    def test_a_matured_etf_with_a_redemption_price_is_valued_at_it(self) -> None:
        # E senza dividere per 100: un ETF non quota in corso.
        card_id = self._matured_card("etf", redemption=5.02)
        self._buy(card_id, 5, 100, 5.0)
        self._set_price("IE00BYXYYK40", 4.90, day="2026-01-19")

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = performance.positions[0]

        self.assertAlmostEqual(position.last_price or 0, 5.02)
        self.assertAlmostEqual(position.market_value or 0, 502.0, places=2)
        self.assertTrue(any("scaduto" in w.lower() for w in position.warnings))


class ForeignDividendTests(RealPortfolioTestCase):
    """Il dividendo di un titolo estero si incassa nella valuta del titolo.

    Il cambio veniva salvato sulla riga ma non applicato: 100 dollari di dividendo
    Apple diventavano 100 euro, in silenzio. Ora l'importo e' il LORDO in valuta, e la
    ritenuta e' un campo suo, cosi' finisce nelle imposte pagate invece di sparire
    dentro un importo gia' netto.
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

    def test_dividend_in_dollars_is_converted_to_euro(self) -> None:
        card_id = self._usd_card()
        created = self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="dividend",
                trade_date=dt.date(2026, 3, 1),
                amount=100,
                fx_rate=0.92,
            ),
        )

        self.assertAlmostEqual(created.amount_eur, 92.0, places=2)

    def test_withholding_tax_lowers_the_cash_and_is_counted(self) -> None:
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
                fx_rate=0.92,
            ),
        )
        created = self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="dividend",
                trade_date=dt.date(2026, 3, 1),
                amount=100,
                tax=26,
                tax_currency="USD",
                fx_rate=0.92,
            ),
        )

        # (100 - 26) dollari x 0,92 = 68,08 euro incassati.
        self.assertAlmostEqual(created.amount_eur, 68.08, places=2)

        performance = self.service.performance(self.user_id, self.portfolio_id)
        position = next(p for p in performance.positions if p.card_id == card_id)
        self.assertAlmostEqual(position.dividends, 68.08, places=2)
        self.assertAlmostEqual(position.taxes_paid, 23.92, places=2)  # 26 x 0,92

    def test_editing_a_dividend_keeps_the_amount(self) -> None:
        card_id = self._usd_card()
        created = self.service.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="dividend",
                trade_date=dt.date(2026, 3, 1),
                amount=100,
                fees=2,
                fx_rate=0.92,
            ),
        )

        updated = self.service.update_transaction(
            self.user_id,
            self.portfolio_id,
            created.id,
            TransactionUpdateRequest(note="dividendo trimestrale"),
        )

        # 100 x 0,92 - 2 = 90: il lordo e' una colonna, non si ricava piu' dal flusso.
        self.assertAlmostEqual(created.amount_eur, 90.0, places=2)
        self.assertAlmostEqual(updated.amount_eur, 90.0, places=2)
        self.assertAlmostEqual(updated.amount or 0, 100.0, places=2)


if __name__ == "__main__":
    unittest.main()
