from __future__ import annotations

import datetime as dt
import unittest

from _portfolio_support import HISTORY_END, PortfolioHistoryTestCase
from app.db.cache import upsert_prices
from app.schemas.portfolio import PortfolioCreateRequest
from app.schemas.transactions import TransactionCreateRequest
from app.services.portfolios import PortfolioService
from app.services.position_replay import replay
from app.services.real_portfolios import RealPortfolioService


class QuantityStepTests(PortfolioHistoryTestCase):
    def test_the_curve_starts_on_the_trade_date_and_not_before(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-05": 100.0, "2026-01-10": 110.0})
        self._buy(card, day=10, quantity=3, price=110.0)

        history = self._history()

        # Il 5 gennaio c'e' gia' un prezzo in cache, ma il portafoglio non
        # esisteva: la curva non deve inventarsi un punto a zero.
        self.assertEqual(history.start_date, "2026-01-10")
        self.assertIsNone(self._value_on(history, "2026-01-05"))
        self.assertEqual(self._value_on(history, "2026-01-10"), 330.0)

    def test_valuation_uses_the_nav_and_not_the_total_return_series(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0})
        self._buy(card, day=10, quantity=10, price=100.0)

        history = self._history()

        # adj_close vale 130: sarebbe un +30% inventato.
        self.assertEqual(self._value_on(history, "2026-01-10"), 1000.0)

    def test_a_sale_reduces_the_value_and_the_net_invested(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 100.0})
        self._buy(card, day=10, quantity=10, price=100.0)
        self._sell(card, day=20, quantity=4, price=100.0)

        history = self._history()
        points = {point.date: point for point in history.points}

        self.assertEqual(points["2026-01-10"].value_eur, 1000.0)
        self.assertEqual(points["2026-01-10"].net_invested_eur, 1000.0)
        self.assertEqual(points["2026-01-20"].value_eur, 600.0)
        self.assertEqual(points["2026-01-20"].net_invested_eur, 600.0)

    def test_a_dividend_does_not_inflate_the_value(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 100.0})
        self._buy(card, day=10, quantity=10, price=100.0)
        self._dividend(card, day=20, amount=50.0)

        points = {point.date: point for point in self._history().points}

        self.assertEqual(points["2026-01-20"].value_eur, 1000.0)
        self.assertEqual(points["2026-01-20"].dividends_eur, 50.0)
        self.assertEqual(points["2026-01-10"].dividends_eur, 0.0)


class BondTests(PortfolioHistoryTestCase):
    def test_bond_prices_are_a_percentage_of_the_nominal(self) -> None:
        card = self._card(
            "IT0005425233", "BTP", instrument_type="bond", issuer_type="government"
        )
        self._prices("IT0005425233", {"2026-01-10": 98.0})
        self._buy(card, day=10, quantity=10000, price=98.0)

        # 10.000 di nominale a 98 valgono 9.800 euro, non 980.000.
        self.assertEqual(self._value_on(self._history(), "2026-01-10"), 9800.0)


class MaturityAndStalePriceTests(PortfolioHistoryTestCase):
    def test_a_matured_bond_is_worth_its_redemption_not_its_last_price(self) -> None:
        # Dopo la scadenza il titolo sparisce dai listini: l'ultimo prezzo di mercato non
        # e' piu' il suo valore. Rimborsa alla pari.
        card = self._card(
            "IT0005425233", "BTP", instrument_type="bond", maturity_date="2026-01-15"
        )
        self._prices("IT0005425233", {"2026-01-10": 98.0})
        self._buy(card, day=10, quantity=10000, price=98.0)

        # Il 10 gennaio quota 98: 10.000 di nominale valgono 9.800 euro.
        history = self._history()
        self.assertEqual(self._value_on(history, "2026-01-10"), 9800.0)
        # Dopo la scadenza (15 gennaio) rimborsa alla pari: 10.000, non 9.800.
        self.assertEqual(history.points[-1].value_eur, 10000.0)

    def test_the_curve_stops_at_a_maturity_without_a_redemption_price(self) -> None:
        # Un ETF a scadenza liquida al NAV finale, e quel NAV non lo sappiamo. Da quel
        # giorno il portafoglio non ha un valore che si possa dire: la curva si ferma
        # invece di proseguire sull'ultimo prezzo di borsa, che non e' il rimborso.
        card = self._card("IE00BYXYYK40", "iBonds 2026", maturity_date="2026-01-15")
        self._prices("IE00BYXYYK40", {"2026-01-10": 5.0, "2026-01-14": 4.9})
        self._buy(card, day=10, quantity=100, price=5.0)

        history = self._history()
        days = [point.date for point in history.points]

        self.assertTrue(days)
        self.assertLess(max(days), "2026-01-15")
        self.assertTrue(
            any("senza un prezzo di rimborso" in w for w in history.warnings),
            history.warnings,
        )

    def test_prices_that_end_early_are_declared_not_hidden(self) -> None:
        # I prezzi finiscono a meta' storia e la curva tiene il titolo fermo a quel
        # valore. Lo faceva gia', ma in silenzio -- ed e' cosi' che un delistato resta
        # nel patrimonio per sempre.
        alive = self._card("IE00B4L5Y983", "MSCI World")
        dead = self._card("IE00B3RBWM25", "Delistato")
        # La curva arriva al 31 gennaio: il vivo ha prezzi fino in fondo, il morto si
        # ferma il 10.
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-31": 110.0})
        self._prices("IE00B3RBWM25", {"2026-01-10": 50.0})
        self._buy(alive, day=10, quantity=10, price=100.0)
        self._buy(dead, day=10, quantity=10, price=50.0)

        history = self._history()

        self.assertTrue(
            any("i prezzi finiscono il" in w for w in history.warnings),
            history.warnings,
        )
        self.assertTrue(any("Delistato" in w for w in history.warnings))


