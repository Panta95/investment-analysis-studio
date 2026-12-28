import json
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from _api_support import ApiTestCase
from _data_support import price_card
from app.db.cache import get_prices, upsert_prices
from app.db.connection import get_connection
from app.services.morningstar import load_mstarpy, preload_mstarpy
from app.services.morningstar_session import cached_session_class
from app.services.price_freshness import SESSION_CLOSE_HOUR
from app.services.provider_contract import ProviderFailure, provider_error_code
from app.services.providers import (
    DataProviderError,
    YahooFinanceProvider,
    _provisional_day,
    get_provider,
)


class ProviderContractTests(unittest.TestCase):
    def test_capabilities_distinguish_search_browser_and_quotes(self):
        self.assertTrue(get_provider("morningstar").capabilities.browser_session)
        self.assertFalse(get_provider("yahoo").capabilities.browser_session)
        self.assertFalse(get_provider("borsaitaliana").capabilities.search)
        self.assertFalse(get_provider("borsaitaliana").capabilities.current_quote)
        self.assertTrue(
            get_provider(
                "borsaitaliana", instrument_type="certificate"
            ).capabilities.current_quote
        )
        with self.assertRaises(DataProviderError) as caught:
            get_provider("borsaitaliana").search_instruments("BTP")
        self.assertEqual(caught.exception.error_code, "unsupported")

    def test_errors_keep_their_category_through_wrappers(self):
        for status, category in [
            (401, "authentication"),
            (403, "authentication"),
            (429, "rate_limit"),
            (404, "not_found"),
        ]:
            response = requests.Response()
            response.status_code = status
            error = requests.HTTPError(response=response)
            wrapped = RuntimeError("wrapped")
            wrapped.__cause__ = error
            self.assertEqual(provider_error_code(wrapped), category)
        self.assertEqual(provider_error_code(requests.Timeout()), "timeout")
        self.assertEqual(provider_error_code(requests.ConnectionError()), "network")
        self.assertEqual(
            provider_error_code(ProviderFailure("vuoto", code="empty_data")),
            "empty_data",
        )

    def test_empty_yahoo_is_not_a_network_failure(self):
        ticker = Mock()
        ticker.history.return_value.empty = True
        with patch("app.services.providers.yf.Ticker", return_value=ticker):
            with self.assertRaises(DataProviderError) as caught:
                YahooFinanceProvider().download_history(
                    "EMPTY", date(2026, 1, 1), date(2026, 1, 2)
                )
        self.assertEqual(caught.exception.error_code, "empty_data")

    def test_yahoo_skips_missing_close_or_adjusted_close_with_warning(self):
        for field in ("Close", "Adj Close"):
            with self.subTest(field=field):
                ticker = Mock()
                history = pd.DataFrame(
                    {
                        "Close": [100.0, 101.0],
                        "Adj Close": [99.0, 100.0],
                        "Volume": [10, 20],
                    },
                    index=pd.DatetimeIndex(["2026-01-05", "2026-01-06"], name="Date"),
                )
                history.loc[history.index[1], field] = float("nan")
                ticker.history.return_value = history
                ticker.info = {"currency": "USD"}
                ticker.fast_info = {}
                with patch("app.services.providers.yf.Ticker", return_value=ticker):
                    result = YahooFinanceProvider().download_history(
                        "AAPL", date(2026, 1, 5), date(2026, 1, 6)
                    )
                self.assertEqual(len(result.prices), 1)
                report = result.prices.validation
                self.assertEqual((report.rows_received, report.rows_skipped), (2, 1))
                self.assertEqual(report.issues[0]["date"], "2026-01-06")
                self.assertEqual(report.issues[0]["severity"], "warning")

    def test_todays_bar_is_provisional_until_the_evening_of_its_exchange(self):
        rome, new_york = ZoneInfo("Europe/Rome"), ZoneInfo("America/New_York")
        afternoon = datetime(2026, 10, 23, 15, 0, tzinfo=rome)
        evening = datetime(2026, 10, 23, 20, 0, tzinfo=rome)
        self.assertEqual(_provisional_day(rome, afternoon), "2026-10-23")
        self.assertIsNone(_provisional_day(rome, evening))
        # At 20:00 in Rome New York is still trading.
        self.assertEqual(_provisional_day(new_york, evening), "2026-10-23")
        self.assertEqual(_provisional_day(None, afternoon), "2026-10-23")

    def test_yahoo_drops_todays_bar_while_it_is_provisional(self):
        zone = ZoneInfo("America/New_York")
        local = datetime.now(UTC).astimezone(zone)
        today, yesterday = local.date(), local.date() - timedelta(days=1)
        ticker = Mock()
        ticker.info = {"currency": "USD"}
        ticker.fast_info = {}
        ticker.history.return_value = pd.DataFrame(
            {"Close": [100.0, 101.0], "Adj Close": [100.0, 101.0]},
            index=pd.DatetimeIndex(
                [yesterday.isoformat(), today.isoformat()], name="Date"
            ).tz_localize(zone),
        )
        with patch("app.services.providers.yf.Ticker", return_value=ticker):
            result = YahooFinanceProvider().download_history("AAPL", yesterday, today)
        expected = 1 if local.hour < SESSION_CLOSE_HOUR else 2
        self.assertEqual(len(result.prices), expected)
        self.assertEqual(result.prices[0]["trade_date"], yesterday.isoformat())

    def test_yahoo_complete_history_keeps_distinct_close_and_adjusted_close(self):
        ticker = Mock()
        ticker.info = {"currency": "USD"}
        ticker.fast_info = {}
        ticker.history.return_value = pd.DataFrame(
            {"Close": [100.0], "Adj Close": [95.0]},
            index=pd.DatetimeIndex(["2026-01-05"], name="Date"),
        )
        ticker.fast_info = {}
        ticker.info = {"currency": "USD"}
        with patch("app.services.providers.yf.Ticker", return_value=ticker):
            result = YahooFinanceProvider().download_history(
                "AAPL", date(2026, 1, 5), date(2026, 1, 6)
            )
        self.assertEqual(result.prices[0]["close"], 100.0)
        self.assertEqual(result.prices[0]["adj_close"], 95.0)


class MorningstarAdapterContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "session.json"
        # I test HTTP saltano il lifespan; riproduciamo qui il preload del
        # thread principale anche dopo un import fallito in un TestClient.
        preload_mstarpy()
        self.base = load_mstarpy().MorningstarSession
        self.assertTrue(issubclass(self.base, requests.Session))
        self.assertTrue(callable(self.base._init_browser_session))
        self.session_class = cached_session_class(self.base)

    @staticmethod
    def bootstrap(session):
        session.cookies.set("test-cookie", "not-a-real-cookie")
        session.headers.update({"User-Agent": "contract-test"})

    def test_cache_hit_expiry_and_corruption_with_installed_mstarpy(self):
        with patch.object(
            self.base,
            "_init_browser_session",
            autospec=True,
            side_effect=self.bootstrap,
        ) as bootstrap:
            with self.session_class(self.path) as session:
                self.assertEqual(session.cache_status, "refreshed")
            with self.session_class(self.path) as session:
                self.assertEqual(session.cache_status, "hit")
            self.assertEqual(bootstrap.call_count, 1)
            payload = json.loads(self.path.read_text())
            payload["created_at_utc"] = "2000-01-01T00:00:00+00:00"
            self.path.write_text(json.dumps(payload))
            with self.session_class(self.path) as session:
                self.assertEqual(session.cache_status, "refreshed")
            self.path.write_text("corrotto")
            with self.session_class(self.path) as session:
                self.assertEqual(session.cache_status, "refreshed")
            self.assertEqual(bootstrap.call_count, 3)

    def test_challenge_retries_once_then_reports_authentication(self):
        response = requests.Response()
        response.status_code = 403
        with (
            patch.object(
                self.base,
                "_init_browser_session",
                autospec=True,
                side_effect=self.bootstrap,
            ),
            patch.object(requests.Session, "request", return_value=response) as request,
        ):
            with self.session_class(self.path) as session:
                with self.assertRaises(ProviderFailure) as caught:
                    session.get("https://example.invalid")
        self.assertEqual(caught.exception.error_code, "authentication")
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.kwargs["timeout"], (15, 90))


class ProviderFailureApiTests(ApiTestCase):
    def test_real_yahoo_adapter_imports_valid_rows_and_preserves_skipped_dates(
        self,
    ):
        self.setup_and_login()
        upsert_prices(
            "yahoo",
            "AAPL",
            [
                {
                    "trade_date": "2026-01-05",
                    "close": 100.0,
                    "adj_close": 95.0,
                    "volume": 10.0,
                    "fetched_at": "2026-01-05T20:00:00Z",
                }
            ],
        )
        with get_connection() as connection:
            before = [dict(row) for row in connection.execute("SELECT * FROM prices")]
        ticker = Mock()
        ticker.info = {"currency": "USD"}
        ticker.fast_info = {}
        ticker.history.return_value = pd.DataFrame(
            {
                "Close": [float("nan"), 101.0],
                "Adj Close": [float("nan"), 96.0],
                "Volume": [20, 30],
            },
            index=pd.DatetimeIndex(["2026-01-05", "2026-01-06"], name="Date"),
        )
        # Only substitute the network transport; run the real HTTP/service/adapter/DB flow.
        card = price_card("AAPL", currency="USD")
        with patch("app.services.providers.yf.Ticker", return_value=ticker):
            response = self.refresh_card_prices(card)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["results"][0]
        self.assertEqual(result["status"], "updated")
        self.assertEqual(
            (result["rows_received"], result["rows_usable"], result["rows_skipped"]),
            (2, 1, 1),
        )
        self.assertTrue(result["warnings"])
        with get_connection() as connection:
            after = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM prices ORDER BY trade_date"
                )
            ]
        self.assertEqual(after[0], before[0])
        self.assertEqual((after[1]["close"], after[1]["adj_close"]), (101, 96))

    def test_failed_refresh_preserves_cache_and_returns_a_stable_category(self):
        self.setup_and_login()
        upsert_prices(
            "yahoo",
            "CACHE",
            [
                {
                    "trade_date": "2026-01-05",
                    "close": 100.0,
                    "adj_close": 100.0,
                    "fetched_at": "2026-01-05",
                }
            ],
        )
        before = get_prices("yahoo", "CACHE", date(2026, 1, 1), date(2026, 1, 10))
        provider = Mock()
        provider.download_history.side_effect = DataProviderError(
            "Provider non raggiungibile", code="network"
        )
        card = price_card("CACHE")
        with patch("app.services.market_downloads.get_provider", return_value=provider):
            response = self.refresh_card_prices(card)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error_code"], "network")
        self.assertEqual(
            get_prices("yahoo", "CACHE", date(2026, 1, 1), date(2026, 1, 10)), before
        )
