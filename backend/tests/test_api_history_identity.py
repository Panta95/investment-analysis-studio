"""Identità della risposta per scartare letture di una sessione sostituita."""

from _api_support import ApiTestCase


class HistoryIdentityApiTests(ApiTestCase):
    def test_history_header_follows_the_authenticated_session(self):
        self.setup_and_login()
        original = self.client.get("/api/auth/me").json()["id"]
        first = self.client.get("/api/history")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["X-Authenticated-User"], original)
        self.client.post(
            "/api/users", json={"username": "other", "password": "password-other"}
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-other"}
        )
        other = self.client.get("/api/auth/me").json()["id"]
        self.assertNotEqual(other, original)
        self.assertEqual(
            self.client.get("/api/history").headers["X-Authenticated-User"], other
        )
        self.assertEqual(
            self.client.get("/api/accounts").headers["X-Authenticated-User"], other
        )

    def test_anonymous_response_does_not_expose_a_user(self):
        response = self.client.get("/api/history")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("X-Authenticated-User", response.headers)

    def test_replaced_session_cannot_write_from_the_previous_user_interface(self):
        self.setup_and_login()
        original = self.client.get("/api/auth/me").json()["id"]
        self.client.post(
            "/api/users", json={"username": "other", "password": "password-other"}
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-other"}
        )
        response = self.client.post(
            "/api/accounts",
            json={"name": "Da non creare"},
            headers={"X-Expected-User": original},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "session_changed")
        self.assertEqual(self.client.get("/api/accounts").json()["results"], [])
        self.assertEqual(self.client.get("/api/history").json()["revision"], 0)
