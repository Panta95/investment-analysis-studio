"""Il contributo di ogni posizione nel tempo (services/portfolio_contribution.py)."""

from __future__ import annotations

import datetime as dt
import unittest

from _portfolio_support import HISTORY_END, PortfolioHistoryTestCase
from app.schemas.portfolio import PortfolioCreateRequest
from app.schemas.transactions import TransactionCreateRequest
from app.services.portfolio_series import PortfolioHistoryError
from app.services.portfolios import PortfolioService


class ContributionOverTimeTests(PortfolioHistoryTestCase):
    """Come si e' formato il risultato, mese per mese."""

    def _months(self, first: float, growth: float) -> dict[str, float]:
        """Un prezzo al mese, da ottobre 2025 a gennaio 2026."""
        prices: dict[str, float] = {}
        value = first
        for year, month in [(2025, 10), (2025, 11), (2025, 12), (2026, 1)]:
            for day in (1, 28):
                prices[dt.date(year, month, day).isoformat()] = round(value, 4)
                value *= growth
        return prices

    def _contribution(self):
        return self.service.contribution(
            self.user_id, self.portfolio_id, None, HISTORY_END
        )

    def _buy_on(self, card_id: str, day: dt.date, quantity: float, price: float):
        return self.transactions.create_transaction(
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

    def test_the_months_add_up_to_the_result(self) -> None:
        """La proprieta' che rende questi numeri una misura e non una stima."""
        prices = self._months(100.0, 1.10)
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", prices)
        self._buy_on(card, dt.date(2025, 10, 1), 10, prices["2025-10-01"])
        # Un secondo acquisto in corsa: il denaro versato non deve contare come
        # guadagno, ne' nel mese in cui entra ne' nel totale.
        self._buy_on(card, dt.date(2025, 12, 1), 5, prices["2025-12-01"])

        contribution = self._contribution()

        # Additivita' *esatta*, non "quasi": i mesi a schermo sommano al totale a
        # schermo, centesimo compreso. E' la promessa che il pannello fa.
        months = round(sum(period.total_pnl for period in contribution.periods), 2)
        self.assertEqual(months, contribution.total_pnl)

        # E il totale coincide col risultato vero del portafoglio: valore finale
        # meno quanto ci si e' messo dentro. Qui la tolleranza c'e', ed e' di un
        # centesimo: la curva arrotonda il valore giorno per giorno, il contributo
        # arrotonda mese per mese, e due arrotondamenti diversi non cadono sempre
        # dalla stessa parte. Non e' un errore di calcolo, e' l'ultima cifra.
        history = self._history()
        last = history.points[-1]
        real = last.value_eur - last.net_invested_eur + last.dividends_eur
        self.assertAlmostEqual(contribution.total_pnl, real, delta=0.01)

    def test_the_first_purchase_is_a_cost_not_a_starting_line(self) -> None:
        """Il conto parte da un portafoglio vuoto, non da uno gia' comprato.

        Ancorando il primo periodo al giorno *del* primo acquisto, il valore
        iniziale conteneva gia' le quote appena comprate mentre il denaro speso
        per averle finiva fuori dal periodo: sparivano le commissioni e lo scarto
        fra il prezzo pagato e la chiusura di quel giorno. Sui dati veri erano
        8,50 euro comparsi dal nulla; con acquisti a prezzo di chiusura e senza
        commissioni non si vedeva niente, ed e' per questo che serve questo test.
        """
        prices = self._months(100.0, 1.0)  # chiusura ferma a 100
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", prices)
        # Comprate a 98 (sotto la chiusura di 100) con 5 euro di commissioni:
        # il guadagno vero e' 10 x (100 - 98) - 5 = 15 euro, non 20 e non 0.
        self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card,
                type="buy",
                trade_date=dt.date(2025, 10, 1),
                quantity=10,
                price=98.0,
                fees=5.0,
            ),
        )

        contribution = self._contribution()

        self.assertAlmostEqual(contribution.total_pnl, 15.0, places=2)
        # E il guadagno cade nel mese in cui e' avvenuto l'acquisto.
        first = contribution.periods[0]
        self.assertEqual(first.label, "2025-10")
        self.assertAlmostEqual(first.total_pnl, 15.0, places=2)

    def test_buying_is_not_earning(self) -> None:
        prices = self._months(100.0, 1.0)  # prezzo fermo: nessuno guadagna nulla
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", prices)
        self._buy_on(card, dt.date(2025, 10, 1), 10, 100.0)
        # Il portafoglio raddoppia di valore, ma solo perche' ci si versa dentro.
        self._buy_on(card, dt.date(2025, 12, 1), 10, 100.0)

        contribution = self._contribution()

        self.assertAlmostEqual(contribution.total_pnl, 0.0, places=2)
        for period in contribution.periods:
            self.assertAlmostEqual(period.total_pnl, 0.0, places=2)

    def test_a_dividend_is_a_result_even_if_the_price_does_not_move(self) -> None:
        prices = self._months(100.0, 1.0)
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", prices)
        self._buy_on(card, dt.date(2025, 10, 1), 10, 100.0)
        self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card,
                type="dividend",
                trade_date=dt.date(2025, 12, 10),
                amount=50.0,
            ),
        )

        contribution = self._contribution()

        self.assertAlmostEqual(contribution.total_pnl, 50.0, places=2)
        december = next(p for p in contribution.periods if p.label == "2025-12")
        self.assertAlmostEqual(december.total_pnl, 50.0, places=2)

    def test_each_position_carries_its_own_share(self) -> None:
        rising = self._months(100.0, 1.10)
        falling = self._months(100.0, 0.90)
        winner = self._card("IE00B4L5Y983", "Chi sale")
        loser = self._card("IE00BK5BQT80", "Chi scende")
        self._prices("IE00B4L5Y983", rising)
        self._prices("IE00BK5BQT80", falling)
        self._buy_on(winner, dt.date(2025, 10, 1), 10, rising["2025-10-01"])
        self._buy_on(loser, dt.date(2025, 10, 1), 10, falling["2025-10-01"])

        contribution = self._contribution()

        last = contribution.periods[-1]
        # Le posizioni di ogni mese sommano al totale di quel mese.
        self.assertAlmostEqual(
            sum(row.pnl for row in last.positions), last.total_pnl, places=2
        )
        # E il cumulato dell'ultimo mese e' il risultato di ciascuno dall'inizio.
        by_name = {row.card_name: row.cumulative_pnl for row in last.positions}
        self.assertGreater(by_name["Chi sale"], 0.0)
        self.assertLess(by_name["Chi scende"], 0.0)
        self.assertAlmostEqual(sum(by_name.values()), contribution.total_pnl, places=2)

    def test_the_cumulative_curve_agrees_with_the_attribution_panel(self) -> None:
        """Due strade diverse allo stesso numero: se divergono, una mente."""
        prices = self._months(100.0, 1.10)
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", prices)
        self._buy_on(card, dt.date(2025, 10, 1), 10, prices["2025-10-01"])

        contribution = self._contribution()
        attribution = self.transactions.attribution(self.user_id, self.portfolio_id)

        self.assertAlmostEqual(contribution.total_pnl, attribution.total_pnl, places=2)

    def test_a_closed_position_stops_contributing(self) -> None:
        prices = self._months(100.0, 1.10)
        card = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", prices)
        self._buy_on(card, dt.date(2025, 10, 1), 10, prices["2025-10-01"])
        self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card,
                type="sell",
                trade_date=dt.date(2025, 11, 28),
                quantity=10,
                price=prices["2025-11-28"],
            ),
        )

        contribution = self._contribution()

        # Venduta a novembre: da dicembre non compare piu', e il suo cumulato
        # resta quello che aveva realizzato.
        december = next(p for p in contribution.periods if p.label == "2025-12")
        self.assertEqual(december.positions, [])
        self.assertAlmostEqual(december.total_pnl, 0.0, places=2)
        self.assertGreater(contribution.total_pnl, 0.0)

    def test_a_model_portfolio_has_no_contribution(self) -> None:
        model = (
            PortfolioService()
            .create(
                self.user_id, PortfolioCreateRequest(name="Modello", kind="portfolio")
            )
            .id
        )

        with self.assertRaises(PortfolioHistoryError):
            self.service.contribution(self.user_id, model, None, HISTORY_END)


if __name__ == "__main__":
    unittest.main()