class CurrencyTests(PortfolioHistoryTestCase):
    def test_the_rate_of_the_day_is_used_not_the_latest_one(self) -> None:
        card = self._card(
            "US0378331005", "Apple", instrument_type="stock", currency="USD"
        )
        self._prices("US0378331005", {"2026-01-10": 200.0, "2026-01-20": 200.0})
        self._rates("USD", {"2026-01-10": 0.90, "2026-01-20": 0.80})
        self._buy(card, day=10, quantity=10, price=200.0)

        points = {point.date: point for point in self._history().points}

        # Stesso prezzo, cambio diverso: il controvalore in euro deve scendere.
        self.assertEqual(points["2026-01-10"].value_eur, 1800.0)
        self.assertEqual(points["2026-01-20"].value_eur, 1600.0)

    def test_a_missing_rate_excludes_the_position_and_warns(self) -> None:
        card = self._card(
            "US0378331005", "Apple", instrument_type="stock", currency="USD"
        )
        self._prices("US0378331005", {"2026-01-10": 200.0})
        self._buy(card, day=10, quantity=10, price=200.0, fx_rate=0.9)

        history = self._history()

        # Mai 1:1: la posizione esce dalla curva e il motivo si legge.
        self.assertEqual(history.points, [])
        self.assertTrue(any("cambio" in warning for warning in history.warnings))


