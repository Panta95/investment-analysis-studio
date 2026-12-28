"""Contracts, rollback and real adapter HTTP regressions on isolated databases."""

import importlib.util
import sqlite3
import unittest
from contextlib import ExitStack
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd

import _temp
from _api_support import ApiTestCase
from _data_support import price_card
from app.core.config import settings
from app.db import cache
from app.db.connection import _ACTIVE, get_connection
from app.db.instrument_cards import insert_instrument_card
from app.schemas.market import PriceRefreshRequest
from app.services.borsa_italiana import _certificate_records, _price_records
from app.services.market_data import AnalysisService
from app.services.morningstar_parsing import price_records_from_nav
from app.services.price_freshness import asked_recently
from app.services.price_ingestion import (
    PriceStorageError,
    persist_history,
    price_attempt,
    series_state,
)
from app.services.price_validation import (
    PriceValidationError,
    source_today,
    validate_history,
    validated_prices,
)


def row(**changes):
    return {
        "trade_date": "2026-01-05",
        "close": 100.0,
        "adj_close": 99.0,
        "fetched_at": "2026-01-06T20:00:00Z",
        **changes,
    }


def metadata(provider="yahoo", symbol="AAPL", **changes):
    return {
        "provider": provider,
        "symbol": symbol,
        "currency": "EUR",
        "display_name": "Test",
        "last_synced_at": "2026-01-06T20:00:00Z",
        **changes,
    }


