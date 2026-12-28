"""La leva sugli strumenti dell'analisi: rendimento giornaliero x L.

E' la leva di un ETF a leva, ribilanciata ogni giorno e senza costo del
finanziamento. Non e' "rendimento del periodo x L": su piu' giorni le due cose
divergono, ed e' proprio la differenza che chi la usa vuole vedere.
"""

from __future__ import annotations

import itertools
import unittest
from datetime import date

from pydantic import ValidationError

import _temp
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.schemas.market import AnalysisInstrumentInput, AnalysisRequest
from app.services.errors import MarketDataError
from app.services.market_data import AnalysisService

WORLD = "IE00B4L5Y983"
CRASH = "IE00B3RBWM25"

# Su e giu', cosi' il rendimento composto con leva non coincide con quello
# semplice moltiplicato: un prezzo che sale e basta non distinguerebbe le due.
WORLD_PRICES = [100.0, 104.0, 99.0, 103.0, 101.0, 108.0, 105.0, 110.0]
# Il quarto giorno perde il 60%: a 2x la serie si azzera.
CRASH_PRICES = [100.0, 102.0, 101.0, 40.4, 41.0, 42.0, 43.0, 44.0]


class AnalysisLeverageTests(_temp.IsolatedDataTestCase):
    temp_name = "leverage"

    def setUp(self) -> None:
        super().setUp()
        self._card_with_prices(WORLD, "World", WORLD_PRICES)
        self._card_with_prices(CRASH, "Crash", CRASH_PRICES)

    def _card_with_prices(self, isin: str, name: str, prices: list[float]) -> None:
        insert_instrument_card(
            {
                "primary_identifier": isin,
                "primary_identifier_type": "isin",
                "isin": isin,
                "name": name,
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        upsert_prices(
            "morningstar",
            isin,
            [
                {
                    "trade_date": f"2024-01-{day:02d}",
                    "open": None,
                    "high": None,
                    "low": None,
                    "close": price,
                    "adj_close": price,
                    "volume": None,
                    "fetched_at": "2024-02-01T00:00:00+00:00",
                }
                for day, price in enumerate(prices, start=1)
            ],
        )

    def _analyse(self, *instruments: AnalysisInstrumentInput):
        return AnalysisService().build_analysis(
            AnalysisRequest(
                instruments=list(instruments),
                start_date=date(2024, 1, 1),
                end_date=date(2024, 1, 31),
                rolling_window_value=2,
                rolling_window_unit="day",
            )
        )

    @staticmethod
    def _levels(analysis, key: str) -> list[float]:
        return [row[key] for row in analysis.normalized_series]

    def test_each_day_returns_the_leverage_times_the_instrument(self) -> None:
        analysis = self._analyse(
            AnalysisInstrumentInput(provider="morningstar", symbol=WORLD),
            AnalysisInstrumentInput(provider="morningstar", symbol=WORLD, leverage=2),
        )

        self.assertEqual(analysis.requested_symbols, [WORLD, f"{WORLD} 2×"])
        plain = self._levels(analysis, WORLD)
        levered = self._levels(analysis, f"{WORLD} 2×")
        for day in range(1, len(plain)):
            self.assertAlmostEqual(
                levered[day] / levered[day - 1] - 1,
                2 * (plain[day] / plain[day - 1] - 1),
                places=5,  # la serie normalizzata e' arrotondata
            )

        expected = 100.0
        for previous, current in itertools.pairwise(WORLD_PRICES):
            expected *= 1 + 2 * (current / previous - 1)
        self.assertAlmostEqual(levered[-1], expected, places=3)
        # Non e' il rendimento del periodo raddoppiato: il ribilanciamento
        # giornaliero lo fa divergere quando il prezzo va su e giu'.
        self.assertNotAlmostEqual(levered[-1], 100 + 2 * (plain[-1] - 100))

        summaries = {item.analysis_key: item for item in analysis.instruments}
        self.assertEqual(summaries[WORLD].leverage, 1)
        self.assertEqual(summaries[f"{WORLD} 2×"].leverage, 2)
        self.assertTrue(summaries[f"{WORLD} 2×"].label.endswith(" 2×"))
        self.assertTrue(any("leva" in note for note in analysis.notes))

    def test_without_leverage_nothing_changes(self) -> None:
        analysis = self._analyse(
            AnalysisInstrumentInput(provider="morningstar", symbol=WORLD)
        )

        self.assertEqual(analysis.requested_symbols, [WORLD])
        self.assertAlmostEqual(self._levels(analysis, WORLD)[-1], 110.0, places=3)
        self.assertFalse(any("leva" in note for note in analysis.notes))

    def test_the_same_leverage_twice_is_one_series(self) -> None:
        request = AnalysisRequest(
            instruments=[
                AnalysisInstrumentInput(
                    provider="morningstar", symbol=WORLD, leverage=2
                ),
                AnalysisInstrumentInput(
                    provider="morningstar", symbol=WORLD, leverage=2
                ),
                AnalysisInstrumentInput(
                    provider="morningstar", symbol=WORLD, leverage=3
                ),
            ],
            start_date=date(2024, 1, 1),
            end_date=date(2024, 1, 31),
        )

        self.assertEqual([item.leverage for item in request.instruments or []], [2, 3])

    def test_a_wiped_out_series_stops_with_the_day(self) -> None:
        with self.assertRaisesRegex(MarketDataError, "si azzera il 04/01/2024"):
            self._analyse(
                AnalysisInstrumentInput(
                    provider="morningstar", symbol=CRASH, leverage=2
                )
            )
        # A 1.5x la stessa caduta fa -90% ma la serie sopravvive.
        analysis = self._analyse(
            AnalysisInstrumentInput(provider="morningstar", symbol=CRASH, leverage=1.5)
        )
        self.assertEqual(analysis.requested_symbols, [f"{CRASH} 1,5×"])

    def test_leverage_must_be_positive_and_at_most_ten(self) -> None:
        for leverage in (0, -1, 10.5):
            with self.subTest(leverage=leverage), self.assertRaises(ValidationError):
                AnalysisInstrumentInput(
                    provider="morningstar", symbol=WORLD, leverage=leverage
                )


if __name__ == "__main__":
    unittest.main()