class CoverageTests(PortfolioHistoryTestCase):
    def test_the_series_starts_when_every_open_position_has_a_price(self) -> None:
        first = self._card("IE00B4L5Y983", "MSCI World")
        second = self._card("IE00B3RBWM25", "All-World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 100.0})
        self._prices("IE00B3RBWM25", {"2026-01-20": 50.0})
        self._buy(first, day=10, quantity=10, price=100.0)
        self._buy(second, day=10, quantity=10, price=50.0)

        history = self._history()
        days = [point.date for point in history.points]

        # Il 10 gennaio manca il prezzo del secondo ETF: sommare solo il primo
        # disegnerebbe un gradino che sembra una perdita.
        self.assertNotIn("2026-01-10", days)
        self.assertEqual(self._value_on(history, "2026-01-20"), 1500.0)

        # E l'avviso dice di chi e' la colpa. Dirlo soltanto in generale era vero
        # e inservibile: su dieci titoli non c'era modo di sapere quale sistemare,
        # e la storia di tutti gli altri poteva sparire per un prezzo mancante.
        avviso = next(w for w in history.warnings if "L'andamento parte dopo" in w)
        self.assertIn("All-World", avviso)
        self.assertNotIn("MSCI World", avviso)
        self.assertIn("2026-01-10", avviso)

    def test_a_position_without_any_price_is_excluded_and_reported(self) -> None:
        priced = self._card("IE00B4L5Y983", "MSCI World")
        unpriced = self._card("IE00B3RBWM25", "All-World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0})
        self._buy(priced, day=10, quantity=10, price=100.0)
        self._buy(unpriced, day=10, quantity=10, price=50.0)

        history = self._history()

        self.assertEqual(self._value_on(history, "2026-01-10"), 1000.0)
        self.assertTrue(any("nessun prezzo" in warning for warning in history.warnings))
        # Il valore mostrato e' parziale: il flag avvisa il frontend di non
        # derivarci sopra un "guadagno" che sarebbe inventato.
        self.assertFalse(history.value_complete)

    def test_a_bond_is_priced_through_its_yahoo_symbol(self) -> None:
        """Anche la curva deve trovare i prezzi Yahoo di un'obbligazione.

        Stessa radice del gemello in test_real_portfolios: il ticker vive sulla
        scheda, e finche' non viaggiava con l'operazione la posizione finiva fra
        quelle "senza prezzo" -- che qui non e' solo un avviso, e' un pezzo di
        curva che non viene disegnato.
        """
        bond = self._card(
            "IT0005611741",
            "BTP quotato su Yahoo",
            instrument_type="bond",
            yahoo_symbol="BTP.MI",
        )
        upsert_prices(
            "yahoo",
            "BTP.MI",
            [
                {
                    "trade_date": day,
                    "close": value,
                    "adj_close": value,
                    "fetched_at": "2026-01-31T00:00:00Z",
                }
                # Fino in fondo al periodo: un solo prezzo farebbe scattare
                # l'avviso sul ritardo, che qui non c'entra.
                for day, value in {"2026-01-10": 99.5, "2026-01-31": 99.5}.items()
            ],
        )
        self._buy(bond, day=10, quantity=10000, price=98.0)

        history = self._history()

        # 10.000 nominali al corso 99,5: il corso vale /100.
        self.assertEqual(self._value_on(history, "2026-01-10"), 9950.0)
        self.assertTrue(history.value_complete)
        self.assertEqual(history.warnings, [])

    def test_the_warning_names_every_position_that_is_holding_things_up(self) -> None:
        """Se a bloccare sono in due, si nominano in due.

        Nominarne uno solo manderebbe a sistemare una scheda per poi ritrovare
        la curva troncata dall'altra, senza spiegazione.
        """
        primo = self._card("IE00B4L5Y983", "MSCI World")
        secondo = self._card("IE00B3RBWM25", "All-World")
        terzo = self._card("IE00B5BMR087", "S&P 500")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 100.0})
        self._prices("IE00B3RBWM25", {"2026-01-20": 50.0})
        self._prices("IE00B5BMR087", {"2026-01-20": 20.0})
        self._buy(primo, day=10, quantity=10, price=100.0)
        self._buy(secondo, day=10, quantity=10, price=50.0)
        self._buy(terzo, day=10, quantity=10, price=20.0)

        avviso = next(
            w for w in self._history().warnings if "L'andamento parte dopo" in w
        )
        self.assertIn("All-World", avviso)
        self.assertIn("S&P 500", avviso)
        self.assertNotIn("MSCI World", avviso)

    def test_a_matured_bond_no_longer_truncates_in_silence(self) -> None:
        """Il caso misurato nel referto, con la spiegazione che allora mancava.

        Un'obbligazione scaduta e senza prezzi non viene esclusa dalla curva --
        un valore ce l'ha, il corso di rimborso -- ma solo dal giorno della
        scadenza: prima di allora e' un buco, e tutta la storia dell'ETF che le
        sta accanto spariva con lei. L'avviso diceva soltanto che il valore
        sarebbe stato parziale, e non che a tenerlo fermo era il BTP.

        Indica anche il rimedio piu' corto, che e' un prezzo solo alla data
        d'acquisto: da li' in poi la serie riporta in avanti l'ultimo noto.
        """
        etf = self._card("IE00B4L5Y983", "MSCI World")
        bond = self._card(
            "IT0004356843",
            "BTP scaduto a gennaio",
            instrument_type="bond",
            maturity_date="2026-01-20",
        )
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.001))
        self._buy(etf, day=2, quantity=10, price=100.0)
        self._buy(bond, day=2, quantity=10000, price=98.0)

        history = self._history()
        # La curva parte alla scadenza, non all'acquisto: il buco c'e' davvero.
        self.assertIsNone(self._value_on(history, "2026-01-05"))
        avviso = next(w for w in history.warnings if "L'andamento parte dopo" in w)
        self.assertIn("BTP scaduto a gennaio", avviso)
        self.assertNotIn("MSCI World", avviso)
        self.assertIn("registrane uno manuale", avviso)

    def test_an_unreadable_maturity_does_not_bring_down_the_curve(self) -> None:
        """Una scadenza che data non e' vale come una scadenza assente.

        Le richieste ora la validano, ma non e' l'unica via da cui arriva: i
        profili dei fornitori scrivono sulla scheda dopo la validazione. Prima
        un valore storto faceva cadere l'intero andamento con un 500 -- una
        pagina che con le schede non c'entra, per il campo di una scheda sola.
        """
        card = self._card("IE00B4L5Y983", "MSCI World", maturity_date="marzo 2031")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0})
        self._buy(card, day=10, quantity=10, price=100.0)

        history = self._history()

        # Non solo non esplode: la posizione e' valorizzata come se scadenza
        # non ne avesse, che e' l'unica lettura onesta di un campo illeggibile.
        self.assertEqual(self._value_on(history, "2026-01-10"), 1000.0)
        self.assertTrue(history.value_complete)

    def test_full_coverage_marks_the_value_as_complete(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0})
        self._buy(card, day=10, quantity=10, price=100.0)
        self.assertTrue(self._history().value_complete)

    def test_wealth_history_is_partial_if_any_portfolio_is_unpriced(self) -> None:
        # Portafoglio 1 (quello di fixture): prezzato.
        priced = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0})
        self._buy(priced, day=10, quantity=10, price=100.0)

        # Portafoglio 2: posizione senza alcun prezzo. Sparisce dal valore
        # della curva ma il suo investito resta nei punti: senza flag il
        # "guadagno" del patrimonio sarebbe inventato.
        second_portfolio = (
            PortfolioService()
            .create(self.user_id, PortfolioCreateRequest(name="Secondo", kind="real"))
            .id
        )
        unpriced = self._card("IE00B3RBWM25", "All-World")
        self.transactions.create_transaction(
            self.user_id,
            second_portfolio,
            TransactionCreateRequest(
                card_id=unpriced,
                type="buy",
                trade_date=dt.date(2026, 1, 10),
                quantity=10,
                price=50.0,
            ),
        )

        wealth = self.service.build_wealth(self.user_id, None, HISTORY_END)
        self.assertFalse(wealth.value_complete)

    def test_no_transactions_yield_no_points(self) -> None:
        self.assertEqual(self._history().points, [])


