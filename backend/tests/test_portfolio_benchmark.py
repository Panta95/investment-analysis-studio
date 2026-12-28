"""Il benchmark della cronologia di un portafoglio (services/portfolio_benchmark.py)."""

from __future__ import annotations

import datetime as dt
import unittest

from _portfolio_support import HISTORY_END, PortfolioHistoryTestCase
from app.db.cache import upsert_prices
from app.schemas.portfolio import PortfolioCreateRequest, PortfolioPositionInput
from app.services.portfolio_series import PortfolioHistoryError
from app.services.portfolios import PortfolioService


class BenchmarkTests(PortfolioHistoryTestCase):
    """Il confronto con un termine di paragone: 'sto battendo il mercato?'."""

    def _benchmark(self, card_id: str | None = None, portfolio_id: str | None = None):
        return self.service.build(
            self.user_id,
            self.portfolio_id,
            None,
            HISTORY_END,
            benchmark_card_id=card_id,
            benchmark_portfolio_id=portfolio_id,
        )

    def test_the_two_curves_start_from_the_same_point(self) -> None:
        held = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.002))
        index = self._card("IE00BK5BQT80", "Indice", currency="EUR")
        self._prices("IE00BK5BQT80", self._daily(50.0, 1.001))
        self._buy(held, day=1, quantity=10, price=100.0)

        history = self._benchmark(card_id=index)

        # Il benchmark quota 50 e il portafoglio parte da 100 di indice: senza
        # riscalarlo, il grafico mostrerebbe due curve a due altezze diverse e la
        # distanza fra loro non vorrebbe dire niente.
        self.assertEqual(history.points[0].twr_index, history.points[0].benchmark_index)
        self.assertEqual(history.points[0].benchmark_index, 100.0)
        self.assertEqual(history.benchmark.kind, "card")
        self.assertEqual(history.benchmark.name, "Indice")

    def test_the_benchmark_is_measured_on_the_total_return_series(self) -> None:
        held = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.0, wiggle=0.0))
        index = self._card("IE00BK5BQT80", "Indice a distribuzione")
        # Prezzo di mercato fermo, ma la serie total return sale: e' un ETF che
        # non cresce di valore perche' distribuisce tutto in cedole. Chi lo
        # detiene guadagna, e il benchmark deve dirlo.
        upsert_prices(
            "morningstar",
            "IE00BK5BQT80",
            [
                {
                    "trade_date": dt.date(2026, 1, day).isoformat(),
                    "close": 100.0,
                    "adj_close": 100.0 + (day - 1),
                    "fetched_at": "2026-01-31T00:00:00Z",
                }
                for day in range(1, 32)
            ],
        )
        self._buy(held, day=1, quantity=10, price=100.0)

        history = self._benchmark(card_id=index)

        # Con i prezzi di chiusura il benchmark sarebbe piatto (0%) e il
        # portafoglio sembrerebbe pareggiare col mercato. Col total return il
        # mercato ha fatto +30%, e il portafoglio lo ha mancato di 30 punti.
        self.assertEqual(history.benchmark.return_pct, 30.0)
        self.assertEqual(history.benchmark.portfolio_return_pct, 0.0)
        self.assertEqual(history.benchmark.excess_return_pct, -30.0)

    def test_a_deposit_is_not_an_outperformance(self) -> None:
        """Il motivo per cui si confronta il TWR e non il valore."""
        held = self._card("IE00B4L5Y983", "MSCI World")
        prices = self._daily(100.0, 1.002)
        self._prices("IE00B4L5Y983", prices)
        # Si compra al prezzo di mercato del giorno: comprare a un prezzo diverso
        # sarebbe di per se' un guadagno (o una perdita), e il TWR lo misurerebbe.
        self._buy(held, day=1, quantity=10, price=prices["2026-01-01"])
        # A meta' mese il portafoglio triplica di valore, ma solo perche' ci si
        # e' versato dentro. Sul valore sembrerebbe stracciare il mercato.
        self._buy(held, day=15, quantity=20, price=prices["2026-01-15"])

        history = self._benchmark(card_id=held)

        # Portafoglio e benchmark sono lo stesso strumento: il rendimento e' lo
        # stesso, e il versamento non conta come bravura.
        self.assertAlmostEqual(history.benchmark.excess_return_pct, 0.0, places=1)
        self.assertAlmostEqual(history.benchmark.beta, 1.0, places=2)
        self.assertAlmostEqual(history.benchmark.correlation, 1.0, places=2)
        self.assertAlmostEqual(history.benchmark.tracking_error_pct, 0.0, places=2)
        # Curve coincidenti: alfa nullo, e l'information ratio non esiste
        # (lo scostamento residuo e' arrotondamento, non gestione).
        self.assertAlmostEqual(history.benchmark.alpha_pct, 0.0, places=1)
        self.assertIsNone(history.benchmark.information_ratio)

    def test_beating_the_market_shows_up_as_a_positive_excess(self) -> None:
        held = self._card("IE00B4L5Y983", "Fondo brillante")
        # Stesso ritmo dell'indice, ma amplificato: e' cosi' che si ottiene un
        # beta sopra 1, e non semplicemente crescendo di piu'.
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.01, wiggle=0.02))
        index = self._card("IE00BK5BQT80", "Indice")
        self._prices("IE00BK5BQT80", self._daily(100.0, 1.001, wiggle=0.01))
        self._buy(held, day=1, quantity=10, price=100.0)

        history = self._benchmark(card_id=index)

        self.assertGreater(history.benchmark.excess_return_pct, 0.0)
        self.assertAlmostEqual(
            history.benchmark.excess_return_pct,
            history.benchmark.portfolio_return_pct - history.benchmark.return_pct,
            places=2,
        )
        # Il portafoglio corre di piu' del suo indice: beta sopra 1.
        self.assertGreater(history.benchmark.beta, 1.0)
        # E rende piu' di quanto quel beta spieghi, con costanza: alfa e
        # information ratio positivi.
        self.assertGreater(history.benchmark.alpha_pct, 0.0)
        self.assertGreater(history.benchmark.information_ratio, 0.0)

    def test_leverage_has_an_excess_return_but_no_alpha(self) -> None:
        """La differenza fra extra-rendimento e alfa, che e' il motivo per cui
        l'alfa esiste: il benchmark comprato a leva due lo batte, ma non c'e'
        nessuna bravura -- solo rischio di mercato preso in dose doppia."""
        index_prices = self._daily(100.0, 1.002)
        days = sorted(index_prices)
        leveraged: dict[str, float] = {}
        value = 100.0
        previous: str | None = None
        for day in days:
            if previous is not None:
                daily = index_prices[day] / index_prices[previous] - 1.0
                value *= 1.0 + 2.0 * daily
            leveraged[day] = round(value, 6)
            previous = day

        held = self._card("IE00B4L5Y983", "Benchmark a leva due")
        self._prices("IE00B4L5Y983", leveraged)
        index = self._card("IE00BK5BQT80", "Indice")
        self._prices("IE00BK5BQT80", index_prices)
        self._buy(held, day=1, quantity=10, price=leveraged["2026-01-01"])

        history = self._benchmark(card_id=index)
        bench = history.benchmark

        self.assertGreater(bench.excess_return_pct, 0.0)
        self.assertAlmostEqual(bench.beta, 2.0, places=2)
        self.assertAlmostEqual(bench.alpha_pct, 0.0, places=1)

    def test_a_benchmark_that_starts_later_narrows_the_window(self) -> None:
        held = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.002))
        index = self._card("IE00BK5BQT80", "Indice recente")
        self._prices(
            "IE00BK5BQT80",
            {
                day: value
                for day, value in self._daily(100.0, 1.001).items()
                if day >= "2026-01-10"
            },
        )
        self._buy(held, day=1, quantity=10, price=100.0)

        history = self._benchmark(card_id=index)

        # Il confronto parte da quando esistono entrambi. Il rendimento del
        # portafoglio riportato accanto al benchmark e' quello della finestra
        # comune, non quello dell'intero periodo: sottrarre rendimenti misurati
        # su periodi diversi darebbe un extra-rendimento senza significato.
        self.assertEqual(history.benchmark.start_date, "2026-01-10")
        self.assertNotEqual(history.benchmark.portfolio_return_pct, history.twr_pct)
        self.assertTrue(
            any("2026-01-10" in warning for warning in history.benchmark.warnings)
        )
        self.assertIsNone(history.points[0].benchmark_index)

    def test_a_benchmark_without_prices_costs_the_comparison_not_the_history(
        self,
    ) -> None:
        held = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.002))
        index = self._card("IE00BK5BQT80", "Indice mai aggiornato")
        self._buy(held, day=1, quantity=10, price=100.0)

        history = self._benchmark(card_id=index)

        self.assertTrue(history.points)
        self.assertIsNotNone(history.twr_pct)
        self.assertIsNone(history.benchmark)
        self.assertTrue(any("Benchmark non disponibile" in w for w in history.warnings))

    def test_a_benchmark_without_exchange_rates_says_so(self) -> None:
        held = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.002))
        index = self._card("US0000000001", "Indice in dollari", currency="USD")
        self._prices("US0000000001", self._daily(100.0, 1.001))
        self._buy(held, day=1, quantity=10, price=100.0)

        history = self._benchmark(card_id=index)

        self.assertIsNone(history.benchmark)
        self.assertTrue(any("USD/EUR" in warning for warning in history.warnings))

    def test_a_model_portfolio_can_be_the_benchmark(self) -> None:
        held = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.002))
        first = self._card("IE00BK5BQT80", "Azionario")
        self._prices("IE00BK5BQT80", self._daily(100.0, 1.004))
        second = self._card("IE00BDBRDM35", "Obbligazionario")
        self._prices("IE00BDBRDM35", self._daily(100.0, 1.0))
        self._buy(held, day=1, quantity=10, price=100.0)

        model = (
            PortfolioService()
            .create(
                self.user_id,
                PortfolioCreateRequest(
                    name="60/40",
                    kind="benchmark",
                    allocation_mode="weight",
                    rebalancing="daily",
                    positions=[
                        PortfolioPositionInput(card_id=first, weight_pct=60),
                        PortfolioPositionInput(card_id=second, weight_pct=40),
                    ],
                ),
            )
            .id
        )

        history = self._benchmark(portfolio_id=model)

        self.assertEqual(history.benchmark.kind, "portfolio")
        self.assertEqual(history.benchmark.name, "60/40")
        # Il 60/40 cresce meno del solo azionario e piu' del solo obbligazionario.
        self.assertGreater(history.benchmark.return_pct, 0.0)
        self.assertIsNotNone(history.points[-1].benchmark_index)

    def test_a_real_portfolio_cannot_be_a_benchmark(self) -> None:
        held = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.002))
        self._buy(held, day=1, quantity=10, price=100.0)
        other = (
            PortfolioService()
            .create(
                self.user_id, PortfolioCreateRequest(name="Altro reale", kind="real")
            )
            .id
        )

        with self.assertRaises(PortfolioHistoryError):
            self._benchmark(portfolio_id=other)

    def test_only_one_benchmark_at_a_time(self) -> None:
        held = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.002))
        self._buy(held, day=1, quantity=10, price=100.0)

        with self.assertRaises(PortfolioHistoryError):
            self._benchmark(card_id=held, portfolio_id="qualsiasi")

    def test_without_a_benchmark_nothing_changes(self) -> None:
        held = self._card("IE00B4L5Y983", "MSCI World")
        self._prices("IE00B4L5Y983", self._daily(100.0, 1.002))
        self._buy(held, day=1, quantity=10, price=100.0)

        history = self._history()

        self.assertIsNone(history.benchmark)
        self.assertTrue(all(point.benchmark_index is None for point in history.points))


if __name__ == "__main__":
    unittest.main()
