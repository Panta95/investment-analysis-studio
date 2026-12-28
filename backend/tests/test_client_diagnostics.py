import json

from _api_support import ApiTestCase
from app.api.client_diagnostics import _limits
from app.core.diagnostics import diagnostics


class ClientDiagnosticTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        _limits.clear()
        diagnostics.start(self.test_dir / "logs")
        self.addCleanup(diagnostics.close)
        self.payload = {
            "events": [
                {
                    "event": "render",
                    "route": "/portfolios/:id",
                    "error_type": "TypeError",
                }
            ]
        }

    def test_members_can_report_but_not_read(self):
        path = "/api/diagnostics/client-events"
        self.assertEqual(self.client.post(path, json=self.payload).status_code, 401)
        self.setup_and_login()
        self.client.post(
            "/api/users", json={"username": "member", "password": "password-sicura"}
        )
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-sicura"},
        )
        self.assertEqual(self.client.post(path, json=self.payload).status_code, 204)
        self.assertEqual(
            self.client.get("/api/admin/diagnostics/events").status_code, 403
        )
        events = diagnostics.events(category="browser")["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event"], "client.render")

    def test_limits_strict_schema_and_system_metadata(self):
        self.setup_and_login()
        path = "/api/diagnostics/client-events"
        invalid = {"events": [{**self.payload["events"][0], "message": "secret"}]}
        self.assertEqual(self.client.post(path, json=invalid).status_code, 422)
        for _ in range(3):
            self.assertEqual(
                self.client.post(
                    path, json={"events": self.payload["events"] * 20}
                ).status_code,
                204,
            )
        self.assertEqual(self.client.post(path, json=self.payload).status_code, 429)
        report = self.client.get(
            "/api/admin/diagnostics/export?category=browser"
        ).json()
        self.assertEqual(len(report["events"]), 60)
        self.assertNotIn("secret", json.dumps(report))
        for key in ("architecture", "python", "parser", "pypdf", "openpyxl"):
            self.assertTrue(report["system"][key])

    def test_responses_that_never_reached_the_app_keep_their_status(self):
        self.setup_and_login()
        path = "/api/diagnostics/client-events"
        events = [
            {"event": "http", "route": "/api/portfolios/:id", "http_status": 502},
            {"event": "http", "route": "/api/accounts", "http_status": 404},
        ]
        self.assertEqual(
            self.client.post(path, json={"events": events}).status_code, 204
        )
        recorded = {
            e["http_status"]: e["level"]
            for e in diagnostics.events(category="browser")["events"]
            if e["event"] == "client.http"
        }
        self.assertEqual(recorded, {502: "ERROR", 404: "WARNING"})
        wrong = {"events": [{**events[0], "http_status": 99}]}
        self.assertEqual(self.client.post(path, json=wrong).status_code, 422)

    def test_changed_session_cannot_submit_previous_users_queue(self):
        self.setup_and_login()
        response = self.client.post(
            "/api/diagnostics/client-events",
            json=self.payload,
            headers={"X-Expected-User": "previous-user"},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(diagnostics.events(category="browser")["events"], [])
