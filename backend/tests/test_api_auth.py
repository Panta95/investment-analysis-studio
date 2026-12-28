"""Confini HTTP dell'autenticazione: setup, login, logout, sessioni, cookie."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import patch

from fastapi.testclient import TestClient

from _api_support import ApiTestCase
from app.core.config import settings
from app.db.sessions import touch_session
from app.db.users import count_users
from app.main import app
from app.services.auth import hash_password, hash_token


class AuthFlowTests(ApiTestCase):
    def test_concurrent_setup_has_one_winner_and_one_conflict(self) -> None:
        barrier = Barrier(2)

        def synchronized_hash(password):
            hashed = hash_password(password)
            barrier.wait(timeout=10)
            return hashed

        def request_setup(username):
            client = TestClient(app, raise_server_exceptions=False)
            try:
                return client.post(
                    "/api/auth/setup",
                    json={
                        "username": username,
                        "password": "password-sicura",
                    },
                )
            finally:
                client.close()

        with patch("app.services.auth.hash_password", side_effect=synchronized_hash):
            with ThreadPoolExecutor(max_workers=2) as executor:
                responses = list(executor.map(request_setup, ["first", "second"]))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
        self.assertEqual(count_users(), 1)
        loser = next(r for r in responses if r.status_code == 409)
        self.assertEqual(loser.json()["detail"]["code"], "setup_completed")

    def test_setup_logs_in_and_me_works(self) -> None:
        self.setup_and_login()
        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["username"], "tester")

    def test_whats_new_is_marked_seen_without_touching_the_profile(self) -> None:
        from app.version import APP_VERSION

        self.setup_and_login()
        before = self.client.get("/api/auth/me").json()
        self.assertIsNone(before["last_seen_version"])
        response = self.client.post("/api/auth/me/seen-version")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["last_seen_version"], APP_VERSION)
        self.assertEqual(response.json()["updated_at"], before["updated_at"])
        session = self.client.get("/api/auth/session").json()
        self.assertEqual(session["user"]["last_seen_version"], APP_VERSION)

    def test_seen_version_needs_a_session(self) -> None:
        self.setup_and_login()
        self.client.cookies.clear()
        response = self.client.post("/api/auth/me/seen-version")
        self.assertEqual(response.status_code, 401)

    def test_me_without_cookie_is_401(self) -> None:
        self.setup_and_login()
        self.client.cookies.clear()
        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 401)

    def test_logout_invalidates_session(self) -> None:
        self.setup_and_login()
        response = self.client.post("/api/auth/logout")
        self.assertEqual(response.status_code, 204)
        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 401)

    def test_wrong_password_then_throttle_429(self) -> None:
        self.setup_and_login()
        self.client.cookies.clear()
        for _ in range(5):
            response = self.client.post(
                "/api/auth/login",
                json={"username": "tester", "password": "sbagliata-123"},
            )
            self.assertEqual(response.status_code, 401)
        # Al sesto tentativo il throttle blocca anche la password giusta.
        response = self.client.post(
            "/api/auth/login",
            json={"username": "tester", "password": "password-sicura"},
        )
        self.assertEqual(response.status_code, 429)

    def test_expired_session_is_401(self) -> None:
        self.setup_and_login()
        token = self.client.cookies.get(settings.session_cookie_name)
        assert token is not None
        past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        touch_session(hash_token(token), past)
        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 401)

    def test_sliding_renewal_refreshes_the_cookie(self) -> None:
        """Quando il server estende la sessione, deve rinnovare anche il cookie.

        Senza il Set-Cookie di rinnovo il browser butta il cookie alla scadenza
        originaria e l'utente viene sloggato con la sessione ancora valida.
        """
        self.setup_and_login()
        token = self.client.cookies.get(settings.session_cookie_name)
        assert token is not None
        # Sessione vicina alla scadenza (sotto meta' TTL): il prossimo accesso
        # autenticato la estende e deve riemettere il cookie.
        soon = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        touch_session(hash_token(token), soon)

        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            settings.session_cookie_name, response.headers.get("set-cookie", "")
        )

    def test_fresh_session_does_not_reissue_the_cookie(self) -> None:
        self.setup_and_login()
        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("set-cookie", {k.lower() for k in response.headers.keys()})
