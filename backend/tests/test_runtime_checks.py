"""Runtime checks are opt-in, bounded and isolated from the real archive."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _temp
from _api_support import ApiTestCase
from app.core.config import settings
from app.runtime_checks.manager import RuntimeChecks, browser_temp_prefix
from app.runtime_checks.models import StepResult, Target
from app.runtime_checks.probes import history_result, run_probe
from app.services.errors import ConflictError
from app.services.provider_contract import ProviderFailure


class RuntimeManagerTests(unittest.TestCase):
    def setUp(self):
        self.data = _temp.isolate(self, "runtime", init=False) / "data"
        self.manager = RuntimeChecks(
            runner=lambda *args: StepResult(status="passed", count=2)
        )
        self.manager.startup()

    def tearDown(self):
        self.manager.shutdown()

    def finish(self, run):
        self.manager.thread.join(10)
        self.assertFalse(self.manager.thread.is_alive())
        return self.manager.get(run["id"])

    def test_only_one_run_and_cancel_cleanup(self):
        entered = threading.Event()

        def runner(step, work, run, cancel, deadline):
            entered.set()
            cancel.wait(5)
            return StepResult(status="passed")

        self.manager.runner = runner
        run = self.manager.start([Target(kind="yahoo", identifier="AAPL")])
        self.assertTrue(entered.wait(2))
        with self.assertRaises(ConflictError):
            self.manager.start([Target(kind="yahoo", identifier="MSFT")])
        self.manager.cancel(run["id"])
        result = self.finish(run)
        self.assertEqual(result["status"], "interrupted")
        self.assertTrue(all(s["status"] == "interrupted" for s in result["steps"]))
        self.assertFalse(list(self.manager.root.glob("run-*")))

    def test_failed_dependencies_skip_but_independent_provider_continues(self):
        calls = []

        def runner(step, *args):
            calls.append(step["id"])
            return (
                StepResult(status="failed", code="authentication")
                if step["step"] == "session"
                else StepResult(status="passed")
            )

        self.manager.runner = runner
        result = self.finish(
            self.manager.start(
                [
                    Target(kind="morningstar", identifier="IE00B4L5Y983"),
                    Target(kind="yahoo", identifier="AAPL"),
                ]
            )
        )
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("morningstar.history", calls)
        self.assertIn("yahoo.history", calls)
        self.assertEqual(result["steps"][1]["result"]["code"], "dependency")

    def test_session_copy_is_private_and_never_written_back(self):
        original = self.data / "morningstar_session_cache.json"
        original.write_text('{"cookies":"secret-cookie"}')

        def runner(step, work, *args):
            if step["step"] == "session":
                self.assertEqual(
                    (work / original.name).read_text(), original.read_text()
                )
                self.assertEqual((work / original.name).stat().st_mode & 0o777, 0o600)
                (work / original.name).write_text("renewed-secret")
            return StepResult(status="passed")

        self.manager.runner = runner
        result = self.finish(
            self.manager.start([Target(kind="morningstar", identifier="IE00B4L5Y983")])
        )
        self.assertEqual(original.read_text(), '{"cookies":"secret-cookie"}')
        self.assertNotIn("secret", json.dumps(result))

    def test_step_setup_failure_does_not_stop_other_providers(self):
        def runner(step, *args):
            if step["kind"] == "morningstar":
                raise PermissionError("private-cookie-path")
            return StepResult(status="passed")

        self.manager.runner = runner
        result = self.finish(
            self.manager.start(
                [
                    Target(kind="morningstar", identifier="IE00B4L5Y983"),
                    Target(kind="yahoo", identifier="AAPL"),
                ]
            )
        )
        self.assertEqual(result["steps"][0]["result"]["code"], "storage")
        self.assertTrue(
            all(
                step["status"] == "passed"
                for step in result["steps"]
                if step["kind"] == "yahoo"
            )
        )
        self.assertNotIn("private-cookie-path", json.dumps(result))

    def test_retains_twenty_and_removes_only_marked_stale_directories(self):
        marked = self.manager.root / "run-stale"
        marked.mkdir()
        (marked / ".runtime-check").touch()
        unrelated = self.manager.root / "run-unrelated"
        unrelated.mkdir()
        self.manager.startup()
        self.assertFalse(marked.exists())
        self.assertTrue(unrelated.exists())
        for _ in range(21):
            self.finish(self.manager.start([Target(kind="yahoo", identifier="AAPL")]))
        self.assertEqual(len(self.manager.list()), 20)

    def test_total_deadline_interrupts_pending_steps(self):
        self.manager.total_timeout = -1
        result = self.finish(
            self.manager.start([Target(kind="yahoo", identifier="AAPL")])
        )
        self.assertTrue(
            all(s["result"]["code"] == "total_timeout" for s in result["steps"])
        )

    @unittest.skipUnless(sys.platform.startswith("linux"), "Chromium Unix sockets")
    def test_browser_socket_with_long_data_path_and_cleanup_on_all_outcomes(self):
        work = self.data / ("long-data-path-" * 10) / "morningstar"
        work.mkdir(parents=True)
        step = {
            "target": {"kind": "morningstar", "identifier": "IE00B4L5Y983"},
            "step": "session",
        }
        run = {"start_date": "2026-01-01", "end_date": "2026-01-31"}
        original_popen = subprocess.Popen
        original_tmpdir = os.environ.get("TMPDIR")
        # A real Unix socket reproduces Chromium's path limit without browser/network.
        code = """
