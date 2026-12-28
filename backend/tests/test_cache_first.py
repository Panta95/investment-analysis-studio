from __future__ import annotations

import os
import unittest
from datetime import date
from unittest.mock import patch

import _temp
from app.db.cache import upsert_instrument, upsert_prices
from app.schemas.market import (
    AnalysisInstrumentInput,
    AnalysisRequest,
    PriceRefreshRequest,
)
from app.services.errors import MarketDataError
from app.services.manual_composition import ManualCompositionImportService
from app.services.market_data import AnalysisService
from app.services.providers import ProviderPayload


class AnalysisCacheFirstTests(_temp.IsolatedDataTestCase):
    def test_build_analysis_uses_only_cached_prices(self) -> None:
        _seed_prices("AAA", fetched_at="2026-05-20T10:00:00+00:00")

        request = AnalysisRequest(
            instruments=[AnalysisInstrumentInput(provider="yahoo", symbol="AAA")],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 3),
            rolling_window_value=1,
            rolling_window_unit="day",
        )

        with patch("app.services.market_downloads.get_provider") as get_provider:
            response = AnalysisService().build_analysis(request)

        get_provider.assert_not_called()
        self.assertEqual(response.instruments[0].symbol, "AAA")
        self.assertEqual(
            response.instruments[0].last_fetched_at, "2026-05-20T10:00:00+00:00"
        )

    def test_build_analysis_fails_without_cache_and_does_not_download(self) -> None:
        request = AnalysisRequest(
            instruments=[AnalysisInstrumentInput(provider="yahoo", symbol="AAA")],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 3),
        )

        with patch("app.services.market_downloads.get_provider") as get_provider:
            with self.assertRaisesRegex(MarketDataError, "cache"):
                AnalysisService().build_analysis(request)

        get_provider.assert_not_called()

    def test_build_analysis_supports_mixed_provider_inputs(self) -> None:
        _seed_prices("AAA", fetched_at="2026-05-20T10:00:00+00:00", provider="yahoo")
        _seed_prices(
            "IE00B4L5Y983",
            fetched_at="2026-05-20T11:00:00+00:00",
            provider="morningstar",
        )

        request = AnalysisRequest(
            instruments=[
                AnalysisInstrumentInput(provider="yahoo", symbol="AAA"),
                AnalysisInstrumentInput(provider="morningstar", symbol="IE00B4L5Y983"),
            ],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 3),
            rolling_window_value=1,
            rolling_window_unit="day",
        )

        with patch("app.services.market_downloads.get_provider") as get_provider:
            response = AnalysisService().build_analysis(request)

        get_provider.assert_not_called()
        self.assertEqual(response.provider, "mixed")
        self.assertEqual(response.requested_symbols, ["AAA", "IE00B4L5Y983"])
        self.assertEqual(
            [
                (item.provider, item.symbol, item.analysis_key)
                for item in response.instruments
            ],
            [
                ("yahoo", "AAA", "AAA"),
                ("morningstar", "IE00B4L5Y983", "IE00B4L5Y983"),
            ],
        )

    def test_build_analysis_supports_the_same_symbol_on_two_providers(self) -> None:
        _seed_prices("VWCE", fetched_at="2026-05-20T10:00:00+00:00", provider="yahoo")
        _seed_prices(
            "VWCE", fetched_at="2026-05-20T11:00:00+00:00", provider="morningstar"
        )

        request = AnalysisRequest(
            instruments=[
                AnalysisInstrumentInput(provider="yahoo", symbol="VWCE"),
                AnalysisInstrumentInput(provider="morningstar", symbol="VWCE"),
            ],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 3),
            rolling_window_value=1,
            rolling_window_unit="day",
        )

        with patch("app.services.market_downloads.get_provider"):
            response = AnalysisService().build_analysis(request)

        self.assertEqual(response.requested_symbols, ["yahoo:VWCE", "morningstar:VWCE"])
        self.assertEqual(
            sorted(str(metric["symbol"]) for metric in response.metrics),
            ["morningstar:VWCE", "yahoo:VWCE"],
        )

    def test_returns_are_attached_to_the_end_date_of_each_interval(self) -> None:
        """Una serie che salta il 2 gennaio: il suo rendimento del 3 gennaio copre
        due giorni ed e' attribuito alla data finale, non a quella iniziale."""
        prices = [100.0, 104.0, 101.0, 107.0, 103.0, 110.0]
        days = [
            "2026-01-01",
            "2026-01-02",
            "2026-01-03",
            "2026-01-04",
            "2026-01-05",
            "2026-01-06",
        ]
        _seed_series("FULL", list(zip(days, prices)))
        _seed_series(
            "GAPPY",
            [(day, price) for day, price in zip(days, prices) if day != "2026-01-02"],
        )

        request = AnalysisRequest(
            instruments=[
                AnalysisInstrumentInput(provider="yahoo", symbol="FULL"),
                AnalysisInstrumentInput(provider="yahoo", symbol="GAPPY"),
            ],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 6),
            rolling_window_value=1,
            rolling_window_unit="day",
        )

        with patch("app.services.market_downloads.get_provider"):
            response = AnalysisService().build_analysis(request)

        by_symbol = {str(metric["symbol"]): metric for metric in response.metrics}
        # Stesso primo e ultimo prezzo: il rendimento totale non dipende dal buco.
        self.assertAlmostEqual(
            float(by_symbol["FULL"]["total_return_pct"]),
            float(by_symbol["GAPPY"]["total_return_pct"]),
            places=4,
        )

    def test_sharpe_ratio_uses_the_requested_risk_free_rate(self) -> None:
        _seed_prices("AAA", fetched_at="2026-05-20T10:00:00+00:00")

        def sharpe_for(risk_free_rate: float) -> float:
            request = AnalysisRequest(
                instruments=[AnalysisInstrumentInput(provider="yahoo", symbol="AAA")],
                start_date=date(2026, 1, 1),
                end_date=date(2026, 1, 3),
                rolling_window_value=1,
                rolling_window_unit="day",
                risk_free_rate=risk_free_rate,
            )
            with patch("app.services.market_downloads.get_provider"):
                response = AnalysisService().build_analysis(request)
            return float(response.metrics[0]["sharpe_ratio"])

        self.assertGreater(sharpe_for(0.0), sharpe_for(0.05))

    def _sharpe_with_estr(self, start: date) -> tuple[float, object]:
        request = AnalysisRequest(
            instruments=[AnalysisInstrumentInput(provider="yahoo", symbol="AAA")],
            start_date=start,
            end_date=date(2026, 1, 3),
            rolling_window_value=1,
            rolling_window_unit="day",
        )
        with patch("app.services.market_downloads.get_provider"):
            response = AnalysisService().build_analysis(request)
        return float(response.metrics[0]["sharpe_ratio"]), response

    def test_sharpe_uses_estr_when_imported_and_zero_otherwise(self) -> None:
        from app.db.factors import save_revision
        from app.schemas.factors import FactorObservation
        from app.services.factors.sources import builtin_series

        _seed_prices("AAA", fetched_at="2026-05-20T10:00:00+00:00")
        zero, response = self._sharpe_with_estr(date(2026, 1, 1))
        self.assertEqual(response.risk_free["source"], "zero")
        self.assertTrue(any("0%" in note and "€STR" in note for note in response.notes))

        estr = builtin_series()[0]
        save_revision(
            estr.id,
            estr.provider,
            estr.metadata,
            [
                FactorObservation(date=date(2025, 12, 31), value=100.0),
                FactorObservation(date=date(2026, 1, 3), value=100.2),
            ],
            "test",
            None,
            None,
        )
        with_estr, response = self._sharpe_with_estr(date(2026, 1, 1))
        self.assertEqual(response.risk_free["source"], "estr")
        self.assertLess(with_estr, zero)
        self.assertTrue(any("€STR (BCE)" in note for note in response.notes))
        explicit = AnalysisRequest(
            instruments=[AnalysisInstrumentInput(provider="yahoo", symbol="AAA")],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 3),
            rolling_window_value=1,
            rolling_window_unit="day",
            risk_free_rate=0.0,
        )
        with patch("app.services.market_downloads.get_provider"):
            fixed = AnalysisService().build_analysis(explicit)
        self.assertEqual(fixed.risk_free["source"], "fixed")
        self.assertAlmostEqual(float(fixed.metrics[0]["sharpe_ratio"]), zero, places=4)

    def test_estr_rate_is_zero_before_the_series_starts(self) -> None:
        from app.services.risk_free import RiskFreeIndex

        index = RiskFreeIndex([date(2020, 1, 1), date(2021, 1, 1)], [100.0, 102.0])
        self.assertAlmostEqual(
            index.annual_rate(date(2020, 1, 1), date(2021, 1, 1)), 0.02, places=3
        )
        # Due anni, di cui uno senza €STR: la crescita del 2% si spalma su due anni.
        self.assertAlmostEqual(
            index.annual_rate(date(2019, 1, 1), date(2021, 1, 1)),
            1.02**0.5 - 1,
            places=3,
        )
        self.assertEqual(index.annual_rate(date(2018, 1, 1), date(2019, 1, 1)), 0.0)
        self.assertEqual(index.annual_rate(date(2021, 1, 1), date(2021, 1, 1)), 0.0)

    def test_refresh_history_redownloads_the_whole_cached_coverage(self) -> None:
        """L'Adj Close e' ricalcolato all'indietro a ogni dividendo: aggiornare solo
        la coda lascerebbe le righe vecchie con un fattore di aggiustamento diverso."""
        _seed_prices("AAA", fetched_at="2026-05-20T10:00:00+00:00")
        provider = FakeProvider()
        request = PriceRefreshRequest(
            provider="yahoo",
            symbol="AAA",
            start_date=date(2026, 1, 2),
            end_date=date(2026, 1, 3),
        )

        with patch("app.services.market_downloads.get_provider", return_value=provider):
            AnalysisService().refresh_history(request)

        self.assertEqual(provider.calls, [("AAA", date(2026, 1, 1), date(2026, 1, 3))])

    def test_refresh_history_is_the_explicit_download_path(self) -> None:
        provider = FakeProvider()
        request = PriceRefreshRequest(
            provider="yahoo",
            symbol="AAA",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 3),
        )

        with patch("app.services.market_downloads.get_provider", return_value=provider):
            response = AnalysisService().refresh_history(request)

        self.assertEqual(provider.calls, [("AAA", date(2026, 1, 1), date(2026, 1, 3))])
        self.assertEqual(response.results[0].status, "updated")
        self.assertEqual(response.results[0].rows_received, 3)

    def test_search_instruments_uses_provider_network_environment(self) -> None:
        provider = FakeProvider()

        with (
            patch("app.services.market_downloads.get_provider", return_value=provider),
            patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9"}, clear=False),
        ):
            results = AnalysisService().search_instruments("yahoo", "AAA", limit=3)

        self.assertEqual(results[0]["symbol"], "AAA")
        self.assertIsNone(provider.search_proxy_seen)