class PriceValidationTests(unittest.TestCase):
    def test_yahoo_optional_zeros_preserve_closes_and_warning_on_revalidation(self):
        raw = [
            row(trade_date="2009-02-20", high=0.0, low=0, close=7.4, adj_close=7.4),
            row(trade_date="2010-01-18", open=0.0, close=18.4, adj_close=18.4),
        ]
        prices = validated_prices("yahoo", "TEST", raw)
        for _ in range(3):
            report = prices.validation
            self.assertEqual(report.rows_received, 2)
            self.assertEqual(report.rows_usable, 2)
            self.assertEqual(report.rows_skipped, 0)
            self.assertEqual(report.rows_invalid, 0)
            self.assertEqual(report.optional_zeros_normalized, 3)
            self.assertIsNone(prices[0]["high"])
            self.assertIsNone(prices[0]["low"])
            self.assertIsNone(prices[1]["open"])
            self.assertEqual([p["close"] for p in prices], [7.4, 18.4])
            self.assertEqual([p["adj_close"] for p in prices], [7.4, 18.4])
            self.assertEqual(sum("valori zero" in w for w in report.warnings), 1)
            prices = validated_prices("yahoo", "TEST", prices)
        self.assertEqual(raw[0]["high"], 0.0)
        self.assertEqual(raw[1]["open"], 0.0)

    def test_zero_normalization_does_not_weaken_other_contracts(self):
        for key in ("open", "high", "low"):
            with self.subTest(field=key):
                # Raw writes and audits must still reject unnormalized zeros.
                with self.assertRaises(PriceValidationError):
                    validate_history("yahoo", "TEST", [row(**{key: 0})]).require_valid()
                for provider in ("morningstar", "borsaitaliana", "manual"):
                    with self.assertRaises(PriceValidationError):
                        validated_prices(provider, "TEST", [row(**{key: 0})])
                for value in (False, True, -1, float("inf"), "bad"):
                    with self.assertRaises(PriceValidationError):
                        validated_prices("yahoo", "TEST", [row(**{key: value})])
        for key in ("close", "adj_close"):
            with self.subTest(field=key):
                with self.assertRaises(PriceValidationError):
                    validated_prices("yahoo", "TEST", [row(open=0, **{key: 0})])
                prices = validated_prices(
                    "yahoo",
                    "TEST",
                    [row(open=0, **{key: None}), row(trade_date="2026-01-06")],
                )
                self.assertEqual(prices.validation.rows_skipped, 1)
                self.assertEqual([p["trade_date"] for p in prices], ["2026-01-06"])

    def test_empty_yahoo_response_does_not_recommend_a_redemption(self):
        from app.services.providers import DataProviderError, YahooFinanceProvider

        ticker = SimpleNamespace(history=Mock(return_value=pd.DataFrame()))
        with patch("app.services.providers.yf.Ticker", return_value=ticker):
            with self.assertRaises(DataProviderError) as caught:
                YahooFinanceProvider().download_history(
                    "BITC.DE", date(2026, 1, 1), date(2026, 10, 19)
                )
        self.assertEqual(caught.exception.error_code, "empty_data")
        self.assertIn("non dimostra", str(caught.exception))
        self.assertNotIn("rimborso", str(caught.exception))

    def test_missing_prices_are_skipped_only_during_remote_ingestion(self):
        for provider in ("yahoo", "morningstar", "borsaitaliana"):
            with self.subTest(provider=provider):
                rows = validated_prices(
                    provider, "TEST", [row(close=None), row(trade_date="2026-01-06")]
                )
                # Revalidation must preserve diagnostics through adapters and storage.
                report = validate_history(provider, "TEST", rows, skip_missing=True)
                report.require_valid()
                self.assertEqual(
                    (
                        report.rows_received,
                        report.rows_usable,
                        report.rows_skipped,
                        report.rows_invalid,
                    ),
                    (2, 1, 1, 0),
                )
                self.assertEqual(report.issue_count, 1)
                self.assertEqual(report.rows[0]["trade_date"], "2026-01-06")
        with self.assertRaises(PriceValidationError):
            validated_prices(
                "manual", "TEST", [row(close=None), row(trade_date="2026-01-06")]
            )

    def test_many_missing_prices_cannot_hide_a_blocking_error(self):
        rows = [row(close=None) for _ in range(30)]
        for invalid in (
            row(close=float("inf")),
            row(trade_date="bad"),
            row(close=True),
        ):
            report = validate_history(
                "yahoo", "TEST", [*rows, row(), invalid], skip_missing=True
            )
            with self.assertRaises(PriceValidationError) as caught:
                report.require_valid()
            self.assertGreater(report.error_count, 0)
            self.assertNotIn("[missing_price]", str(caught.exception))
            self.assertLessEqual(len(report.issues), 20)

    def test_morningstar_skips_whole_observation_when_adjusted_price_is_missing(self):
        rows = price_records_from_nav(
            [
                {"date": "2026-01-05", "nav": 100, "totalReturn": 95},
                {"date": "2026-01-06", "nav": 101},
                {"date": "2026-01-07", "nav": 102, "totalReturn": 97},
            ]
        )
        self.assertEqual([r["trade_date"] for r in rows], ["2026-01-05", "2026-01-07"])
        self.assertEqual(rows.validation.rows_skipped, 1)
        self.assertEqual(rows.validation.issues[0]["field"], "adj_close")
        self.assertEqual(rows.validation.basis, "nav_total_return")

    def test_contract_matrix_rejects_invalid_required_values(self):
        for provider in ("yahoo", "morningstar", "borsaitaliana", "manual"):
            for value in (None, True, False, "bad", float("nan"), float("inf"), -1, 0):
                with self.subTest(provider=provider, value=value):
                    report = validate_history(provider, "TEST", [row(close=value)])
                    self.assertGreater(report.issue_count, 0)
                    with self.assertRaises(PriceValidationError):
                        report.require_valid()

    def test_optional_absence_and_volume_zero_are_valid_but_invalid_optional_is_not(
        self,
    ):
        for provider in ("yahoo", "morningstar", "borsaitaliana", "manual"):
            validate_history(provider, "TEST", [row(volume=0)]).require_valid()
            for value in (True, "bad", float("nan"), float("inf"), -1):
                with self.subTest(provider=provider, value=value):
                    with self.assertRaises(PriceValidationError):
                        validate_history(
                            provider, "TEST", [row(high=value)]
                        ).require_valid()

    def test_sorting_and_duplicates_are_independent_of_arrival_order(self):
        rows = [row(trade_date="2026-01-06"), row(), row(fetched_at="different")]
        result = validate_history("yahoo", "TEST", rows)
        result.require_valid()
        self.assertEqual(
            (result.rows_received, result.rows_usable, result.rows_duplicate), (3, 2, 1)
        )
        self.assertEqual(result.rows[0]["trade_date"], "2026-01-05")
        for rows in ([row(), row(close=101)], [row(close=101), row()]):
            with self.assertRaises(PriceValidationError):
                validate_history("yahoo", "TEST", rows).require_valid()

    def test_dates_and_timezone_boundary(self):
        now = datetime(2026, 1, 5, 23, 30, tzinfo=UTC)
        self.assertEqual(source_today("Europe/Rome", now), date(2026, 1, 6))
        self.assertEqual(source_today("America/New_York", now), date(2026, 1, 5))
        validate_history(
            "manual", "X", [row(trade_date="2026-01-06")], now=now
        ).require_valid()
        for day in ("2026-02-30", "garbage", True, "2099-01-01"):
            with self.assertRaises(PriceValidationError):
                validate_history(
                    "yahoo", "X", [row(trade_date=day)], now=now
                ).require_valid()

    def test_morningstar_does_not_invent_nav_or_adjusted_prices(self):
        nav = price_records_from_nav([{"date": "2026-01-05", "nav": 100}])
        self.assertIsNone(nav[0]["adj_close"])
        self.assertEqual(nav.validation.basis, "nav")
        null_return = price_records_from_nav(
            [{"date": "2026-01-05", "nav": 100, "totalReturn": None}]
        )
        self.assertEqual(null_return.validation.basis, "nav")
        for raw in (
            [{"date": "2026-01-05", "totalReturn": 100}],
            [{"date": "2026-01-05", "nav": 100}, {"date": "2026-01-05", "nav": 101}],
            [{"date": "2026-01-05", "nav": True}],
        ):
            with self.assertRaises(PriceValidationError):
                price_records_from_nav(raw)

    def test_borsa_raw_boolean_and_nonfinite_cannot_disappear(self):
        for value in (None, True, float("inf"), float("nan")):
            with self.assertRaises(PriceValidationError):
                _price_records([[1767571200000, value, 100, 100, 100, 100, 0]])
            with self.assertRaises(PriceValidationError):
                _certificate_records(
                    {"historyDt": [{"dt": "20260105", "closePx": value}]}
                )

    def test_report_is_bounded_and_does_not_export_raw_values(self):
        report = validate_history(
            "yahoo",
            "TEST",
            [row(close="cookie=SECRET", trade_date="BAD") for _ in range(100)],
        )
        self.assertEqual(len(report.issues), 20)
        self.assertGreater(report.issue_count, 20)
        self.assertNotIn("SECRET", str(report.public()))
        self.assertNotIn("BAD", str(report.public()))

    def test_missing_adjusted_price_keeps_a_safe_close_preview_without_accepting_the_row(
        self,
    ):
        report = validate_history("yahoo", "TEST", [row(adj_close=None)])
        self.assertEqual(report.rows_usable, 0)
        self.assertEqual(report.preview, [{"date": "2026-01-05", "close": 100.0}])
        with self.assertRaises(PriceValidationError):
            report.require_valid()


