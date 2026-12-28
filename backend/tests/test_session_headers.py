import asyncio
import unittest
from datetime import UTC, datetime, timedelta

from _api_support import ApiTestCase
from app.core.config import settings
from app.core.session_headers import SessionHeadersMiddleware
from app.db.sessions import touch_session
from app.services.auth import hash_token


class SessionHeadersApiTests(ApiTestCase):
    def test_renewal_and_identity_on_json_stream_export_and_empty_response(self):
        self.setup_and_login()
        user_id = self.client.get("/api/auth/me").json()["id"]
        token = self.client.cookies.get(settings.session_cookie_name)
        for method, path, body in (
            ("GET", "/api/accounts", None),
            ("POST", "/api/refresh", {"scope": {}}),
            ("GET", "/api/export/json", None),
            ("POST", "/api/auth/sessions/logout-others", None),
        ):
            with self.subTest(path=path):
                touch_session(
                    hash_token(token),
                    (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                )
                response = self.client.request(method, path, json=body)
                self.assertIn(response.status_code, (200, 204), response.text)
                self.assertEqual(response.headers["X-Authenticated-User"], user_id)
                self.assertEqual(len(response.headers.get_list("set-cookie")), 1)
                self.assertIn(token, response.headers["set-cookie"])
        logout = self.client.post("/api/auth/logout")
        self.assertIn("Max-Age=0", logout.headers["set-cookie"])
        self.assertNotIn("X-Authenticated-User", logout.headers)
        self.assertEqual(self.client.get("/api/accounts").status_code, 401)


class ExplicitCookieTests(unittest.TestCase):
    def test_explicit_session_cookie_wins_and_other_cookies_are_preserved(self):
        sent = []

        async def endpoint(scope, receive, send):
            scope["state"] = {
                "session_headers": [
                    (b"x-authenticated-user", b"owner"),
                    (b"set-cookie", b"session=renewed; Path=/"),
                ]
            }
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [
                        (b"set-cookie", b"session=; Max-Age=0; Path=/"),
                        (b"set-cookie", b"preference=dark; Path=/"),
                    ],
                }
            )

        async def send(message):
            sent.append(message)

        asyncio.run(SessionHeadersMiddleware(endpoint)({"type": "http"}, None, send))
        self.assertEqual(
            sent[0]["headers"],
            [
                (b"set-cookie", b"session=; Max-Age=0; Path=/"),
                (b"set-cookie", b"preference=dark; Path=/"),
                (b"x-authenticated-user", b"owner"),
            ],
        )
