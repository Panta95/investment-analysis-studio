"""La legenda dell'analisi usa il ticker per gli ETF/azioni e il nome breve altrove.

La chiave dati (analysis_key) resta l'identificatore inserito (ISIN o ticker):
qui si verifica solo l'etichetta di visualizzazione calcolata dal backend.
"""

from __future__ import annotations

import unittest
from datetime import date

import _temp
from _data_support import dated_prices
from app.db.cache import upsert_instrument
from app.db.instrument_cards import insert_instrument_card
from app.schemas.market import AnalysisInstrumentInput, AnalysisRequest
from app.services.market_data import AnalysisService


class AnalysisLabelTests(_temp.IsolatedDataTestCase):
    temp_name = "labels"

    def _request(self, symbol: str) -> AnalysisRequest:
        return AnalysisRequest(
            instruments=[AnalysisInstrumentInput(provider="yahoo", symbol=symbol)],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 5),
            rolling_window_value=1,
            rolling_window_unit="day",
        )

    def test_an_equity_without_a_card_shows_its_ticker(self) -> None:
        upsert_instrument(
            {
                "provider": "yahoo",
                "symbol": "MSFT",
                "display_name": "Microsoft Corporation",
                "currency": "EUR",
                "quote_type": "EQUITY",
                "exchange_name": "NMS",
                "last_synced_at": "2026-01-05T00:00:00+00:00",
            }
        )
        dated_prices("yahoo", "MSFT", {"2026-01-02": 100.0, "2026-01-05": 110.0})

        analysis = AnalysisService().build_analysis(self._request("MSFT"))

        self.assertEqual(analysis.instruments[0].label, "MSFT")

    def test_an_etf_card_supplies_the_ticker(self) -> None:
        insert_instrument_card(
            {
                "primary_identifier": "SWDA.MI",
                "primary_identifier_type": "yahoo_symbol",
                "isin": "IE00B4L5Y983",
                "yahoo_symbol": "SWDA.MI",
                "canonical_symbol": "SWDA",
                "instrument_type": "etf",
                "name": "iShares Core MSCI World UCITS ETF USD (Acc)",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        upsert_instrument(
            {
                "provider": "yahoo",
                "symbol": "SWDA.MI",
                "display_name": "iShares Core MSCI World UCITS ETF USD (Acc)",
                "currency": "EUR",
                "quote_type": "ETF",
                "exchange_name": "MIL",
                "last_synced_at": "2026-01-05T00:00:00+00:00",
            }
        )
        dated_prices("yahoo", "SWDA.MI", {"2026-01-02": 80.0, "2026-01-05": 84.0})

        analysis = AnalysisService().build_analysis(self._request("SWDA.MI"))

        summary = analysis.instruments[0]
        # La chiave dati resta il simbolo inserito; l'etichetta e' il ticker.
        self.assertEqual(summary.analysis_key, "SWDA.MI")
        self.assertEqual(summary.label, "SWDA")


if __name__ == "__main__":
    unittest.main()