class AgreementWithPerformanceTests(PortfolioHistoryTestCase):
    """L'ultimo punto della curva e il controvalore della tabella sono due
    strade diverse allo stesso numero: se divergono, una delle due sbaglia."""

    def test_last_point_matches_the_market_value_in_euro(self) -> None:
        etf = self._card("IE00B4L5Y983", "MSCI World")
        stock = self._card(
            "US0378331005", "Apple", instrument_type="stock", currency="USD"
        )
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 105.0})
        self._prices("US0378331005", {"2026-01-10": 200.0, "2026-01-20": 210.0})
        self._rates("USD", {"2026-01-10": 0.90, "2026-01-20": 0.80})
        self._buy(etf, day=10, quantity=10, price=100.0)
        self._buy(stock, day=10, quantity=5, price=200.0)
        self._sell(etf, day=20, quantity=4, price=105.0)

        history = self._history()
        performance = self.transactions.performance(self.user_id, self.portfolio_id)

        assert performance.totals.market_value is not None
        self.assertAlmostEqual(
            history.points[-1].value_eur, performance.totals.market_value, places=2
        )


class PinnedListingValuationTests(PortfolioHistoryTestCase):
    """Le schede ancorate a un listing tengono i prezzi sotto il securityID.

    Chi valorizza deve cercarli li'. Passare in giro l'ISIN senza il securityID
    fa sparire il prezzo, e la posizione risulta non valorizzabile: e' un modo
    silenzioso di sbagliare, quindi va tenuto sotto test.
    """

    def test_the_position_is_valued_from_the_pinned_listing(self) -> None:
        card = self._card(
            "IE00B4L5Y983",
            "MSCI World",
            morningstar_security_id="0P0000TSO8",
        )
        # I prezzi stanno sotto il listing, non sotto l'ISIN.
        self._prices("0P0000TSO8", {"2026-01-10": 100.0, "2026-01-20": 120.0})
        self._buy(card, day=10, quantity=2, price=100.0)

        performance = RealPortfolioService().performance(
            self.user_id, self.portfolio_id
        )
        position = performance.positions[0]

        self.assertEqual(position.last_price, 120.0)
        self.assertEqual(position.market_value, 240.0)
        self.assertEqual(position.warnings, [])

        history = self.service.build(self.user_id, self.portfolio_id, None, HISTORY_END)
        values = {point.date: point.value_eur for point in history.points}
        self.assertEqual(values["2026-01-20"], 240.0)

    def test_two_cards_with_same_isin_keep_their_listing_prices_separate(self) -> None:
        milan = self._card(
            "IE00B4L5Y983",
            "MSCI World Milano",
            morningstar_security_id="LISTING-EUR",
        )
        london = self._card(
            "IE00B4L5Y983",
            "MSCI World Londra",
            morningstar_security_id="LISTING-USD",
        )
        self._prices("LISTING-EUR", {"2026-01-20": 110.0})
        self._prices("LISTING-USD", {"2026-01-20": 210.0})
        self._buy(milan, day=10, quantity=1, price=100.0)
        self._buy(london, day=10, quantity=2, price=200.0)

        performance = RealPortfolioService().performance(
            self.user_id, self.portfolio_id
        )
        positions = {position.card_id: position for position in performance.positions}

        self.assertEqual(positions[milan].last_price, 110.0)
        self.assertEqual(positions[milan].market_value, 110.0)
        self.assertEqual(positions[london].last_price, 210.0)
        self.assertEqual(positions[london].market_value, 420.0)


class WealthHistoryTests(PortfolioHistoryTestCase):
    def test_account_balance_is_rebuilt_backwards_from_the_movements(self) -> None:
        from app.schemas.accounts import AccountCreateRequest, MovementCreateRequest
        from app.services.accounts import AccountService

        accounts = AccountService()
        account_id = accounts.create(
            self.user_id, AccountCreateRequest(name="Conto", opening_balance=1000.0)
        ).id
        accounts.create_movement(
            self.user_id,
            account_id,
            MovementCreateRequest(
                movement_date=dt.date(2026, 1, 15),
                amount=500.0,
                category="altre entrate",
            ),
        )

        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 100.0})
        self._buy(card, day=10, quantity=1, price=100.0)

        history = self.service.build_wealth(self.user_id, None, HISTORY_END)
        points = {point.date: point for point in history.points}

        self.assertTrue(history.includes_accounts)
        # Prima del versamento il conto valeva 1.000, dopo 1.500. Il portafoglio
        # vale 100 in entrambe le date.
        self.assertEqual(points["2026-01-10"].value_eur, 1100.0)
        self.assertEqual(points["2026-01-20"].value_eur, 1600.0)
        self.assertTrue(any("movimenti registrati" in w for w in history.warnings))