class PricePersistenceTests(_temp.IsolatedDataTestCase):
    def test_partial_import_preserves_old_observations_and_real_coverage(self):
        for provider in ("yahoo", "morningstar", "borsaitaliana"):
            with self.subTest(provider=provider):
                meta = metadata(provider, "TEST")
                persist_history(provider, "TEST", meta, [row()])
                with get_connection() as connection:
                    before = dict(
                        connection.execute(
                            "SELECT * FROM prices WHERE provider=? AND symbol='TEST'",
                            (provider,),
                        ).fetchone()
                    )
                report = persist_history(
                    provider,
                    "TEST",
                    meta,
                    [
                        row(close=None),
                        row(trade_date="2026-01-06", close=102),
                        row(trade_date="2026-01-07", close=None),
                    ],
                )
                self.assertEqual(
                    (report.rows_received, report.rows_usable, report.rows_skipped),
                    (3, 1, 2),
                )
                with get_connection() as connection:
                    after = [
                        dict(r)
                        for r in connection.execute(
                            "SELECT * FROM prices WHERE provider=? AND symbol='TEST' ORDER BY trade_date",
                            (provider,),
                        )
                    ]
                self.assertEqual(after[0], before)
                self.assertEqual(len(after), 2)
                coverage = cache.get_price_coverage(provider, "TEST")
                self.assertEqual(coverage["max_date"], "2026-01-06")
                # Retry can fill the actual hole with a real observation later.
                persist_history(
                    provider, "TEST", meta, [row(trade_date="2026-01-07", close=104)]
                )
                self.assertEqual(cache.get_latest_price(provider, "TEST")["price"], 104)

    def snapshot(self):
        with get_connection() as conn:
            return {
                table: [tuple(r) for r in conn.execute(f"SELECT * FROM {table}")]
                for table in ("prices", "instruments")
            }

    def test_every_contract_preserves_cache_then_recovers(self):
        for provider in ("yahoo", "morningstar", "borsaitaliana", "manual"):
            symbol = "TEST"
            meta = metadata(provider, symbol)
            persist_history(provider, symbol, meta, [row()])
            before = self.snapshot()
            for broken in (
                [row(close=None)],
                [row(close=True)],
                [row(close=float("inf"))],
                [row(trade_date="bad")],
                [row(), row(close=102)],
            ):
                with self.subTest(provider=provider, broken=broken):
                    with self.assertRaises(PriceValidationError):
                        with price_attempt(provider, symbol):
                            persist_history(provider, symbol, meta, broken)
                    self.assertEqual(before, self.snapshot())
                    self.assertEqual(
                        series_state(provider, symbol)["last_attempt_status"], "error"
                    )
                    self.assertFalse(
                        asked_recently(cache.get_price_coverage(provider, symbol))
                    )
            for change in ({"currency": "USD"}, {"symbol": "OTHER"}):
                with self.assertRaises(PriceValidationError):
                    persist_history(
                        provider, symbol, {**meta, **change}, [row(close=105)]
                    )
                self.assertEqual(before, self.snapshot())
            persist_history(provider, symbol, meta, [row(close=106)])
            self.assertEqual(cache.get_latest_price(provider, symbol)["price"], 106)

    def test_failure_after_price_write_rolls_back_metadata_prices_and_success(self):
        persist_history("yahoo", "AAPL", metadata(), [row()])
        before, success = (
            self.snapshot(),
            series_state("yahoo", "AAPL")["last_success_at"],
        )
        original = cache.upsert_prices

        def fail(*args, **kwargs):
            original(*args, **kwargs)
            raise sqlite3.OperationalError("simulated full disk")

        with patch("app.db.cache.upsert_prices", side_effect=fail):
            with self.assertRaises(PriceStorageError):
                with price_attempt("yahoo", "AAPL"):
                    persist_history(
                        "yahoo",
                        "AAPL",
                        metadata(display_name="Changed"),
                        [row(close=110)],
                    )
        self.assertEqual(before, self.snapshot())
        self.assertEqual(success, series_state("yahoo", "AAPL")["last_success_at"])
        persist_history("yahoo", "AAPL", metadata(), [row(close=110)])
        self.assertEqual(cache.get_latest_price("yahoo", "AAPL")["price"], 110)

    def test_defensive_writer_and_legacy_empty_rows_do_not_claim_coverage(self):
        cache.upsert_prices("yahoo", "AAPL", [row()])
        before = self.snapshot()
        with self.assertRaises(PriceValidationError):
            cache.upsert_prices("yahoo", "AAPL", [row(close=None)])
        self.assertEqual(before, self.snapshot())
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO prices(provider,symbol,trade_date,adj_close,fetched_at) VALUES ('yahoo','AAPL','2026-02-01',123,'2026-02-01')"
            )
        coverage = cache.get_price_coverage("yahoo", "AAPL")
        self.assertEqual(
            (coverage["row_count"], coverage["max_date"]), (1, "2026-01-05")
        )
        self.assertEqual(cache.get_latest_price("yahoo", "AAPL")["price"], 100)
        points = cache.get_price_points(
            "yahoo", "AAPL", date(2026, 1, 1), date(2026, 3, 1)
        )
        self.assertIsNone(points[-1]["price"])
        self.assertEqual(
            len(cache.get_prices("yahoo", "AAPL", date(2026, 1, 1), date(2026, 3, 1))),
            1,
        )

    def test_nav_only_cannot_remove_existing_adjusted_history(self):
        persist_history("morningstar", "FUND", metadata("morningstar", "FUND"), [row()])
        before = self.snapshot()
        with self.assertRaises(PriceValidationError):
            persist_history(
                "morningstar",
                "FUND",
                metadata("morningstar", "FUND"),
                [row(close=120, adj_close=None)],
            )
        self.assertEqual(before, self.snapshot())

    def test_upgrading_nav_requires_a_complete_compatible_history(self):
        meta = metadata("morningstar", "FUND")
        persist_history("morningstar", "FUND", meta, [row(adj_close=None)])
        before = self.snapshot()
        with self.assertRaises(PriceValidationError):
            persist_history("morningstar", "FUND", meta, [row(trade_date="2026-01-06")])
        self.assertEqual(before, self.snapshot())
        persist_history(
            "morningstar", "FUND", meta, [row(), row(trade_date="2026-01-06")]
        )
        self.assertEqual(
            series_state("morningstar", "FUND")["price_basis"], "nav_total_return"
        )

    def test_failure_after_success_timestamp_also_rolls_back(self):
        from app.services import price_ingestion

        persist_history("yahoo", "AAPL", metadata(), [row()])
        before, state = self.snapshot(), series_state("yahoo", "AAPL")
        original = price_ingestion._success

        def fail(*args):
            original(*args)
            raise sqlite3.OperationalError("simulated failure after final write")

        with patch.object(price_ingestion, "_success", side_effect=fail):
            with self.assertRaises(sqlite3.OperationalError):
                persist_history("yahoo", "AAPL", metadata(), [row(close=108)])
        self.assertEqual(before, self.snapshot())
        self.assertEqual(state, series_state("yahoo", "AAPL"))

    def test_read_only_audit_reports_legacy_and_invalid_without_modifying_database(
        self,
    ):
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO prices(provider,symbol,trade_date,fetched_at) VALUES ('yahoo','BAD','2026-01-01','2026-01-01')"
            )
        script = Path(__file__).resolve().parents[2] / "tools/checks/audit-prices.py"
        spec = importlib.util.spec_from_file_location("audit_prices", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        before = settings.db_path.read_bytes()
        report = module.audit(settings.db_path)
        self.assertEqual((report["series_invalid"], report["series_legacy"]), (1, 1))
        self.assertEqual(settings.db_path.read_bytes(), before)

    def test_sql_usable_filter_matches_the_python_validation(self):
        from app.services.price_validation import usable_price, valid_price_date

        bond = insert_instrument_card(
            {
                "primary_identifier": "IT0000000001",
                "primary_identifier_type": "isin",
                "instrument_type": "bond",
                "name": "BTP",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )["id"]
        future = date.fromordinal(date.today().toordinal() + 3).isoformat()
        rows = [
            ("manual", bond, "2026-01-02", 0, None),
            ("manual", "other", "2026-01-02", 0, None),
            ("manual", "other", "2026-01-03", -1, None),
            ("manual", "other", "2026-01-05", 5, 0),
            ("manual", "other", "2026-01-06", 5, -2),
            ("manual", "other", "2026-01-07", "abc", None),
            ("manual", "other", "2026-01-08", float("inf"), None),
            ("manual", "other", "2026-01-09", 5, float("inf")),
            ("manual", "other", "2026-1-10", 5, None),
            ("manual", "other", "2026-02-30", 5, None),
            ("manual", "other", future, 5, None),
            ("manual", "other", "2026-01-12", 5, 5),
            ("manual", "other", "2026-01-13", 7, None),
        ]
        with get_connection() as conn:
            conn.executemany(
                "INSERT INTO prices(provider,symbol,trade_date,close,adj_close,fetched_at) VALUES (?,?,?,?,?,'x')",
                rows,
            )
            stored = conn.execute(
                "SELECT symbol,trade_date,close,adj_close FROM prices WHERE provider='manual'"
            ).fetchall()
            selected = {
                (r[0], r[1])
                for r in conn.execute(
                    f"SELECT symbol,trade_date FROM prices WHERE {cache._USABLE}"
                )
            }
        expected = {
            (r["symbol"], r["trade_date"])
            for r in stored
            if valid_price_date(r["trade_date"])
            and usable_price(
                r["close"],
                r["adj_close"],
                "manual",
                "bond" if r["symbol"] == bond else None,
            )
        }
        self.assertEqual(selected, expected)
        self.assertIn((bond, "2026-01-02"), selected)
        self.assertEqual(len(selected), 3)


class PriceProtectionHttpTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()

    def yahoo_transport(self, price=101, *, currency="EUR"):
        def history(**kwargs):
            self.assertIsNone(
                _ACTIVE.get(), "Network call while a DB transaction is open"
            )
            return pd.DataFrame(
                {
                    "Close": pd.Series([price], index=["2026-01-05"], dtype=object),
                    "Adj Close": [99.0],
                },
                index=pd.Index(["2026-01-05"], name="Date"),
            )

        return SimpleNamespace(
            history=history,
            info={"currency": currency},
            fast_info={"currency": currency},
        )

    def test_yahoo_historical_ohlc_zeros_do_not_block_new_prices(self):
        ticker = SimpleNamespace(
            history=Mock(
                return_value=pd.DataFrame(
                    {
                        "Open": [7.4, 15.0],
                        "High": [0.0, 16.0],
                        "Low": [0.0, 14.0],
                        "Close": [7.4, 15.5],
                        "Adj Close": [7.4, 15.5],
                        "Volume": [625, 1000],
                    },
                    index=pd.Index(["2009-02-20", "2026-10-16"], name="Date"),
                )
            ),
            info={"currency": "EUR", "exchangeTimezoneName": "Europe/Rome"},
            fast_info={"currency": "EUR"},
        )
        card = price_card("AIGI.MI")
        with patch("app.services.providers.yf.Ticker", return_value=ticker):
            response = self.refresh_card_prices(card)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["results"][0]
        self.assertEqual(result["status"], "updated")
        self.assertEqual((result["rows_usable"], result["rows_invalid"]), (2, 0))
        self.assertTrue(any("2 valori zero" in w for w in result["warnings"]))
        self.assertEqual(cache.get_latest_price("yahoo", "AIGI.MI")["price"], 15.5)
        with get_connection() as conn:
            saved = dict(
                conn.execute(
                    "SELECT * FROM prices WHERE symbol='AIGI.MI' AND trade_date='2009-02-20'"
                ).fetchone()
            )
        self.assertIsNone(saved["high"])
        self.assertIsNone(saved["low"])
        self.assertEqual(
            (saved["close"], saved["adj_close"], saved["volume"]), (7.4, 7.4, 625)
        )

        # A bad close still rejects the entire batch, preserving stored prices.
        ticker.history.return_value.loc["2026-10-16", "Close"] = 0
        with patch("app.services.providers.yf.Ticker", return_value=ticker):
            response = self.refresh_card_prices(card)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error_code"], "invalid_data")
        self.assertEqual(cache.get_latest_price("yahoo", "AIGI.MI")["price"], 15.5)

    def test_real_borsa_http_transports_reject_partial_batches_and_recover(self):
        from _borsa_support import FakeResponse, search_page

        for kind, symbol in (("bond", "IT0005425233"), ("certificate", "CH1139080464")):
            with self.subTest(kind=kind):
                cache.upsert_prices("borsaitaliana", symbol, [row()])
                price = None

                def get(url, **kwargs):
                    self.assertIsNone(_ACTIVE.get())
                    if kwargs.get("params", {}).get("q"):
                        return FakeResponse(text=search_page((symbol, "SEDX")))
                    if "interactive-chart" in url:
                        return FakeResponse(
                            text='<chart-allinone exchcode="XMIL" token="test-token">'
                        )
                    if "/api/instruments/" in url:
                        return FakeResponse(
                            {
                                "history": {
                                    "currency": "EUR",
                                    "historyDt": [{"dt": "20260105", "closePx": price}],
                                }
                            }
                        )
                    return FakeResponse(
                        text=f"<table><tr><td>Codice ISIN</td><td>{symbol}</td></tr><tr><td>Valuta di negoziazione / liquidazione</td><td>EUR</td></tr></table>"
                    )

                def post(*args, **kwargs):
                    self.assertIsNone(_ACTIVE.get())
                    return FakeResponse(
                        {"d": [[1767571200000, price, 100, 100, 100, 100, 0]]}
                    )

                card = price_card(symbol, kind)
                with (
                    patch("app.services.borsa_italiana.requests.get", side_effect=get),
                    patch(
                        "app.services.borsa_italiana.requests.post", side_effect=post
                    ),
                ):
                    response = self.refresh_card_prices(card)
                    self.assertEqual(response.status_code, 400, response.text)
                    self.assertEqual(response.json()["error_code"], "invalid_data")
                    self.assertEqual(
                        cache.get_latest_price("borsaitaliana", symbol)["price"], 100
                    )
                    price = 103
                    response = self.refresh_card_prices(card)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(
                        cache.get_latest_price("borsaitaliana", symbol)["price"], 103
                    )
                    # Un periodo senza sedute, come lo chiede l'aggiornamento di
                    # un simbolo dell'analisi senza scheda (refresh_orchestrator).
                    result = (
                        AnalysisService()
                        .refresh_history(
                            PriceRefreshRequest(
                                provider="borsaitaliana",
                                instrument_type=kind,
                                symbol=symbol,
                                start_date=date(2026, 2, 1),
                                end_date=date(2026, 2, 2),
                                force=True,
                            )
                        )
                        .results[0]
                        .model_dump()
                    )
                    self.assertEqual(result["status"], "unchanged")
                    self.assertTrue(
                        any("periodo richiesto" in w for w in result["warnings"])
                    )

    def test_current_quote_rejects_boolean_and_currency_change_without_losing_cache(
        self,
    ):
        card = insert_instrument_card(
            {
                "primary_identifier": "AAPL",
                "primary_identifier_type": "ticker",
                "yahoo_symbol": "AAPL",
                "name": "Stock",
                "instrument_type": "stock",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )
        now = datetime.now(UTC).isoformat()
        cache.upsert_current_quote(
            "yahoo", "AAPL", {"price": 100, "currency": "EUR", "fetched_at": now}
        )
        before = cache.get_current_quote("yahoo", "AAPL")
        for price, unit in ((True, "EUR"), (float("inf"), "EUR"), (101, "USD")):
            ticker = SimpleNamespace(fast_info={"last_price": price, "currency": unit})
            with patch("app.services.quotes.yf.Ticker", return_value=ticker):
                response = self.client.get(f"/api/cards/{card['id']}/quote")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["error"])
            self.assertEqual(cache.get_current_quote("yahoo", "AAPL"), before)
            self.assertEqual(
                series_state("yahoo", "AAPL", "quote")["last_attempt_status"], "error"
            )
        with patch(
            "app.services.quotes.yf.Ticker",
            return_value=SimpleNamespace(
                fast_info={"last_price": 102, "currency": "EUR"}
            ),
        ):
            response = self.client.get(f"/api/cards/{card['id']}/quote")
        self.assertEqual(response.json()["price"], 102)

    def test_real_yahoo_http_rejects_then_recovers(self):
        cache.upsert_prices("yahoo", "AAPL", [row()])
        card = price_card("AAPL")
        with patch(
            "app.services.providers.yf.Ticker", return_value=self.yahoo_transport(True)
        ):
            response = self.refresh_card_prices(card)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error_code"], "invalid_data")
        self.assertEqual(response.json()["rows_invalid"], 1)
        self.assertEqual(cache.get_latest_price("yahoo", "AAPL")["price"], 100)
        with patch(
            "app.services.providers.yf.Ticker", return_value=self.yahoo_transport()
        ):
            response = self.refresh_card_prices(card)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(cache.get_latest_price("yahoo", "AAPL")["price"], 101)

    def test_fx_http_uses_same_adapter_and_preserves_previous_rate(self):
        cache.upsert_prices("yahoo", "USDEUR=X", [row(close=0.9, adj_close=0.9)])
        with patch(
            "app.services.providers.yf.Ticker",
            return_value=self.yahoo_transport(float("inf")),
        ):
            response = self.client.post(
                "/api/fx/rates/refresh", json={"currencies": ["USD"]}
            )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error_code"], "invalid_data")
        self.assertEqual(cache.get_latest_price("yahoo", "USDEUR=X")["price"], 0.9)

    def test_manual_zero_is_explicit_valid_value_only_for_bonds_and_certificates(self):
        for kind in ("bond", "certificate", "stock"):
            card = insert_instrument_card(
                {
                    "primary_identifier": "TEST",
                    "primary_identifier_type": "ticker",
                    "name": "Manual",
                    "instrument_type": kind,
                    "currency": "EUR",
                    "status": "active",
                    "morningstar_item_range": 0,
                }
            )
            endpoint = f"/api/cards/{card['id']}/prices/manual"
            for value in (True, -1):
                self.assertEqual(
                    self.client.post(
                        endpoint, json={"trade_date": "2026-01-05", "price": value}
                    ).status_code,
                    422,
                )
            response = self.client.post(
                endpoint, json={"trade_date": "2026-01-05", "price": 0}
            )
            self.assertEqual(
                response.status_code, 400 if kind == "stock" else 200, response.text
            )
            if kind != "stock":
                self.assertEqual(
                    cache.get_latest_price("manual", card["id"])["price"], 0
                )
                self.assertTrue(response.json()["warnings"])

    def test_real_morningstar_card_parser_rejects_without_yahoo_fallback(self):
        card = insert_instrument_card(
            {
                "primary_identifier": "IE00B4L5Y983",
                "primary_identifier_type": "isin",
                "isin": "IE00B4L5Y983",
                "name": "Fund",
                "instrument_type": "etf",
                "currency": "EUR",
                "morningstar_security_id": "0P0000N5XS",
                "yahoo_symbol": "SWDA.MI",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )
        fund = SimpleNamespace(
            code="0P0000N5XS",
            isin="IE00B4L5Y983",
            name="Fund",
            asset_type="etf",
            nav=Mock(
                return_value=[{"date": "2026-01-05", "nav": None, "totalReturn": 100}]
            ),
        )
        selected = {"type": "security", "value": {"baseCurrency": "EUR"}}
        with ExitStack() as stack:
            stack.enter_context(
                patch(
                    "app.services.morningstar_prices.fetch_nav",
                    side_effect=lambda *args: fund.nav(),
                )
            )
            stack.enter_context(
                patch("app.services.morningstar.load_mstarpy", return_value=object())
            )
            stack.enter_context(
                patch(
                    "app.services.morningstar.create_morningstar_session",
                    return_value=(object(), {}),
                )
            )
            stack.enter_context(
                patch(
                    "app.services.morningstar._resolve_fund",
                    return_value=(fund, 0, selected),
                )
            )
            yahoo = stack.enter_context(patch("app.services.providers.yf.Ticker"))
            endpoint = f"/api/cards/{card['id']}/prices/refresh?force=true"
            response = self.client.post(endpoint)
            self.assertEqual(response.status_code, 400, response.text)
            self.assertEqual(response.json()["error_code"], "invalid_data")
            yahoo.assert_not_called()
            fund.nav.return_value = [{"date": "2026-01-05", "nav": 100}]
            response = self.client.post(endpoint)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["results"][0]["price_basis"], "nav")
            fund.nav.return_value = [
                {"date": "2026-01-05", "nav": 100, "totalReturn": 95},
                {"date": "2026-01-06", "nav": 101, "totalReturn": 96},
            ]
            self.assertEqual(self.client.post(endpoint).status_code, 200)
            before = cache.get_prices(
                "morningstar", "0P0000N5XS", date(2026, 1, 1), date(2026, 1, 8)
            )
            fund.nav.return_value = [
                {"date": "2026-01-05", "nav": None, "totalReturn": None},
                {"date": "2026-01-06", "nav": 999, "totalReturn": None},
                {"date": "2026-01-07", "nav": 102, "totalReturn": 97},
                {"date": "2026-01-08", "nav": None, "totalReturn": None},
            ]
            response = self.client.post(endpoint)
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()["results"][0]
            self.assertEqual(
                (
                    result["rows_received"],
                    result["rows_usable"],
                    result["rows_skipped"],
                ),
                (4, 1, 3),
            )
            self.assertEqual(result["status"], "updated")
            self.assertTrue(result["warnings"])
            after = cache.get_prices(
                "morningstar", "0P0000N5XS", date(2026, 1, 1), date(2026, 1, 8)
            )
            self.assertEqual(after[:2], before)
            self.assertEqual(len(after), 3)
            self.assertEqual(
                cache.get_price_coverage("morningstar", "0P0000N5XS")["max_date"],
                "2026-01-07",
            )
            yahoo.assert_not_called()


if __name__ == "__main__":
    unittest.main()
