from __future__ import annotations

import unittest
from datetime import date

import _temp
from app.db.cache import (
    add_price_exclusion,
    get_latest_price,
    get_price_points,
    get_prices,
    get_valuation_prices,
    remove_price_exclusion,
    upsert_instrument,
    upsert_prices,
)
from app.db.instrument_cards import insert_instrument_card
from app.schemas.instrument_card import PriceExclusionRequest
from app.schemas.market import AnalysisInstrumentInput, AnalysisRequest
from app.services.instrument_cards import InstrumentCardError, InstrumentCardService
from app.services.market_data import AnalysisService

_FETCHED = "2026-05-20T10:00:00+00:00"
_START = date(2024, 1, 1)
_END = date(2024, 12, 31)


def _rec(trade_date: str, close: float) -> dict[str, object]:
    return {
        "trade_date": trade_date,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "adj_close": close,
        "volume": 0,
        "fetched_at": _FETCHED,
    }


# Serie con uno spike che rientra il 04.
_SPIKE_SERIES = [
    _rec("2024-01-01", 100.0),
    _rec("2024-01-02", 101.0),
    _rec("2024-01-03", 100.5),
    _rec("2024-01-04", 140.0),
    _rec("2024-01-05", 101.0),
    _rec("2024-01-06", 102.0),
    _rec("2024-01-07", 101.5),
    _rec("2024-01-08", 102.5),
    _rec("2024-01-09", 103.0),
    _rec("2024-01-10", 102.0),
]


class IsolatedDatabaseTestCase(_temp.IsolatedDataTestCase):
    temp_name = "excl"

    def _seed(self, provider: str = "morningstar", symbol: str = "SYM") -> None:
        upsert_instrument(
            {
                "provider": provider,
                "symbol": symbol,
                "display_name": "Serie di prova",
                "currency": "EUR",
                "quote_type": "ETF",
                "exchange_name": "TEST",
                "last_synced_at": _FETCHED,
            }
        )
        upsert_prices(provider, symbol, _SPIKE_SERIES)


class CacheExclusionTests(IsolatedDatabaseTestCase):
    def test_get_prices_skips_excluded_day(self) -> None:
        self._seed()
        add_price_exclusion("morningstar", "SYM", "2024-01-04", "spike", "tester")

        dates = [row["date"] for row in get_prices("morningstar", "SYM", _START, _END)]
        self.assertNotIn("2024-01-04", dates)
        self.assertEqual(len(dates), len(_SPIKE_SERIES) - 1)

        val_dates = [
            row["date"]
            for row in get_valuation_prices("morningstar", "SYM", _START, _END)
        ]
        self.assertNotIn("2024-01-04", val_dates)

    def test_get_latest_price_skips_excluded_last_day(self) -> None:
        self._seed()
        # L'ultimo giorno e' il 10: escludendolo, l'ultimo valido diventa il 09.
        add_price_exclusion("morningstar", "SYM", "2024-01-10", None, None)
        latest = get_latest_price("morningstar", "SYM")
        assert latest is not None
        self.assertEqual(latest["trade_date"], "2024-01-09")

    def test_exclusion_survives_reupsert(self) -> None:
        # La robustezza: un refresh riscrive 'prices', ma l'esclusione resta.
        self._seed()
        add_price_exclusion("morningstar", "SYM", "2024-01-04", "spike", "tester")
        upsert_prices("morningstar", "SYM", _SPIKE_SERIES)  # simula il refresh

        dates = [row["date"] for row in get_prices("morningstar", "SYM", _START, _END)]
        self.assertNotIn("2024-01-04", dates)

    def test_remove_restores_the_day(self) -> None:
        self._seed()
        add_price_exclusion("morningstar", "SYM", "2024-01-04", "spike", "tester")
        removed = remove_price_exclusion("morningstar", "SYM", "2024-01-04")
        self.assertTrue(removed)

        dates = [row["date"] for row in get_prices("morningstar", "SYM", _START, _END)]
        self.assertIn("2024-01-04", dates)
        self.assertEqual(len(dates), len(_SPIKE_SERIES))
        self.assertFalse(remove_price_exclusion("morningstar", "SYM", "2024-01-04"))

    def test_get_price_points_marks_excluded(self) -> None:
        self._seed()
        add_price_exclusion("morningstar", "SYM", "2024-01-04", "spike", "tester")
        points = get_price_points("morningstar", "SYM", _START, _END)
        self.assertEqual(len(points), len(_SPIKE_SERIES))  # esclusi compresi
        flagged = {p["date"]: p["excluded"] for p in points}
        self.assertTrue(flagged["2024-01-04"])
        self.assertFalse(flagged["2024-01-05"])

    def test_exclusion_lowers_volatility(self) -> None:
        # Propagazione: rimosso lo spike, la volatilita' annualizzata scende.
        self._seed()
        request = AnalysisRequest(
            instruments=[AnalysisInstrumentInput(provider="morningstar", symbol="SYM")],
            start_date=_START,
            end_date=_END,
            rolling_window_value=1,
            rolling_window_unit="day",
        )
        before = AnalysisService().build_analysis(request)
        vol_before = before.metrics[0]["annualized_volatility_pct"]
        obs_before = before.instruments[0].observations

        add_price_exclusion("morningstar", "SYM", "2024-01-04", "spike", "tester")
        after = AnalysisService().build_analysis(request)
        vol_after = after.metrics[0]["annualized_volatility_pct"]
        obs_after = after.instruments[0].observations

        self.assertEqual(obs_after, obs_before - 1)
        assert vol_before is not None and vol_after is not None
        self.assertLess(vol_after, vol_before)