class TwrAndDrawdownTests(PortfolioHistoryTestCase):
    def test_without_flows_twr_equals_the_simple_price_return(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 110.0})
        self._buy(card, day=10, quantity=10, price=100.0)

        history = self._history()

        # Prezzo +10%, nessun versamento intermedio: TWR = 10%.
        self.assertAlmostEqual(history.twr_pct, 10.0, places=2)
        self.assertAlmostEqual(history.points[-1].twr_index, 110.0, places=2)

    def test_an_extra_contribution_does_not_move_the_twr(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices(
            "IE00B4L5Y983",
            {"2026-01-10": 100.0, "2026-01-15": 100.0, "2026-01-20": 110.0},
        )
        self._buy(card, day=10, quantity=10, price=100.0)
        self._buy(card, day=15, quantity=10, price=100.0)  # prezzo piatto quel giorno

        history = self._history()
        points = {p.date: p for p in history.points}

        # Il valore raddoppia il 15 (nuovo versamento), ma l'indice TWR resta 100:
        # aggiungere denaro non e' rendimento. E' il punto che distingue TWR da valore.
        self.assertEqual(points["2026-01-15"].value_eur, 2000.0)
        self.assertAlmostEqual(points["2026-01-15"].twr_index, 100.0, places=2)
        # Poi +10% di prezzo: TWR finale 10%, anche se il capitale investito e' cambiato.
        self.assertAlmostEqual(history.twr_pct, 10.0, places=2)

    def test_drawdown_is_zero_at_new_highs_and_ignores_withdrawals(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices(
            "IE00B4L5Y983",
            {
                "2026-01-10": 100.0,
                "2026-01-15": 80.0,
                "2026-01-20": 120.0,
                "2026-01-25": 120.0,
            },
        )
        self._buy(card, day=10, quantity=10, price=100.0)
        self._sell(
            card, day=25, quantity=5, price=120.0
        )  # prelievo: non e' una perdita

        history = self._history()
        points = {p.date: p for p in history.points}

        self.assertEqual(points["2026-01-10"].drawdown_pct, 0.0)
        self.assertAlmostEqual(
            points["2026-01-15"].drawdown_pct, -20.0, places=2
        )  # 100 -> 80
        self.assertEqual(points["2026-01-20"].drawdown_pct, 0.0)  # nuovo massimo
        # La vendita del 25 dimezza il valore ma non e' un drawdown: l'indice non cala.
        self.assertEqual(points["2026-01-25"].drawdown_pct, 0.0)
        self.assertAlmostEqual(history.max_drawdown_pct, -20.0, places=2)

    def test_a_distributing_dividend_counts_as_return_not_a_loss(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        # Il NAV cala di 2 allo stacco: senza riaggiungere il dividendo, il TWR
        # segnerebbe una perdita che non c'e' stata.
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 98.0})
        self._buy(card, day=10, quantity=10, price=100.0)
        self._dividend(card, day=20, amount=20.0)

        history = self._history()

        # Valore 980 + dividendo 20 = 1000: rendimento nullo, non -2%.
        self.assertAlmostEqual(history.twr_pct, 0.0, places=2)

    def test_a_curve_that_ends_in_the_past_ignores_the_movements_that_came_after(
        self,
    ) -> None:
        """Il saldo di un giorno non dipende da quando si chiede la curva.

        'balance' e' il saldo di oggi: chiedendo una curva che finisce prima, i
        movimenti fra la fine della curva e oggi vanno comunque tolti. Prima non
        lo erano, e lo stesso giorno valeva due cifre diverse a seconda di 'end'.
        """
        from app.schemas.accounts import AccountCreateRequest, MovementCreateRequest
        from app.services.accounts import AccountService

        accounts = AccountService()
        account_id = accounts.create(
            self.user_id, AccountCreateRequest(name="Conto", opening_balance=1000.0)
        ).id
        # Un versamento DOPO la fine della curva richiesta.
        accounts.create_movement(
            self.user_id,
            account_id,
            MovementCreateRequest(
                movement_date=dt.date(2026, 1, 25),
                amount=500.0,
                category="altre entrate",
            ),
        )

        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0})
        self._buy(card, day=10, quantity=1, price=100.0)

        truncated = self.service.build_wealth(self.user_id, None, dt.date(2026, 1, 20))
        full = self.service.build_wealth(self.user_id, None, HISTORY_END)

        day = "2026-01-10"
        truncated_value = {p.date: p.value_eur for p in truncated.points}[day]
        full_value = {p.date: p.value_eur for p in full.points}[day]

        # Il 10 gennaio il conto valeva 1.000 (il versamento e' del 25) e il
        # portafoglio 100: 1.100, comunque si chieda la curva.
        self.assertEqual(truncated_value, 1100.0)
        self.assertEqual(truncated_value, full_value)