import json, os, pathlib, socket, sys, time
folder = pathlib.Path(os.environ['TMPDIR']) / 'org.chromium.Chromium.123456'
folder.mkdir()
with socket.socket(socket.AF_UNIX) as sock:
    sock.bind(str(folder / 'SingletonSocket'))
    if sys.argv[1] == 'timeout':
        time.sleep(90)
    if sys.argv[1] == 'worker_failed':
        sys.exit(1)
    pathlib.Path(os.environ['DATA_DIR'], 'result.json').write_text(
        json.dumps({'status': 'passed'}))
"""
        for case in ("passed", "worker_failed", "timeout", "cancelled", "launch_error"):
            with self.subTest(case=case):
                paths = []
                cancel = threading.Event()

                def launch(command, **kwargs):
                    env = kwargs["env"]
                    path = Path(env["TMPDIR"])
                    paths.append(path)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o700)
                    self.assertEqual(env["TMP"], str(path))
                    self.assertEqual(env["TEMP"], str(path))
                    self.assertLess(
                        len(
                            os.fsencode(
                                path / "org.chromium.Chromium.123456/SingletonSocket"
                            )
                        ),
                        108,
                    )
                    self.assertEqual(env["DATA_DIR"], str(work))
                    for key in ("SE_CACHE_PATH", "XDG_CACHE_HOME"):
                        self.assertTrue(Path(env[key]).is_relative_to(work))
                    if case == "launch_error":
                        raise OSError("Cannot start worker")
                    process = original_popen(
                        [sys.executable, "-c", code, case], **kwargs
                    )
                    if case == "cancelled":
                        cancel.set()
                    return process

                with patch(
                    "app.runtime_checks.manager.subprocess.Popen", side_effect=launch
                ):
                    if case == "launch_error":
                        with self.assertRaises(OSError):
                            RuntimeChecks._run_step(
                                step, work, run, cancel, time.monotonic() + 2
                            )
                    else:
                        result = RuntimeChecks._run_step(
                            step, work, run, cancel, time.monotonic() + 1
                        )
                        self.assertEqual(
                            result.status if case == "passed" else result.code, case
                        )
                self.assertEqual(len(paths), 1)
                self.assertFalse(paths[0].exists())
                self.assertEqual(os.environ.get("TMPDIR"), original_tmpdir)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux browser temp cleanup")
    def test_startup_cleans_only_own_marked_browser_temporaries(self):
        prefix = browser_temp_prefix()
        with (
            tempfile.TemporaryDirectory(prefix=prefix, dir="/tmp") as stale,
            tempfile.TemporaryDirectory(prefix=prefix, dir="/tmp") as unmarked,
            tempfile.TemporaryDirectory(prefix="other-app-", dir="/tmp") as other,
        ):
            (Path(stale) / ".runtime-check").touch()
            (Path(other) / ".runtime-check").touch()
            link = Path(stale + "-link")
            link.symlink_to(other, target_is_directory=True)
            try:
                self.manager.startup()
                self.assertFalse(Path(stale).exists())
                self.assertTrue(Path(unmarked).exists())
                self.assertTrue(Path(other).exists())
                self.assertTrue(link.is_symlink())
                object.__setattr__(
                    settings, "data_dir", self.data / "other-installation"
                )
                self.assertNotEqual(browser_temp_prefix(), prefix)
            finally:
                object.__setattr__(settings, "data_dir", self.data)
                link.unlink()

    @unittest.skipUnless(os.name == "posix", "Process group cleanup on Raspberry/Linux")
    def test_timeout_kills_worker_and_child_and_isolates_environment(self):
        original_popen = subprocess.Popen
        captured = []
        code = """