class ManualCompositionImportTests(unittest.TestCase):
    def test_manual_csv_import_reads_date_weights_and_limit(self) -> None:
        csv_text = """Fund Holdings as of,"18.May.2026"

Ticker,Name,Sector,Asset Class,Market Value,Weight (%),Shares,Location,Market Currency
"AAA","AAA HOLDING","Technology","Equity","1 234,50","60,25","10,00","United States","USD"
"BBB","BBB HOLDING","Financials","Equity","500,00","39,75","5,00","Italy","EUR"
"""

        imported = ManualCompositionImportService().import_csv(
            symbol="SWDA.MI",
            csv_text=csv_text,
            file_name="SWDA_holdings.csv",
            limit=1,
        )

        self.assertEqual(len(imported.holdings), 1)
        self.assertEqual(imported.as_of, "2026-05-18")
        self.assertEqual(imported.holdings[0].symbol, "AAA")
        self.assertEqual(imported.holdings[0].weight_pct, 60.25)
        self.assertEqual(imported.sector_exposure[0].label, "Technology")
        self.assertEqual(imported.country_exposure[0].label, "United States")


class IncrementalDownloadTests(_temp.IsolatedDataTestCase):
    """Da quale data si riscarica, dato cio' che c'e' gia' in cache.

    Due regole opposte a seconda che il fornitore corregga o no il passato. Sono
    facili da uniformare per sbaglio -- sembrano una duplicazione -- e questi
    test dicono che non lo sono.
    """

    def _requested_start(self, provider: str, symbol: str) -> date:
        """La data di inizio con cui il servizio chiama davvero il fornitore."""
        seen: list[date] = []

        class _Spy:
            provider_name = provider

            def download_history(
                self,
                symbol: str,
                start_date: date,
                end_date: date,
                item_range: int = 0,
            ) -> ProviderPayload:
                seen.append(start_date)
                return ProviderPayload(
                    metadata={
                        "provider": provider,
                        "symbol": symbol,
                        "display_name": symbol,
                        "currency": "EUR",
                        "quote_type": "bond",
                        "exchange_name": "MOT",
                        "last_synced_at": "2026-01-10T00:00:00+00:00",
                    },
                    prices=[
                        {
                            "trade_date": "2026-01-10",
                            "close": 100.0,
                            "adj_close": 100.0,
                            "fetched_at": "2026-01-10T00:00:00Z",
                        }
                    ],
                )

            def search_instruments(self, query: str, limit: int = 8):
                return []

        with patch("app.services.market_downloads.get_provider", return_value=_Spy()):
            AnalysisService().refresh_history(
                PriceRefreshRequest(
                    provider=provider,
                    symbol=symbol,
                    start_date=date(2026, 1, 2),
                    end_date=date(2026, 1, 10),
                )
            )
        return seen[0]

    def test_a_provider_that_revises_the_past_reopens_from_the_beginning(self) -> None:
        # Cache dal 1 al 3 gennaio: pur avendo chiesto dal 2, si riparte dal 1,
        # o le righe vecchie resterebbero con un adj_close di un'altra epoca.
        _seed_prices("AAA", fetched_at="2026-01-03T10:00:00+00:00", provider="yahoo")
        self.assertEqual(self._requested_start("yahoo", "AAA"), date(2026, 1, 1))

    def test_a_provider_that_does_not_revise_it_only_asks_for_the_tail(self) -> None:
        # Un prezzo di obbligazione non cambia piu': dei nove giorni chiesti ne
        # servono due, dall'ultimo gia' coperto in avanti.
        _seed_prices(
            "IT0005425233",
            fetched_at="2026-01-03T10:00:00+00:00",
            provider="borsaitaliana",
        )
        self.assertEqual(
            self._requested_start("borsaitaliana", "IT0005425233"), date(2026, 1, 3)
        )

    def test_the_tail_overlaps_by_one_day(self) -> None:
        """Si riparte DALL'ultimo giorno coperto, non dal successivo: recupera
        una quotazione pubblicata in ritardo e non costa nulla."""
        _seed_prices(
            "IT0005425233",
            fetched_at="2026-01-03T10:00:00+00:00",
            provider="borsaitaliana",
        )
        start = self._requested_start("borsaitaliana", "IT0005425233")
        self.assertEqual(start, date(2026, 1, 3))
        self.assertNotEqual(start, date(2026, 1, 4))

    def test_the_first_run_takes_everything_available(self) -> None:
        # Cache vuota: la data chiesta passa intatta, ed e' quella che sceglie
        # la finestra piu' ampia sul fornitore.
        self.assertEqual(
            self._requested_start("borsaitaliana", "IT0000000000"), date(2026, 1, 2)
        )