class WealthTwrTests(PortfolioHistoryTestCase):
    """Il TWR del patrimonio: quello della sola componente investita.

    E' il TWR del "portafoglio unione" -- stessa formula del singolo, con le
    operazioni di tutti i membri come flussi esterni. La liquidita' dei conti
    resta fuori: un bonifico muove il valore, non il rendimento.
    """

    def _second_portfolio(self) -> str:
        return (
            PortfolioService()
            .create(self.user_id, PortfolioCreateRequest(name="Secondo", kind="real"))
            .id
        )

    def _account_with_deposit(self, day: int, amount: float) -> str:
        from app.schemas.accounts import AccountCreateRequest, MovementCreateRequest
        from app.services.accounts import AccountService

        accounts = AccountService()
        account_id = accounts.create(
            self.user_id, AccountCreateRequest(name="Conto", opening_balance=1000.0)
        ).id
        accounts.create_movement(
            self.user_id,
            account_id,
            MovementCreateRequest(
                movement_date=dt.date(2026, 1, day),
                amount=amount,
                category="altre entrate",
            ),
        )
        return account_id

    def test_wealth_twr_matches_the_portfolio_twr_when_there_is_one(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 110.0})
        self._buy(card, day=10, quantity=10, price=100.0)

        wealth = self.service.build_wealth(self.user_id, None, HISTORY_END)

        # Un solo portafoglio e nessun conto: l'unione e' il portafoglio stesso.
        self.assertAlmostEqual(wealth.twr_pct, self._history().twr_pct, places=4)
        self.assertAlmostEqual(wealth.twr_pct, 10.0, places=2)

    def test_a_deposit_on_the_account_moves_the_value_but_not_the_twr(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 110.0})
        self._buy(card, day=10, quantity=10, price=100.0)
        self._account_with_deposit(day=15, amount=5000.0)

        wealth = self.service.build_wealth(self.user_id, None, HISTORY_END)
        points = {p.date: p for p in wealth.points}

        # Il valore fa lo scalino del bonifico; l'indice no: la liquidita'
        # non e' un rendimento degli strumenti.
        self.assertTrue(wealth.includes_accounts)
        self.assertAlmostEqual(wealth.twr_pct, 10.0, places=2)
        self.assertAlmostEqual(points["2026-01-15"].twr_index, 100.0, places=2)
        self.assertEqual(points["2026-01-15"].value_eur, 7000.0)

    def test_two_portfolios_aggregate_like_a_single_union_portfolio(self) -> None:
        first = self._card("IE00B4L5Y983", "MSCI World")
        second = self._card("IE00B3RBWM25", "All-World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 110.0})
        self._prices("IE00B3RBWM25", {"2026-01-10": 50.0, "2026-01-20": 50.0})
        self._buy(first, day=10, quantity=10, price=100.0)
        self.transactions.create_transaction(
            self.user_id,
            self._second_portfolio(),
            TransactionCreateRequest(
                card_id=second,
                type="buy",
                trade_date=dt.date(2026, 1, 10),
                quantity=10,
                price=50.0,
            ),
        )

        wealth = self.service.build_wealth(self.user_id, None, HISTORY_END)

        # 1.500 investiti, 1.600 alla fine, nessun flusso nel mezzo: +6,67%.
        # Non e' la media dei due TWR (10% e 0%): i portafogli pesano per
        # quanto valgono, come se fossero uno solo.
        self.assertAlmostEqual(wealth.twr_pct, 6.67, places=2)

    def test_a_buy_in_a_member_portfolio_is_a_flow_not_a_gain(self) -> None:
        first = self._card("IE00B4L5Y983", "MSCI World")
        second = self._card("IE00B3RBWM25", "All-World")
        self._prices(
            "IE00B4L5Y983",
            {"2026-01-10": 100.0, "2026-01-15": 100.0, "2026-01-20": 100.0},
        )
        self._prices(
            "IE00B3RBWM25",
            {"2026-01-10": 50.0, "2026-01-15": 50.0, "2026-01-20": 50.0},
        )
        self._buy(first, day=10, quantity=10, price=100.0)
        # A meta' mese l'investito raddoppia, ma solo perche' un altro
        # portafoglio ha comprato: prezzi fermi, rendimento zero.
        self.transactions.create_transaction(
            self.user_id,
            self._second_portfolio(),
            TransactionCreateRequest(
                card_id=second,
                type="buy",
                trade_date=dt.date(2026, 1, 15),
                quantity=20,
                price=50.0,
            ),
        )

        wealth = self.service.build_wealth(self.user_id, None, HISTORY_END)

        self.assertAlmostEqual(wealth.twr_pct, 0.0, places=2)

    def test_wealth_twr_is_withheld_when_the_curve_is_partial(self) -> None:
        priced = self._card("IE00B4L5Y983", "MSCI World")
        unpriced = self._card("IE00B3RBWM25", "All-World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 110.0})
        self._buy(priced, day=10, quantity=10, price=100.0)
        self.transactions.create_transaction(
            self.user_id,
            self._second_portfolio(),
            TransactionCreateRequest(
                card_id=unpriced,
                type="buy",
                trade_date=dt.date(2026, 1, 10),
                quantity=10,
                price=50.0,
            ),
        )

        wealth = self.service.build_wealth(self.user_id, None, HISTORY_END)

        # L'acquisto del portafoglio non prezzato e' un flusso senza valore a
        # fronte: l'indice lo misurerebbe come una perdita che non c'e'.
        self.assertFalse(wealth.value_complete)
        self.assertIsNone(wealth.twr_pct)
        self.assertTrue(all(p.twr_index is None for p in wealth.points))
        self.assertTrue(
            any("TWR non calcolato" in warning for warning in wealth.warnings)
        )

    def test_a_deposit_is_not_an_outperformance_on_wealth_either(self) -> None:
        """Il benchmark sul patrimonio confronta la componente investita."""
        held = self._card("IE00B4L5Y983", "MSCI World")
        prices = self._daily(100.0, 1.002)
        self._prices("IE00B4L5Y983", prices)
        self._buy(held, day=1, quantity=10, price=prices["2026-01-01"])
        # Il bonifico di meta' mese triplica la liquidita': sul valore il
        # patrimonio "stacca" il mercato, sull'indice non conta nulla.
        self._account_with_deposit(day=15, amount=5000.0)

        wealth = self.service.build_wealth(
            self.user_id, None, HISTORY_END, benchmark_card_id=held
        )

        assert wealth.benchmark is not None
        self.assertEqual(wealth.benchmark.kind, "card")
        self.assertAlmostEqual(wealth.benchmark.excess_return_pct, 0.0, places=1)
        self.assertAlmostEqual(wealth.benchmark.beta, 1.0, places=2)
        self.assertEqual(wealth.points[0].twr_index, wealth.points[0].benchmark_index)


class FlowTimingTests(PortfolioHistoryTestCase):
    """Quando un'operazione entra nell'indice, e su quale capitale pesa.

    Due difetti gonfiavano il TWR senza toccare il guadagno in euro: un
    acquisto in un giorno assente dalla curva si perdeva e diventava
    rendimento; e lo scarto di un acquisto grande si divideva per il poco
    capitale che c'era prima.
    """

    def _flat_pair(self) -> tuple[str, str]:
        first = self._card("IE00B4L5Y983", "MSCI World")
        second = self._card("IE00B3RBWM25", "All-World")
        self._prices(
            "IE00B4L5Y983",
            {f"2026-01-{day:02d}": 100.0 for day in range(10, 26)},
        )
        # Il secondo quota solo dal 20: comprato il 15, per cinque giorni la
        # curva non ha un valore completo.
        self._prices(
            "IE00B3RBWM25",
            {f"2026-01-{day:02d}": 50.0 for day in range(20, 26)},
        )
        return first, second

    def test_a_purchase_before_the_first_price_is_not_a_gain(self) -> None:
        first, second = self._flat_pair()
        self._buy(first, day=10, quantity=10, price=100.0)
        self._buy(second, day=15, quantity=100, price=50.0)

        history = self._history()

        # Prezzi fermi: rendimento zero. Prima l'acquisto del 15 si perdeva, e
        # il 20 il valore passava da 1.000 a 6.000 come se fosse guadagno.
        self.assertAlmostEqual(history.twr_pct, 0.0, places=2)
        self.assertEqual(history.points[-1].value_eur, 6000.0)

    def test_the_same_purchase_in_another_portfolio_of_the_wealth(self) -> None:
        first, second = self._flat_pair()
        self._buy(first, day=10, quantity=10, price=100.0)
        other = (
            PortfolioService()
            .create(self.user_id, PortfolioCreateRequest(name="Secondo", kind="real"))
            .id
        )
        self.transactions.create_transaction(
            self.user_id,
            other,
            TransactionCreateRequest(
                card_id=first,
                type="buy",
                trade_date=dt.date(2026, 1, 10),
                quantity=1,
                price=100.0,
            ),
        )
        self.transactions.create_transaction(
            self.user_id,
            other,
            TransactionCreateRequest(
                card_id=second,
                type="buy",
                trade_date=dt.date(2026, 1, 15),
                quantity=100,
                price=50.0,
            ),
        )

        wealth = self.service.build_wealth(
            self.user_id, None, HISTORY_END, include_accounts=False
        )

        # Il patrimonio riporta avanti il secondo portafoglio finche' non ha
        # un valore: il suo acquisto va contato il 20, quando lo contiene.
        self.assertAlmostEqual(wealth.twr_pct, 0.0, places=2)
        self.assertTrue(
            all(abs(p.twr_index - 100.0) < 0.01 for p in wealth.points if p.twr_index)
        )

    def test_a_large_purchase_on_a_small_base_weighs_on_the_new_capital(
        self,
    ) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices(
            "IE00B4L5Y983",
            {"2026-01-10": 100.0, "2026-01-15": 100.0, "2026-01-20": 110.0},
        )
        self._buy(card, day=10, quantity=10, price=100.0)
        # 100.000 euro con 100 di commissioni su una base di 1.000.
        self._buy(card, day=15, quantity=1000, price=100.0, fees=100.0)

        history = self._history()
        points = {p.date: p for p in history.points}

        # Le commissioni pesano lo 0,1% del capitale che le paga, non il 10%
        # dei 1.000 che c'erano prima.
        self.assertAlmostEqual(points["2026-01-15"].twr_index, 99.9, places=1)
        self.assertAlmostEqual(history.twr_pct, 9.89, places=1)

    def test_selling_everything_above_the_close_is_a_gain_of_the_day(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0, "2026-01-20": 110.0})
        self._buy(card, day=10, quantity=10, price=100.0)
        self._sell(card, day=20, quantity=10, price=112.0)

        history = self._history()

        self.assertAlmostEqual(history.twr_pct, 12.0, places=2)

    def test_the_annualized_twr_is_given_only_from_a_year_up(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2025-01-10": 100.0, "2026-01-20": 121.0})
        self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card,
                type="buy",
                trade_date=dt.date(2025, 1, 10),
                quantity=10,
                price=100.0,
            ),
        )

        history = self._history()
        short = self._history(start=dt.date(2025, 10, 1))

        # +21% fra il 10/01/2025 e la fine della curva: cumulato 21%, annuo meno.
        self.assertAlmostEqual(history.twr_pct, 21.0, places=2)
        days = (HISTORY_END - dt.date(2025, 1, 10)).days
        expected = (1.21 ** (365.25 / days) - 1) * 100
        self.assertAlmostEqual(history.twr_annualized_pct, expected, places=2)
        # Sotto l'anno non si annualizza.
        self.assertIsNone(short.twr_annualized_pct)

    def test_an_implausible_day_is_reported(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        # Un prezzo raddoppiato per un giorno: un errore di fonte, non il mercato.
        self._prices(
            "IE00B4L5Y983",
            {"2026-01-10": 100.0, "2026-01-15": 200.0, "2026-01-20": 101.0},
        )
        self._buy(card, day=10, quantity=10, price=100.0)

        history = self._history()

        anomalies = [w for w in history.warnings if "anomalo" in w]
        self.assertEqual(len(anomalies), 2)
        self.assertIn("2026-01-15", anomalies[0])
        self.assertIn("+100.0%", anomalies[0])


class ReplayCompatibilityTests(PortfolioHistoryTestCase):
    def test_steps_do_not_change_the_final_state(self) -> None:
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", {"2026-01-10": 100.0})
        self._buy(card, day=10, quantity=10, price=100.0, fees=5.0)
        self._sell(card, day=20, quantity=4, price=120.0)

        from app.db.transactions import list_transactions

        rows = list_transactions(self.portfolio_id)
        result = replay(rows)

        state = result.states[card]
        self.assertAlmostEqual(state["quantity"], 6.0)
        # Uno step per operazione, in ordine cronologico.
        self.assertEqual([step.quantity for step in result.steps], [10.0, 6.0])
        self.assertEqual(
            [step.trade_date for step in result.steps],
            [dt.date(2026, 1, 10), dt.date(2026, 1, 20)],
        )


class SplitInTheHistoryTests(PortfolioHistoryTestCase):
    """Il giorno dello split la curva non deve avere uno scalino.

    E' il motivo per cui lo split si applica all'indietro. I prezzi che l'app usa per
    valorizzare arrivano gia' rettificati su TUTTA la serie: il 10 gennaio, il giorno
    prima del frazionamento 4:1, il fornitore non dice piu' 100 ma 25. Se le quantita'
    restassero le 10 quote davvero possedute quel giorno, il portafoglio varrebbe 250
    euro invece di 1000, e apparirebbe una perdita del 75% che non e' mai avvenuta --
    seguita il giorno dopo da un guadagno del 300% altrettanto immaginario.
    """

    def test_the_value_before_a_split_is_not_divided_by_the_ratio(self) -> None:
        card_id = self._card("IE00B4L5Y983", "Titolo che si frazione")
        # Prezzi come li serve il fornitore: gia' rettificati per il 4:1 dell'11.
        self._prices(
            "IE00B4L5Y983",
            {
                "2026-01-05": 25.0,
                "2026-01-10": 25.0,
                "2026-01-11": 25.0,
                "2026-01-31": 25.0,
            },
        )
        # Comprate 10 quote a 100 (prezzo vero del giorno): 1000 euro.
        self._buy(card_id, 5, 10, 100)
        self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="split",
                trade_date=dt.date(2026, 1, 11),
                split_ratio=4,
            ),
        )

        history = self.service.build(
            self.user_id, self.portfolio_id, end_date=HISTORY_END
        )
        by_day = {point.date: point.value_eur for point in history.points}

        # Prima dello split, dopo lo split, e alla fine: sempre 1000 euro. Uno split
        # non toglie e non aggiunge valore, e la curva non se ne deve accorgere.
        self.assertAlmostEqual(by_day["2026-01-10"], 1000.0, places=2)
        self.assertAlmostEqual(by_day["2026-01-11"], 1000.0, places=2)
        self.assertAlmostEqual(by_day["2026-01-31"], 1000.0, places=2)

    def test_a_split_is_not_a_gain(self) -> None:
        card_id = self._card("IE00B4L5Y983", "Titolo che si frazione")
        self._prices(
            "IE00B4L5Y983",
            {"2026-01-05": 25.0, "2026-01-11": 25.0, "2026-01-31": 25.0},
        )
        self._buy(card_id, 5, 10, 100)
        self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="split",
                trade_date=dt.date(2026, 1, 11),
                split_ratio=4,
            ),
        )

        history = self.service.build(
            self.user_id, self.portfolio_id, end_date=HISTORY_END
        )

        # Il rendimento time-weighted resta zero: il prezzo non si e' mosso, e le quote
        # in piu' non sono un guadagno.
        self.assertAlmostEqual(history.twr_pct or 0.0, 0.0, places=2)


if __name__ == "__main__":
    unittest.main()