import os, pathlib, subprocess, sys, time
p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(90)'])
pathlib.Path(os.environ['DATA_DIR'], 'child.pid').write_text(str(p.pid))
time.sleep(90)
"""

        def launch(command, **kwargs):
            self.assertNotEqual(kwargs["env"]["DATA_DIR"], str(self.data))
            self.assertTrue(kwargs["start_new_session"])
            for key in ("SE_CACHE_PATH", "XDG_CACHE_HOME", "TMPDIR"):
                self.assertTrue(
                    kwargs["env"][key].startswith(kwargs["env"]["DATA_DIR"])
                )
            process = original_popen([sys.executable, "-c", code], **kwargs)
            captured.append(process)
            return process

        work = self.data / "worker"
        work.mkdir()
        step = {"target": {"kind": "yahoo", "identifier": "AAPL"}, "step": "history"}
        run = {"start_date": "2026-01-01", "end_date": "2026-01-31"}
        with patch("app.runtime_checks.manager.subprocess.Popen", side_effect=launch):
            result = RuntimeChecks._run_step(
                step, work, run, threading.Event(), time.monotonic() + 1
            )
        self.assertEqual(result.code, "timeout")
        self.assertIsNotNone(captured[0].returncode)
        child = int((work / "child.pid").read_text())
        # A killed child may briefly remain as a zombie until init reaps it,
        # and reading the stat of a process being reaped fails with ESRCH.
        status = Path(f"/proc/{child}/stat")
        for _ in range(50):
            try:
                if status.read_text().split()[2] == "Z":
                    break
            except (FileNotFoundError, ProcessLookupError):
                break
            time.sleep(0.02)
        else:
            self.fail("Browser child survived timeout")


class RuntimeApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.manager = RuntimeChecks(
            runner=lambda *args: StepResult(status="passed", count=3)
        )
        self.manager.startup()
        self.override = patch("app.api.runtime_checks.runtime_checks", self.manager)
        self.override.start()
        self.base = "/api/admin/diagnostics/runtime-tests"

    def tearDown(self):
        self.manager.shutdown()
        self.override.stop()
        super().tearDown()

    def test_read_routes_are_passive_and_application_db_is_unchanged(self):
        self.setup_and_login()
        with sqlite3.connect(settings.db_path) as conn:
            before = list(conn.iterdump())
        with patch(
            "app.services.morningstar.load_mstarpy",
            side_effect=AssertionError("Not a passive read"),
        ):
            self.assertEqual(self.client.get(self.base + "/catalog").status_code, 200)
            self.assertEqual(self.client.get(self.base).json(), {"runs": []})
        created = self.client.post(
            self.base, json={"selections": [{"kind": "yahoo", "identifier": "AAPL"}]}
        )
        self.assertEqual(created.status_code, 202, created.text)
        self.manager.thread.join(5)
        run_id = created.json()["id"]
        report = self.client.get(self.base + f"/{run_id}/export")
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.json()["run"]["status"], "passed")
        self.assertIn("no-store", report.headers["cache-control"])
        self.assertEqual(self.client.get(self.base + f"/{run_id}").json()["id"], run_id)
        with sqlite3.connect(settings.db_path) as conn:
            self.assertEqual(before, list(conn.iterdump()))

    def test_saved_card_supplies_parameters_without_names_or_notes(self):
        from app.db.instrument_cards import insert_instrument_card

        self.setup_and_login()
        card = insert_instrument_card(
            {
                "primary_identifier": "IE00B4L5Y983",
                "primary_identifier_type": "isin",
                "instrument_type": "etf",
                "isin": "IE00B4L5Y983",
                "morningstar_security_id": "0P0000N5XS",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "name": "private-label",
                "notes": "private-note",
                "status": "active",
            }
        )
        response = self.client.post(
            self.base,
            json={"selections": [{"kind": "morningstar", "card_id": card["id"]}]},
        )
        self.assertEqual(response.status_code, 202, response.text)
        self.manager.thread.join(5)
        report = self.client.get(
            self.base + "/" + response.json()["id"] + "/export"
        ).json()
        target = report["run"]["steps"][0]["target"]
        self.assertEqual(target["security_id"], "0P0000N5XS")
        self.assertEqual(target["currency"], "EUR")
        self.assertNotIn("private-label", json.dumps(report))
        self.assertNotIn("private-note", json.dumps(report))

    def test_admin_only_and_invalid_requests(self):
        for path in ("", "/catalog", "/missing", "/missing/export"):
            self.assertEqual(self.client.get(self.base + path).status_code, 401)
        self.assertEqual(
            self.client.post(
                self.base,
                json={"selections": [{"kind": "yahoo", "identifier": "AAPL"}]},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(self.base + "/missing/cancel").status_code, 401
        )
        self.setup_and_login()
        for selection in (
            {"kind": "yahoo", "identifier": "https://evil.test"},
            {"kind": "yahoo", "identifier": "AAPL", "card_id": "x"},
            {"kind": "unknown", "identifier": "AAPL"},
        ):
            self.assertEqual(
                self.client.post(
                    self.base, json={"selections": [selection]}
                ).status_code,
                422,
            )
        self.assertEqual(
            self.client.post(
                self.base,
                json={"selections": [{"kind": "morningstar", "identifier": "AAPL"}]},
            ).status_code,
            400,
        )
        self.client.post(
            "/api/users", json={"username": "member", "password": "password-sicura"}
        )
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-sicura"},
        )
        for path in ("", "/catalog", "/missing", "/missing/export"):
            self.assertEqual(self.client.get(self.base + path).status_code, 403)
        self.assertEqual(
            self.client.post(self.base + "/missing/cancel").status_code, 403
        )
        self.assertEqual(
            self.client.post(
                self.base,
                json={"selections": [{"kind": "yahoo", "identifier": "AAPL"}]},
            ).status_code,
            403,
        )


class ProbeValidationTests(unittest.TestCase):
    def test_yahoo_missing_close_is_reported_without_hiding_incomplete_history(self):
        import pandas as pd

        # Match Yahoo's observed response: volume exists on a date with NaN prices.
        history = pd.DataFrame(
            {
                "Close": [100.0, float("nan")],
                "Adj Close": [99.0, float("nan")],
                "Volume": [10, 20],
            },
            index=pd.DatetimeIndex(["2020-01-01", "2020-01-02"], name="Date"),
        )
        ticker = SimpleNamespace(
            history=lambda **kwargs: history,
            fast_info={"currency": "USD"},
            info={"currency": "USD"},
        )
        with patch("app.services.providers.yf.Ticker", return_value=ticker):
            result = run_probe(
                Target(kind="yahoo", identifier="AAPL"),
                "history",
                {},
                date(2020, 1, 1),
                date(2020, 1, 2),
            )
        self.assertEqual(result.status, "passed")
        self.assertIsNone(result.code)
        self.assertEqual(result.rows_skipped, 1)
        self.assertTrue(result.warnings)
        self.assertEqual(result.count, 1)
        self.assertEqual(result.first_date, "2020-01-01")
        self.assertEqual(result.last_date, "2020-01-01")
        self.assertEqual(result.preview, [{"date": "2020-01-01", "close": 100.0}])

    def test_yahoo_history_uses_the_exchange_timezone(self):
        import pandas as pd

        history = pd.DataFrame(
            {"Close": [100.0], "Adj Close": [99.0], "Volume": [10]},
            index=pd.DatetimeIndex(["2020-01-02"], name="Date", tz="Europe/Rome"),
        )
        ticker = SimpleNamespace(
            history=lambda **kwargs: history,
            fast_info={"currency": "EUR"},
            info={"currency": "EUR", "exchangeTimezoneName": "Europe/Rome"},
        )
        with patch("app.services.providers.yf.Ticker", return_value=ticker):
            result = run_probe(
                Target(kind="yahoo", identifier="ENI.MI"),
                "history",
                {},
                date(2020, 1, 1),
                date(2020, 1, 3),
            )
        self.assertEqual(result.status, "passed")
        self.assertFalse(
            [w for w in result.warnings if "Fuso della fonte" in str(w)],
            result.warnings,
        )

    def test_missing_closes_never_become_zero_or_adjusted_prices(self):
        result = history_result(
            [{"trade_date": "2020-01-01", "close": None, "adj_close": 100.0}], "USD"
        )
        self.assertEqual(
            (result.status, result.code, result.count), ("failed", "missing_price", 0)
        )
        self.assertIsNone(result.first_date)
        self.assertIsNone(result.last_date)
        self.assertEqual(result.preview, [])
        for row in (
            {"trade_date": "bad", "close": None},
            {"trade_date": "2020-01-01"},
            {"trade_date": "2020-01-01", "close": "bad"},
        ):
            with self.subTest(row=row):
                try:
                    result = history_result(
                        [{"trade_date": "2020-01-01", "close": None}, row]
                    )
                except ProviderFailure:
                    continue
                self.assertEqual(result.status, "failed")
                self.assertGreater(result.rows_invalid, 0)

    def test_empty_malformed_nonfinite_and_currency_mismatch(self):
        for rows, unit, expected in (
            ([], None, None),
            ([{"trade_date": "bad", "close": 1}], None, None),
            ([{"trade_date": "2020-01-01", "close": float("nan")}], None, None),
            ([{"trade_date": "2020-01-01", "close": 1}], "USD", "EUR"),
        ):
            try:
                result = history_result(rows, unit, expected)
            except ProviderFailure:
                continue
            self.assertEqual(result.status, "failed")
            self.assertGreater(result.rows_invalid, 0)
        result = history_result(
            [{"trade_date": "2020-01-01", "close": 1}], "EUR", "EUR"
        )
        self.assertEqual(result.count, 1)
        self.assertEqual(result.first_date, "2020-01-01")
        with self.assertRaises(ValueError):
            StepResult(status="passed", preview=[{"cookie": "secret"}])

    def test_morningstar_search_preserves_listing_and_history_identity(self):
        target = Target(
            kind="morningstar",
            identifier="IE00B4L5Y983",
            currency="EUR",
            security_id="0P0000N5XS",
        )
        state = {}
        with patch(
            "app.services.morningstar.MorningstarDataService.resolve_isin",
            return_value=[
                {
                    "isin": target.identifier,
                    "currency": "EUR",
                    "morningstar_security_id": target.security_id,
                }
            ],
        ):
            result = run_probe(
                target, "search", state, date(2020, 1, 1), date(2020, 2, 1)
            )
        self.assertEqual(result.security_id, target.security_id)
        with (
            patch(
                "app.services.morningstar.MorningstarDataService.fetch_history",
                return_value=SimpleNamespace(fund={"code": "WRONG"}, rows=[]),
            ),
            self.assertRaises(ProviderFailure),
        ):
            run_probe(target, "history", state, date(2020, 1, 1), date(2020, 2, 1))

    def test_worker_uses_real_adapters_with_fake_transport_and_does_not_leak(self):
        # Real worker process, patched transport before its entrypoint. No live network.
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / ".runtime-check").touch()
            (work / "input.json").write_text(
                json.dumps(
                    {
                        "target": {"kind": "yahoo", "identifier": "AAPL"},
                        "step": "history",
                        "start": "2020-01-01",
                        "end": "2020-02-01",
                    }
                )
            )
            script = """