class FakeProvider:
    provider_name = "yahoo"

    def __init__(self) -> None:
        self.calls: list[tuple[str, date, date]] = []
        self.search_proxy_seen: str | None = None

    def download_history(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        item_range: int = 0,
    ) -> ProviderPayload:
        self.calls.append((symbol, start_date, end_date))
        return ProviderPayload(
            metadata={
                "provider": "yahoo",
                "symbol": symbol,
                "display_name": "AAA Fund",
                "currency": "EUR",
                "quote_type": "ETF",
                "exchange_name": "TEST",
                "last_synced_at": "2026-05-20T10:00:00+00:00",
            },
            prices=[
                _price("2026-01-01", 100.0),
                _price("2026-01-02", 101.0),
                _price("2026-01-03", 102.0),
            ],
        )

    def search_instruments(
        self, query: str, limit: int = 8
    ) -> list[dict[str, str | None]]:
        self.search_proxy_seen = os.environ.get("HTTP_PROXY")
        return [
            {
                "provider": "yahoo",
                "symbol": query,
                "display_name": "AAA Fund",
                "secondary_identifier": query,
                "exchange_name": "TEST",
                "quote_type": "ETF",
                "currency": "EUR",
            }
        ]


def _seed_prices(symbol: str, fetched_at: str, provider: str = "yahoo") -> None:
    upsert_instrument(
        {
            "provider": provider,
            "symbol": symbol,
            "display_name": "AAA Fund",
            "currency": "EUR",
            "quote_type": "ETF",
            "exchange_name": "TEST",
            "last_synced_at": fetched_at,
        }
    )
    upsert_prices(
        provider,
        symbol,
        [
            _price("2026-01-01", 100.0, fetched_at),
            _price("2026-01-02", 101.0, fetched_at),
            _price("2026-01-03", 102.0, fetched_at),
        ],
    )


def _seed_series(
    symbol: str,
    observations: list[tuple[str, float]],
    provider: str = "yahoo",
    fetched_at: str = "2026-05-20T10:00:00+00:00",
) -> None:
    upsert_instrument(
        {
            "provider": provider,
            "symbol": symbol,
            "display_name": symbol,
            "currency": "EUR",
            "quote_type": "ETF",
            "exchange_name": "TEST",
            "last_synced_at": fetched_at,
        }
    )
    upsert_prices(
        provider,
        symbol,
        [_price(trade_date, close, fetched_at) for trade_date, close in observations],
    )


def _price(
    trade_date: str,
    close: float,
    fetched_at: str = "2026-05-20T10:00:00+00:00",
) -> dict[str, str | float | None]:
    return {
        "trade_date": trade_date,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "adj_close": close,
        "volume": 1000.0,
        "fetched_at": fetched_at,
    }


if __name__ == "__main__":
    unittest.main()
