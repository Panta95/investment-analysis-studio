"""Problems count attempts, retain evidence and never recover private messages."""

import ast
import json
import tempfile
from datetime import UTC
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.testclient import TestClient

from _api_support import ApiTestCase
from app.core.application_warnings import diagnostic_warning, replay_warnings
from app.core.diagnostic_middleware import DiagnosticMiddleware
from app.core.diagnostics import (
    Diagnostics,
    diagnostic_scope,
    diagnostics,
    operation,
    operation_id,
)
from app.core.warning_catalog import WARNING_CATALOG
from app.services.price_validation import PriceValidation, PriceValidationError
from app.services.provider_contract import ProviderFailure


class IssueStorageTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Diagnostics()
        self.log.start(Path(self.tmp.name))
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.log.close)

    def fail(self, code="empty_data", **fields):
        self.log.emit(
            "provider.failed",
            level="ERROR",
            error_code=code,
            activity="holdings",
            entity_type="card",
            entity_id="card-a",
            card_id="card-a",
            provider="morningstar",
            **fields,
        )

    def test_three_layers_one_attempt_and_later_attempt(self):
        token = operation_id.set("run-a")
        try:
            for _ in range(3):
                self.fail()
            operation_id.set("run-b")
            self.fail()
        finally:
            operation_id.reset(token)
        issue = self.log.issues()["issues"][0]
        self.assertEqual(issue["attempt_count"], 2)
        self.assertEqual(issue["event_count"], 4)
        self.assertEqual(len(self.log.events(group=issue["id"])["events"]), 4)
        self.assertIsNone(issue["last_success_at"])
        self.log.emit(
            "automation.item_completed",
            status="updated",
            activity="holdings",
            entity_type="card",
            entity_id="card-a",
            provider="yahoo",
        )
        self.assertIsNone(self.log.issues()["issues"][0]["last_success_at"])
        self.log.emit(
            "automation.item_completed",
            status="unchanged",
            activity="holdings",
            entity_type="card",
            entity_id="card-a",
            provider="morningstar",
        )
        self.assertIsNotNone(
            self.log.issues(level="ERROR")["issues"][0]["last_success_at"]
        )

    def test_hours_and_summary_describe_the_band(self):
        from datetime import datetime, timedelta

        from app.core.diagnostic_issues import hour_slot, summarize

        token = operation_id.set("run-a")
        try:
            self.fail()
            self.fail()
            operation_id.set("run-b")
            self.fail()
            operation_id.set("run-c")
            self.log.emit(
                "application.warning",
                level="WARNING",
                issue_code="stale_quote",
                activity="quotes",
                entity_type="card",
                entity_id="card-b",
                provider="yahoo",
            )
        finally:
            operation_id.reset(token)
        self.log.emit(
            "automation.item_completed",
            status="updated",
            activity="quotes",
            entity_type="card",
            entity_id="card-b",
            provider="yahoo",
        )
        page = self.log.issues()
        error = next(i for i in page["issues"] if i["level"] == "ERROR")
        self.assertEqual(len(error["hours"]), 24)
        # Two attempts in the current hour, none before.
        self.assertEqual(error["hours"][23], 2)
        self.assertEqual(sum(error["hours"]), 2)
        self.assertEqual(
            page["summary"],
            {
                "errors": 1,
                "errors_resolved": 0,
                "warnings": 1,
                "warnings_resolved": 1,
                "attempts": 3,
                "events": 4,
                "top_provider": {"provider": "morningstar", "attempts": 2},
            },
        )
        now = datetime(2026, 11, 4, 12, 30, tzinfo=UTC)
        self.assertEqual(hour_slot((now - timedelta(minutes=20)).isoformat(), now), 23)
        self.assertEqual(
            hour_slot((now - timedelta(hours=5, minutes=1)).isoformat(), now), 18
        )
        self.assertIsNone(hour_slot((now - timedelta(hours=24)).isoformat(), now))
        self.assertIsNone(hour_slot("not a date", now))
        old = {
            "id": "x",
            "timestamp": (now - timedelta(days=2)).isoformat(),
            "level": "ERROR",
            "event": "provider.failed",
        }
        self.assertEqual(summarize([old], now=now)["issues"][0]["hours"], [0] * 24)

    def test_last_provider_outcome_follows_operations(self):
        self.assertEqual(self.log.provider_outcomes(), {})
        with patch("app.core.diagnostics.diagnostics", self.log):
            with self.assertRaises(ValueError):
                with operation("history", "yahoo"):
                    raise ValueError("private text")
            failed = self.log.provider_outcomes()["yahoo"]
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["operation"], "history")
            self.assertNotIn("private", json.dumps(failed))
            with operation("history", "yahoo"):
                pass
            with operation("plain"):
                pass
        outcomes = self.log.provider_outcomes()
        self.assertEqual(outcomes["yahoo"]["status"], "ok")
        self.assertIsNone(outcomes["yahoo"]["error_code"])
        self.assertEqual(set(outcomes), {"yahoo"})
        self.fail("network")
        self.assertEqual(
            self.log.provider_outcomes()["morningstar"]["status"], "failed"
        )
        self.assertEqual(
            self.log.provider_outcomes()["morningstar"]["error_code"], "network"
        )
        self.log.start(Path(self.tmp.name))
        self.assertEqual(self.log.provider_outcomes(), {})

    def test_legacy_error_and_warning_remain_honest(self):
        self.log.emit("automation.item_completed", status="error")
        self.log.emit("client.warning", level="WARNING", route="/api/:id", count=135)
        issues = self.log.issues()["issues"]
        self.assertEqual(len(issues), 2)
        self.assertEqual(issues[0]["attempt_count"], 1)
        self.assertIn("dettaglio non disponibile", issues[0]["title"])
        self.assertEqual(issues[1]["level"], "ERROR")
        self.assertEqual(self.log.events()["events"][1]["level"], "INFO")

    def test_scans_beyond_event_page_and_restart(self):
        self.fail()
        for _ in range(550):
            self.log.emit("ordinary.event")
        self.assertFalse(
            any(e["level"] == "ERROR" for e in self.log.events()["events"])
        )
        self.assertEqual(self.log.issues()["total"], 1)
        self.log.start(Path(self.tmp.name))
        self.assertEqual(self.log.issues()["total"], 1)
        self.fail("invalid_data")
        first = self.log.issues(limit=1)
        second = self.log.issues(limit=1, before=first["next_cursor"])
        self.assertNotEqual(first["issues"][0]["id"], second["issues"][0]["id"])
        with patch("app.core.diagnostic_issues.MAX_GROUPS", 1):
            self.assertTrue(self.log.issues()["truncated"])

    def test_validation_details_are_bounded_and_safe(self):
        report = PriceValidation(provider="yahoo", symbol="TEST", basis="close")
        report.issues = [
            {
                "code": "negative_price",
                "field": "close",
                "date": "2026-01-01",
                "message": "SECRET",
            }
        ] * 30
        try:
            raise PriceValidationError(report)
        except PriceValidationError as exc:
            self.log.emit("provider.failed", level="ERROR", exc=exc)
        event = self.log.events()["events"][0]
        self.assertEqual(len(event["validation_issues"]), 20)
        self.assertEqual(event["validation_issues"][0]["code"], "negative_price")
        self.assertNotIn("SECRET", json.dumps(event))