import runpy,sys,requests
from unittest.mock import patch
from types import SimpleNamespace
case=sys.argv[2]
if case in ('passed', 'missing_price'):
    prices=[{'trade_date':'2020-01-01','close':123.0,'adj_close':123.0}]
    if case == 'missing_price':prices.append({'trade_date':'2020-01-02','close':None})
    kwargs={'return_value':SimpleNamespace(metadata={'symbol':'AAPL','currency':'USD'},prices=prices)}
else:
    if case in ('authentication','rate_limit'):
        response=requests.Response();response.status_code=403 if case=='authentication' else 429
        error=requests.HTTPError('cookie=secret password=secret',response=response)
    elif case=='timeout':error=requests.Timeout('password=secret')
    else:error=requests.exceptions.JSONDecodeError('invalid','secret',0)
    kwargs={'side_effect':error}
with patch('app.services.providers.YahooFinanceProvider.download_history',**kwargs):
    sys.argv=['worker',sys.argv[1]]
    runpy.run_module('app.runtime_checks.worker',run_name='__main__')
"""
            env = {
                **os.environ,
                "DATA_DIR": str(work),
                "XDG_CACHE_HOME": str(work / "cache"),
                "SE_CACHE_PATH": str(work / "selenium"),
            }
            for case in (
                "passed",
                "missing_price",
                "authentication",
                "rate_limit",
                "timeout",
                "invalid_data",
            ):
                with self.subTest(case=case):
                    output = subprocess.run(
                        [sys.executable, "-c", script, str(work), case],
                        cwd=settings.root_dir,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=30,
                        check=False,
                    )
                    self.assertEqual(output.returncode, 0, output.stderr)
                    raw = (work / "result.json").read_text()
                    self.assertNotIn("secret", raw)
                    result = json.loads(raw)
                    self.assertEqual(
                        result["status"],
                        "passed" if case in ("passed", "missing_price") else "failed",
                    )
                    if case == "missing_price":
                        self.assertEqual(result["rows_skipped"], 1)
                        self.assertTrue(result["warnings"])
                    elif case != "passed":
                        self.assertEqual(result["code"], case)
                    self.assertFalse((work / "market_cache.sqlite3").exists())

    @unittest.skipUnless(
        sys.platform.startswith("linux"), "Linux display prerequisites"
    )
    def test_browser_prerequisites_only_checked_when_bootstrap_is_needed(self):
        from app.runtime_checks.worker import guard_browser

        calls = []

        class Session:
            def _init_browser_session(self):
                calls.append("browser")

        with (
            patch(
                "app.services.morningstar.load_mstarpy",
                return_value=SimpleNamespace(MorningstarSession=Session),
            ),
            patch.dict(os.environ, {}, clear=True),
        ):
            guard_browser()
            self.assertEqual(calls, [])
            with self.assertRaises(ProviderFailure):
                Session()._init_browser_session()
            self.assertEqual(calls, [])
            os.environ["SELENIUM_CHROME_FLAGS"] = "--headless=new"
            Session()._init_browser_session()
            self.assertEqual(calls, ["browser"])
            self.assertEqual(os.environ["SELENIUM_CHROME_FLAGS"], "--headless=new")

    def test_worker_sqlite_guard_denies_operational_database(self):
        with tempfile.TemporaryDirectory() as directory:
            script = """
import pathlib,sqlite3,sys
from app.runtime_checks.worker import guard_databases
root=pathlib.Path(sys.argv[1]).resolve()
guard_databases(root)
with sqlite3.connect(root/'provider-cache.sqlite'):pass
for path in (root/'market_cache.sqlite3',root.parent/'real.sqlite','file:'+str(root/'provider-cache.sqlite')):
    try: sqlite3.connect(path)
    except PermissionError: pass
    else: raise AssertionError('Database isolation failed')
"""
            result = subprocess.run(
                [sys.executable, "-c", script, directory],
                cwd=settings.root_dir,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
