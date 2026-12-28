"""Diagnostics must survive provider failures without exposing their payloads."""

import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import requests
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from _api_support import ApiTestCase
from app.core.diagnostic_middleware import DiagnosticMiddleware
from app.core.diagnostics import Diagnostics, diagnostics, operation, request_id
from app.services.morningstar import MorningstarDataService
from app.services.morningstar_session import cached_session_class
from app.services.provider_contract import ProviderFailure


class DiagnosticStorageTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Diagnostics()
        self.log.start(Path(self.tmp.name))

    def tearDown(self):
        self.log.close()
        self.tmp.cleanup()

    def test_expiry_extend_stop_and_restart(self):
        with patch("app.core.diagnostics.time.monotonic", return_value=100):
            self.log.debug("start")
            self.assertEqual(self.log.deadline, 1900)
            self.log.debug("extend")
            self.assertEqual(self.log.deadline, 3700)
        with patch("app.core.diagnostics.time.monotonic", return_value=3701):
            self.assertFalse(self.log.active())
        self.log.debug("start")
        self.log.debug("stop")
        self.assertFalse(self.log.active())
        self.log.debug("start")
        self.log.start(Path(self.tmp.name))
        self.assertFalse(self.log.active())
        self.assertIn(
            "debug.expired", [e["event"] for e in self.log.events()["events"]]
        )

    def test_rotated_pages_survive_restart_and_partial_line(self):
        self.log.handler.maxBytes = 600
        for _ in range(12):
            self.log.emit("test.error", level="ERROR", provider="morningstar")
        self.assertTrue((Path(self.tmp.name) / "diagnostics.jsonl.1").exists())
        self.log.close()
        with (Path(self.tmp.name) / "diagnostics.jsonl").open("a") as output:
            output.write('{"incomplete":')
        self.log = Diagnostics()
        self.log.start(Path(self.tmp.name))
        first = self.log.events(level="ERROR", limit=2)
        second = self.log.events(level="ERROR", before=first["next_cursor"], limit=2)
        self.assertEqual(len(first["events"]), 2)
        self.assertFalse(
            {e["id"] for e in first["events"]} & {e["id"] for e in second["events"]}
        )

    def test_disk_failure_keeps_bounded_buffer(self):
        with patch.object(
            self.log.handler, "shouldRollover", side_effect=OSError("disk full")
        ):
            for _ in range(520):
                self.log.emit("test.error", level="ERROR")
        self.assertFalse(self.log.writable)
        self.assertEqual(len(self.log.buffer), 500)
        self.assertEqual(len(self.log.events(limit=20)["events"]), 20)

    def test_unwritable_directory_still_records_events(self):
        log = Diagnostics()
        with patch.object(Path, "mkdir", side_effect=PermissionError("denied")):
            log.start(Path(self.tmp.name) / "denied")
        log.emit("test.error", level="ERROR")
        self.assertFalse(log.writable)
        self.assertEqual(log.events()["events"][0]["event"], "test.error")

    def test_time_filters_and_record_size_limit(self):
        self.log.emit("test.error", level="ERROR", identifier="x" * 100000)
        self.assertLess(len(json.dumps(self.log.events()["events"][0])), 32768)
        self.assertFalse(self.log.events(since="9999")["events"])
        self.assertFalse(self.log.events(until="1000")["events"])

    def test_no_secrets_or_raw_bodies_in_errors(self):
        try:
            try:
                raise ValueError(
                    "Cookie: secret-cookie <html>secret-body</html> password=secret-password"
                )
            except ValueError as cause:
                credentials = "user:secret-password"
                raise RuntimeError(
                    f"https://{credentials}@example.invalid/?token=secret-token"
                ) from cause
        except RuntimeError as exc:
            self.log.emit(
                "test.error",
                level="ERROR",
                exc=exc,
                cookies="secret-cookie",
                identifier="https://host/?token=secret-token",
                body="secret-body",
            )
        report = json.dumps(self.log.events())
        for secret in (
            "secret-cookie",
            "secret-body",
            "secret-password",
            "secret-token",
        ):
            self.assertNotIn(secret, report)
        event = self.log.events()["events"][0]
        self.assertEqual(
            [e["type"] for e in event["traceback"]], ["RuntimeError", "ValueError"]
        )
        self.assertTrue(event["traceback"][0]["frames"])


class DiagnosticApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        diagnostics.start(self.test_dir / "logs")

    def tearDown(self):
        diagnostics.close()
        diagnostics.directory = None
        diagnostics.buffer.clear()
        diagnostics.debug("stop")
        super().tearDown()

    def test_admin_controls_filters_export_without_contacting_provider(self):
        self.setup_and_login()
        with patch(
            "app.services.morningstar.load_mstarpy",
            side_effect=AssertionError("must not initialize"),
        ):
            status = self.client.get("/api/admin/diagnostics/status")
            self.assertEqual(status.status_code, 200)
            self.assertFalse(status.json()["debug_active"])
            enabled = self.client.post(
                "/api/admin/diagnostics/debug", json={"action": "start"}
            )
            self.assertTrue(enabled.json()["debug_active"])
        token = request_id.set("example-request")
        with operation("fetch_history", "morningstar"):
            diagnostics.emit("test.error", level="ERROR", error_code="timeout")
        request_id.reset(token)
        params = {
            "reference": "example-request",
            "provider": "morningstar",
            "level": "ERROR",
        }
        page = self.client.get("/api/admin/diagnostics/events", params=params)
        self.assertEqual(len(page.json()["events"]), 1)
        report = self.client.get("/api/admin/diagnostics/export", params=params)
        self.assertEqual(len(report.json()["events"]), 1)
        self.assertIn("attachment", report.headers["content-disposition"])
        self.assertIn("no-store", report.headers["cache-control"])
        self.assertEqual(
            self.client.get("/api/admin/diagnostics/events?limit=999").status_code, 422
        )

    def test_unauthenticated_and_members_are_denied_every_endpoint(self):
        endpoints = ["status", "events", "export"]
        for endpoint in endpoints:
            self.assertEqual(
                self.client.get("/api/admin/diagnostics/" + endpoint).status_code, 401
            )
        self.assertEqual(
            self.client.post(
                "/api/admin/diagnostics/debug", json={"action": "start"}
            ).status_code,
            401,
        )
        self.setup_and_login()
        self.client.post(
            "/api/users", json={"username": "member", "password": "password-sicura"}
        )
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-sicura"},
        )
        for endpoint in endpoints:
            self.assertEqual(
                self.client.get("/api/admin/diagnostics/" + endpoint).status_code, 403
            )
        self.assertEqual(
            self.client.post(
                "/api/admin/diagnostics/debug", json={"action": "start"}
            ).status_code,
            403,
        )

    def test_application_refusals_keep_code_and_place_without_message(self):
        self.setup_and_login()
        missing = self.client.get("/api/portfolios/portafoglio-inesistente")
        self.assertEqual(missing.status_code, 404)
        [event] = [
            e
            for e in diagnostics.events(level="WARNING")["events"]
            if e["event"] == "request.refused"
        ]
        self.assertEqual(event["error_code"], "not_found")
        self.assertEqual(event["route"], "/api/portfolios/:id")
        self.assertEqual(event["method"], "GET")
        frames = event["traceback"][0]["frames"]
        self.assertTrue(any(frame["file"].endswith(".py") for frame in frames))
        self.assertNotIn(missing.json()["detail"], json.dumps(event))
        issues = self.client.get("/api/admin/diagnostics/issues").json()["issues"]
        self.assertIn("not_found", [issue["code"] for issue in issues])
        # Il riassunto della richiesta resta, ma il problema e' gia' nel rifiuto.
        [completed] = [
            e
            for e in diagnostics.events()["events"]
            if e["event"] == "request.completed"
            and e.get("route") == "/api/portfolios/:id"
        ]
        self.assertEqual((completed["level"], completed["http_status"]), ("INFO", 404))

    def test_invalid_requests_name_the_fields_never_the_values(self):
        self.setup_and_login()
        response = self.client.post(
            "/api/accounts", json={"name": ["valore-riservato"], "currency": "EURO"}
        )
        self.assertEqual(response.status_code, 422)
        [event] = [
            e
            for e in diagnostics.events(level="WARNING")["events"]
            if e["event"] == "request.invalid"
        ]
        self.assertEqual(event["error_code"], "invalid_input")
        self.assertEqual(event["route"], "/api/accounts")
        self.assertEqual(
            sorted(row["loc"] for row in event["invalid_fields"]),
            ["body.currency", "body.name"],
        )
        self.assertTrue(all(row["type"] for row in event["invalid_fields"]))
        self.assertNotIn("valore-riservato", json.dumps(event))
        self.assertNotIn("EURO", json.dumps(event))

    def test_provider_http_status_is_kept_apart_from_the_message(self):
        from app.services.borsa_italiana import BorsaItalianaDataError
        from app.services.errors import ServiceError

        failure = ProviderFailure("Il fornitore ha risposto 503", http_status=503)
        diagnostics.emit("test.provider", level="ERROR", exc=failure)
        response = requests.Response()
        response.status_code = 502
        try:
            try:
                raise requests.HTTPError("502 Bad Gateway", response=response)
            except requests.HTTPError as exc:
                raise ServiceError("Prezzi non disponibili") from exc
        except ServiceError as wrapped:
            diagnostics.emit("test.wrapped", level="ERROR", exc=wrapped)
        diagnostics.emit(
            "test.borsa",
            level="ERROR",
            exc=BorsaItalianaDataError("HTTP 403 per IT000", http_status=403),
        )
        diagnostics.emit("test.plain", level="ERROR", exc=ValueError("x"))
        found = {
            e["event"]: e.get("upstream_status")
            for e in diagnostics.events()["events"]
            if e["event"].startswith("test.")
        }
        self.assertEqual(
            found,
            {
                "test.provider": 503,
                "test.wrapped": 502,
                "test.borsa": 403,
                "test.plain": None,
            },
        )

    def test_partial_refresh_records_failure_with_correlation(self):
        from app.schemas.refresh import RefreshItem, RefreshScope, RefreshSymbol
        from app.services.errors import ServiceError
        from app.services.refresh_orchestrator import _refresh_card, refresh

        with (
            patch(
                "app.services.refresh_orchestrator.get_instrument_card",
                return_value={"id": "x"},
            ),
            patch(
                "app.services.refresh_orchestrator.InstrumentCardService.refresh_prices",
                side_effect=ServiceError("failed"),
            ),
        ):
            item = _refresh_card(
                "x",
                "Private portfolio label",
                targets=frozenset({"history"}),
                force=False,
            )
        self.assertEqual(item.error_count, 1)
        self.assertIsNotNone(item.operation_id)
        self.assertNotIn("Private portfolio label", json.dumps(diagnostics.events()))
        with patch(
            "app.services.refresh_orchestrator._refresh_loose_symbol",
            return_value=RefreshItem(
                kind="symbol", key="x", label="x", status="error", error_count=1
            ),
        ):
            list(
                refresh(
                    RefreshScope(
                        symbols=[RefreshSymbol(provider="morningstar", symbol="x")]
                    ),
                    user_id="x",
                    targets=frozenset({"history"}),
                )
            )
        summaries = [
            e
            for e in diagnostics.events()["events"]
            if e["event"] == "refresh.completed"
        ]
        self.assertEqual(summaries[0]["errors"], 1)

    def test_fx_partial_failure_is_counted_when_other_currency_updates(self):
        from app.services.refresh_orchestrator import _refresh_fx

        with (
            patch(
                "app.services.refresh_orchestrator.fx.currencies_in_use",
                return_value=["USD", "GBP"],
            ),
            patch(
                "app.services.refresh_orchestrator.get_earliest_trade_date",
                return_value=None,
            ),
            patch(
                "app.services.refresh_orchestrator.get_earliest_price_date",
                return_value=None,
            ),
            patch(
                "app.services.refresh_orchestrator.fx.refresh_rates",
                return_value=[
                    {"currency": "USD", "status": "updated"},
                    {"currency": "GBP", "status": "error"},
                ],
            ),
        ):
            result = _refresh_fx("user")
        self.assertEqual(result.status, "updated")
        self.assertEqual(result.error_count, 1)
        event = next(
            e for e in diagnostics.events()["events"] if e["event"] == "refresh.item"
        )
        self.assertEqual(event["errors"], 1)
        self.assertEqual(event["level"], "ERROR")

    def test_morningstar_http_statuses_and_timeout(self):
        class Browser(requests.Session):
            def _init_browser_session(self):
                pass

        session = cached_session_class(Browser)(self.test_dir / "cache.json")
        for status, error in ((403, ProviderFailure), (429, requests.HTTPError)):
            response = requests.Response()
            response.status_code = status
            with (
                patch.object(requests.Session, "request", return_value=response),
                self.assertRaises(error),
            ):
                session.get("https://example.test?token=secret")
        with (
            patch.object(
                requests.Session,
                "request",
                side_effect=requests.Timeout("token=secret"),
            ),
            self.assertRaises(requests.Timeout),
        ):
            session.get("https://example.test")
        codes = {e.get("error_code") for e in diagnostics.events()["events"]}
        self.assertTrue({"authentication", "rate_limit", "timeout"}.issubset(codes))
        self.assertNotIn("token=secret", json.dumps(diagnostics.events()))
        session.close()

    def test_empty_and_malformed_provider_data(self):
        for malformed in (False, True):

            def nav(**kwargs):
                if malformed:
                    raise requests.exceptions.JSONDecodeError(
                        "invalid", "secret-body", 0
                    )
                return []

            with (
                patch("app.services.morningstar.load_mstarpy", return_value=object()),
                patch(
                    "app.services.morningstar.create_morningstar_session",
                    return_value=(object(), {}),
                ),
                patch(
                    "app.services.morningstar._resolve_fund",
                    return_value=(SimpleNamespace(code="TEST"), 0, None),
                ),
                patch(
                    "app.services.morningstar_prices.fetch_nav",
                    side_effect=lambda *args: nav(),
                ),
                self.assertRaises(ProviderFailure),
            ):
                MorningstarDataService().fetch_history(
                    "TEST", start_date=date(2020, 1, 1), end_date=date(2020, 1, 2)
                )
        codes = {e.get("error_code") for e in diagnostics.events()["events"]}
        self.assertIn("empty_data", codes)
        self.assertIn("invalid_data", codes)
        self.assertNotIn("secret-body", json.dumps(diagnostics.events()))

    def test_concurrent_requests_streaming_and_unexpected_error(self):
        app = FastAPI()
        app.add_middleware(DiagnosticMiddleware)

        @app.get("/work")
        def work():
            def chunks():
                diagnostics.emit("stream.first")
                yield b"first\n"
                diagnostics.emit("stream.second")
                yield b"second\n"

            return StreamingResponse(chunks())

        @app.get("/broken")
        def broken():
            raise RuntimeError("password=secret")

        @app.get("/interrupted")
        def interrupted():
            def chunks():
                yield b"first\n"
                raise ValueError("secret-body")

            return StreamingResponse(chunks())

        with TestClient(app, raise_server_exceptions=False) as client:
            with ThreadPoolExecutor(max_workers=3) as pool:
                responses = list(pool.map(lambda _: client.get("/work"), range(3)))
            ids = {r.headers["x-request-id"] for r in responses}
            self.assertEqual(len(ids), 3)
            for ref in ids:
                events = diagnostics.events(reference=ref)["events"]
                self.assertEqual(
                    {e["event"] for e in events}, {"stream.first", "stream.second"}
                )
            failure = client.get("/broken")
            self.assertEqual(failure.status_code, 500)
            self.assertTrue(
                diagnostics.events(reference=failure.headers["x-request-id"])["events"]
            )
            interrupted = client.get("/interrupted")
            events = diagnostics.events(reference=interrupted.headers["x-request-id"])[
                "events"
            ]
            self.assertIn("request.interrupted", {e["event"] for e in events})
        self.assertIsNone(request_id.get())