class StructuredWarningTests(TestCase):
    def test_request_with_warning_has_summary_without_debug_and_no_private_text(self):
        code = next(
            k
            for k, e in WARNING_CATALOG.items()
            if e["source"] == "instrument_search.search"
        )
        app = FastAPI()
        app.add_middleware(DiagnosticMiddleware)

        @app.get("/portfolios/{portfolio_id}/overview")
        def overview(portfolio_id: str):
            for _ in range(3):
                diagnostic_warning(code, "SECRET user label")
            return {"warnings": ["SECRET user label"]}

        with tempfile.TemporaryDirectory() as temp:
            diagnostics.start(Path(temp))
            try:
                with TestClient(app) as client:
                    response = client.get(
                        "/portfolios/portfolio-a/overview?secret=SECRET"
                    )
                events = diagnostics.events(reference=response.headers["x-request-id"])[
                    "events"
                ]
                self.assertEqual(len(events), 2)
                self.assertEqual(events[0]["event"], "request.completed")
                self.assertEqual(events[0]["level"], "INFO")
                self.assertEqual(events[1]["entity_id"], "portfolio-a")
                self.assertEqual(events[1]["route"], "/portfolios/:id/overview")
                self.assertNotIn("SECRET", json.dumps(events))
            finally:
                diagnostics.close()
                diagnostics.directory = None
                diagnostics.buffer.clear()

    def test_route_of_included_router_keeps_the_full_prefix(self):
        # FastAPI >= 0.137 non copia le route dei router inclusi: scope["route"]
        # conosce solo "/{portfolio_id}/fail". La diagnostica deve riportare il
        # percorso completo, come prima, anche se lo stesso router e' incluso
        # due volte con prefissi diversi.
        code = next(
            k
            for k, e in WARNING_CATALOG.items()
            if e["source"] == "instrument_search.search"
        )
        router = APIRouter(prefix="/portfolios")

        @router.get("/{portfolio_id}/fail")
        def fail(portfolio_id: str):
            diagnostic_warning(code, "avviso")
            raise HTTPException(status_code=418)

        app = FastAPI()
        app.add_middleware(DiagnosticMiddleware)
        app.include_router(router, prefix="/api")
        app.include_router(router, prefix="/api/v2")

        with tempfile.TemporaryDirectory() as temp:
            diagnostics.start(Path(temp))
            try:
                with TestClient(app) as client:
                    routes = {}
                    for path in ("/api/portfolios/a/fail", "/api/v2/portfolios/a/fail"):
                        response = client.get(path)
                        routes[path] = {
                            event["event"]: event["route"]
                            for event in diagnostics.events(
                                reference=response.headers["x-request-id"]
                            )["events"]
                        }
            finally:
                diagnostics.close()
                diagnostics.directory = None
                diagnostics.buffer.clear()
        self.assertEqual(
            routes["/api/portfolios/a/fail"]["request.completed"],
            "/api/portfolios/:id/fail",
        )
        self.assertEqual(
            routes["/api/v2/portfolios/a/fail"]["request.completed"],
            "/api/v2/portfolios/:id/fail",
        )
        self.assertEqual(
            set(routes["/api/portfolios/a/fail"].values()),
            {"/api/portfolios/:id/fail"},
        )

    def test_wrapped_exception_retains_provider_entity_and_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            diagnostics.start(Path(temp))
            try:
                with diagnostic_scope(
                    activity="holdings", entity_type="card", entity_id="card-a"
                ):
                    try:
                        try:
                            with operation("fetch_holdings", "morningstar"):
                                raise ProviderFailure("SECRET", code="empty_data")
                        except ProviderFailure as cause:
                            raise RuntimeError("PRIVATE") from cause
                    except RuntimeError as error:
                        diagnostics.emit("service.failed", level="ERROR", exc=error)
                issues = diagnostics.issues()["issues"]
                self.assertEqual(len(issues), 1)
                self.assertEqual(issues[0]["attempt_count"], 1)
                self.assertEqual(issues[0]["event_count"], 2)
                self.assertEqual(issues[0]["provider"], "morningstar")
                self.assertNotIn("SECRET", json.dumps(diagnostics.events()))
            finally:
                diagnostics.close()
                diagnostics.directory = None
                diagnostics.buffer.clear()

    def test_catalog_covers_source_sites_and_stable_safe_codes(self):
        root = Path(__file__).resolve().parents[1] / "app/services"
        sites = set()
        for path in root.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "diagnostic_warning"
                ):
                    sites.add(node.args[0].value)
        self.assertGreater(len(sites), 100)
        self.assertFalse(sites - WARNING_CATALOG.keys())
        for code, entry in WARNING_CATALOG.items():
            self.assertRegex(code, r"^[A-Za-z0-9_.-]{1,80}$")
            self.assertIn(entry["level"], {"INFO", "WARNING", "ERROR"})
            self.assertTrue(entry["title"] and entry["action"] and entry["source"])

    def test_source_deduplication_and_cached_replay_do_not_log_text(self):
        code = next(
            k
            for k, e in WARNING_CATALOG.items()
            if e["source"] == "instrument_search.search"
        )
        message = WARNING_CATALOG[code]["template"].replace("{value}", "SECRET")
        with tempfile.TemporaryDirectory() as temp:
            diagnostics.start(Path(temp))
            try:
                with diagnostic_scope(entity_type="card", entity_id="test"):
                    self.assertEqual(diagnostic_warning(code, message), message)
                    diagnostic_warning(code, message)
                    replay_warnings([message])
                events = diagnostics.events(category="data")["events"]
                self.assertEqual(len(events), 1)
                self.assertNotIn("SECRET", json.dumps(events))
                with diagnostic_scope(entity_type="card", entity_id="test"):
                    replay_warnings([message])
                self.assertEqual(len(diagnostics.events(category="data")["events"]), 2)
            finally:
                diagnostics.close()
                diagnostics.directory = None
                diagnostics.buffer.clear()


class IssueApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        diagnostics.start(self.test_dir / "logs")

    def tearDown(self):
        diagnostics.close()
        diagnostics.directory = None
        diagnostics.buffer.clear()
        super().tearDown()

    def test_permissions_filters_and_export_v2(self):
        self.assertEqual(
            self.client.get("/api/admin/diagnostics/issues").status_code, 401
        )
        self.setup_and_login()
        with (
            diagnostic_scope(activity="holdings", entity_type="card", entity_id="a"),
            operation("test", "morningstar"),
        ):
            diagnostics.emit("test.failed", level="ERROR", error_code="empty_data")
        page = self.client.get(
            "/api/admin/diagnostics/issues?provider=morningstar&level=ERROR"
        ).json()
        self.assertEqual(page["total"], 1)
        group = page["issues"][0]["id"]
        exported = self.client.get(
            "/api/admin/diagnostics/export", params={"group": group}
        ).json()
        self.assertEqual(exported["schema_version"], 2)
        self.assertEqual(exported["issue_summary"]["total"], 1)
        self.assertTrue(exported["events"])
        self.assertFalse(exported["truncated"])
        self.client.post(
            "/api/users", json={"username": "member", "password": "password-sicura"}
        )
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-sicura"},
        )
        self.assertEqual(
            self.client.get("/api/admin/diagnostics/issues").status_code, 403
        )
