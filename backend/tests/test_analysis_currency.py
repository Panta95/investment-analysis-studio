"""L'analisi si misura in euro, salvo che l'utente chieda il contrario.

Le serie composite dei portafogli sono sempre in euro. Lasciare uno strumento in
dollari accanto a loro sullo stesso grafico metteva a confronto due misure
diverse: una col rendimento di cambio dentro e una senza.
"""

from __future__ import annotations

import unittest
from datetime import date

import _temp
from _data_support import dated_prices
from app.db.cache import upsert_instrument
from app.schemas.market import AnalysisInstrumentInput, AnalysisRequest
from app.services.errors import MarketDataError
from app.services.fx import fx_symbol
from app.services.market_data import AnalysisService


class AnalysisCurrencyTests(_temp.IsolatedDataTestCase):
    temp_name = "currency"

    def _seed_usd_instrument(self) -> None:
        upsert_instrument(
            {
                "provider": "yahoo",
                "symbol": "MSFT",
                "display_name": "Microsoft",
                "currency": "USD",
                "quote_type": "EQUITY",
                "exchange_name": "NMS",
                "last_synced_at": "2026-01-05T00:00:00+00:00",
            }
        )
        dated_prices("yahoo", "MSFT", {"2026-01-02": 100.0, "2026-01-05": 110.0})

    def _seed_rates(self, rates: dict[str, float]) -> None:
        dated_prices("yahoo", fx_symbol("USD"), rates)

    def _request(self, currency_mode: str) -> AnalysisRequest:
        return AnalysisRequest(
            instruments=[AnalysisInstrumentInput(provider="yahoo", symbol="MSFT")],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 5),
            rolling_window_value=1,
            rolling_window_unit="day",
            currency_mode=currency_mode,  # type: ignore[arg-type]
        )

    def test_eur_is_the_default(self) -> None:
        request = AnalysisRequest(
            instruments=[AnalysisInstrumentInput(provider="yahoo", symbol="MSFT")],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 5),
        )
        self.assertEqual(request.currency_mode, "eur")

    def test_a_dollar_series_is_converted_at_the_cached_rates(self) -> None:
        self._seed_usd_instrument()
        # Il cambio si muove: 0,90 e poi 0,80 euro per dollaro.
        self._seed_rates({"2026-01-02": 0.90, "2026-01-05": 0.80})

        analysis = AnalysisService().build_analysis(self._request("eur"))
        metric = analysis.metrics[0]

        # 100 $ x 0,90 = 90 EUR; 110 $ x 0,80 = 88 EUR: in euro si PERDE, benche'
        # il titolo in dollari sia salito del 10%. E' proprio il rendimento di
        # cambio che la modalita' 'eur' deve mostrare.
        self.assertEqual(metric["currency"], "EUR")
        self.assertAlmostEqual(float(metric["last_price"]), 88.0, places=4)
        self.assertAlmostEqual(float(metric["total_return_pct"]), -2.2222, places=3)

    def test_the_native_mode_leaves_the_series_in_its_own_currency(self) -> None:
        self._seed_usd_instrument()
        self._seed_rates({"2026-01-02": 0.90, "2026-01-05": 0.80})

        analysis = AnalysisService().build_analysis(self._request("native"))
        metric = analysis.metrics[0]

        self.assertEqual(metric["currency"], "USD")
        self.assertAlmostEqual(float(metric["last_price"]), 110.0, places=4)
        self.assertAlmostEqual(float(metric["total_return_pct"]), 10.0, places=4)

    def test_without_the_rates_it_says_so_instead_of_assuming_parity(self) -> None:
        """Un cambio mancante non vale 1:1: meglio fermarsi e dirlo."""
        self._seed_usd_instrument()

        with self.assertRaises(MarketDataError) as raised:
            AnalysisService().build_analysis(self._request("eur"))

        self.assertIn("USD/EUR", str(raised.exception))

    def test_a_euro_series_is_untouched(self) -> None:
        upsert_instrument(
            {
                "provider": "yahoo",
                "symbol": "ASML.AS",
                "display_name": "ASML",
                "currency": "EUR",
                "quote_type": "EQUITY",
                "exchange_name": "AMS",
                "last_synced_at": "2026-01-05T00:00:00+00:00",
            }
        )
        dated_prices("yahoo", "ASML.AS", {"2026-01-02": 100.0, "2026-01-05": 110.0})

        analysis = AnalysisService().build_analysis(
            AnalysisRequest(
                instruments=[
                    AnalysisInstrumentInput(provider="yahoo", symbol="ASML.AS")
                ],
                start_date=date(2026, 1, 1),
                end_date=date(2026, 1, 5),
                rolling_window_value=1,
                rolling_window_unit="day",
            )
        )
        metric = analysis.metrics[0]

        self.assertEqual(metric["currency"], "EUR")
        self.assertAlmostEqual(float(metric["last_price"]), 110.0, places=4)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