class ServiceExclusionTests(IsolatedDatabaseTestCase):
    def _card_with_series(self) -> tuple[str, str]:
        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IE00B4L5Y983",
                    "primary_identifier_type": "isin",
                    "isin": "IE00B4L5Y983",
                    "name": "ETF di prova",
                    "currency": "EUR",
                    "instrument_type": "etf",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        # Con ISIN e senza securityID, la serie vive sotto morningstar:ISIN.
        self._seed(provider="morningstar", symbol="IE00B4L5Y983")
        return card_id, "IE00B4L5Y983"

    def test_series_proposes_and_excludes_then_restores(self) -> None:
        card_id, symbol = self._card_with_series()
        service = InstrumentCardService()

        series = service.get_price_series(card_id)
        self.assertEqual(series.provider, "morningstar")
        self.assertEqual(series.symbol, symbol)
        self.assertEqual(len(series.points), len(_SPIKE_SERIES))
        candidate_dates = {c.trade_date for c in series.candidates}
        self.assertIn("2024-01-04", candidate_dates)

        service.exclude_price(
            card_id,
            PriceExclusionRequest(provider="morningstar", trade_date=date(2024, 1, 4)),
            created_by="tester",
        )
        after = service.get_price_series(card_id)
        self.assertIn("2024-01-04", {e.trade_date for e in after.exclusions})
        self.assertNotIn("2024-01-04", {c.trade_date for c in after.candidates})
        self.assertNotIn(
            "2024-01-04",
            {row["date"] for row in get_prices("morningstar", symbol, _START, _END)},
        )

        service.restore_price(card_id, "morningstar", "2024-01-04")
        self.assertIn(
            "2024-01-04",
            {row["date"] for row in get_prices("morningstar", symbol, _START, _END)},
        )

    def test_exclude_future_date_is_rejected(self) -> None:
        card_id, _ = self._card_with_series()
        service = InstrumentCardService()
        with self.assertRaisesRegex(InstrumentCardError, "futuro"):
            service.exclude_price(
                card_id,
                PriceExclusionRequest(
                    provider="morningstar", trade_date=date(2999, 1, 1)
                ),
            )

    def test_exclude_missing_point_is_rejected(self) -> None:
        card_id, _ = self._card_with_series()
        service = InstrumentCardService()
        with self.assertRaisesRegex(InstrumentCardError, "Nessun prezzo"):
            service.exclude_price(
                card_id,
                PriceExclusionRequest(
                    provider="morningstar", trade_date=date(2024, 6, 15)
                ),
            )

    def test_series_missing_card_raises_not_found(self) -> None:
        from app.services.errors import NotFoundError

        service = InstrumentCardService()
        with self.assertRaises(NotFoundError):
            service.get_price_series("does-not-exist")


if __name__ == "__main__":
    unittest.main()
