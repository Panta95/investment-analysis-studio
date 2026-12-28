"""Confine HTTP delle sessioni: visibili, revocabili, mai spendibili.

L'elenco non deve esporre nulla che apra una sessione (l'id e' un'impronta
troncata dell'hash); "esci dalle altre" deve risparmiare quella corrente; la
revoca admin chiude le sessioni di un altro utente senza toccarne lo stato.
"""

from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from _api_support import ApiTestCase
from app.main import app


class SessionApiTests(ApiTestCase):
    def _second_login(self, username: str = "tester") -> None:
        response = self.client.post(
            "/api/auth/login",
            json={"username": username, "password": "password-sicura"},
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_sessions_are_listed_with_the_current_one_marked(self) -> None:
        self.setup_and_login()
        self._second_login()  # il cookie del client ora e' la seconda sessione

        response = self.client.get("/api/auth/sessions")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["total"], 2)
        current = [item for item in payload["results"] if item["current"]]
        self.assertEqual(len(current), 1)
        # L'impronta e' troncata: riconoscibile fra le righe, inutile a chiunque.
        for item in payload["results"]:
            self.assertEqual(len(item["id"]), 12)

    def test_logout_others_keeps_only_this_session(self) -> None:
        self.setup_and_login()
        self._second_login()

        response = self.client.post("/api/auth/sessions/logout-others")
        self.assertEqual(response.status_code, 204)

        payload = self.client.get("/api/auth/sessions").json()
        self.assertEqual(payload["total"], 1)
        self.assertTrue(payload["results"][0]["current"])
        # E la sessione corrente funziona ancora.
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)

    def test_sessions_show_browser_and_system(self) -> None:
        self.setup_and_login()
        response = self.client.post(
            "/api/auth/login",
            json={"username": "tester", "password": "password-sicura"},
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0)"
                " Gecko/20100101 Firefox/132.0"
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = self.client.get("/api/auth/sessions").json()
        current = next(item for item in payload["results"] if item["current"])
        self.assertEqual(current["device"], "Firefox su Windows")

    def test_close_one_other_session(self) -> None:
        self.setup_and_login()
        other = TestClient(app, raise_server_exceptions=False)
        try:
            response = other.post(
                "/api/auth/login",
                json={"username": "tester", "password": "password-sicura"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            sessions = self.client.get("/api/auth/sessions").json()["results"]
            self.assertEqual(len(sessions), 2)
            current = next(item for item in sessions if item["current"])
            elsewhere = next(item for item in sessions if not item["current"])

            # La corrente non si chiude da qui: c'e' Esci.
            refused = self.client.delete(f"/api/auth/sessions/{current['id']}")
            self.assertEqual(refused.status_code, 400, refused.text)

            response = self.client.delete(f"/api/auth/sessions/{elsewhere['id']}")
            self.assertEqual(response.status_code, 204, response.text)
            self.assertEqual(other.get("/api/auth/me").status_code, 401)
            self.assertEqual(self.client.get("/api/auth/me").status_code, 200)

            # Ormai chiusa: non c'e' piu' niente da chiudere.
            again = self.client.delete(f"/api/auth/sessions/{elsewhere['id']}")
            self.assertEqual(again.status_code, 404, again.text)
        finally:
            other.close()

    def test_sessions_of_others_cannot_be_closed(self) -> None:
        self.setup_and_login()
        created = self.client.post(
            "/api/users",
            json={"username": "ospite", "password": "password-ospite"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        guest = TestClient(app, raise_server_exceptions=False)
        try:
            guest.post(
                "/api/auth/login",
                json={"username": "ospite", "password": "password-ospite"},
            )
            guest_session = guest.get("/api/auth/sessions").json()["results"][0]
            response = self.client.delete(f"/api/auth/sessions/{guest_session['id']}")
            self.assertEqual(response.status_code, 404, response.text)
            self.assertEqual(guest.get("/api/auth/me").status_code, 200)
        finally:
            guest.close()

    def test_everyone_renames_themselves(self) -> None:
        self.setup_and_login()
        response = self.client.patch("/api/auth/me", json={"display_name": "  Mario  "})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["display_name"], "Mario")
        cleared = self.client.patch("/api/auth/me", json={"display_name": " "})
        self.assertIsNone(cleared.json()["display_name"])

    def test_users_list_shows_last_use_and_open_sessions(self) -> None:
        self.setup_and_login()
        self._second_login()
        created = self.client.post(
            "/api/users",
            json={"username": "ospite", "password": "password-ospite"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        rows = {
            row["username"]: row
            for row in self.client.get("/api/users").json()["results"]
        }
        self.assertEqual(rows["tester"]["session_count"], 2)
        self.assertIsNotNone(rows["tester"]["last_used_at"])
        self.assertEqual(rows["ospite"]["session_count"], 0)
        self.assertIsNone(rows["ospite"]["last_used_at"])

    def test_managed_profiles_overview(self) -> None:
        self.setup_and_login()
        profile = self.client.post(
            "/api/profiles", json={"display_name": "Mario Rossi"}
        )
        self.assertEqual(profile.status_code, 200, profile.text)
        profile_id = profile.json()["id"]
        self.client.post("/api/auth/acting", json={"user_id": profile_id})
        account = self.client.post(
            "/api/accounts", json={"name": "Conto di Mario", "opening_balance": 1500}
        )
        self.assertEqual(account.status_code, 200, account.text)
        self.client.post("/api/auth/acting", json={"user_id": None})

        response = self.client.get("/api/profiles/overview")
        self.assertEqual(response.status_code, 200, response.text)
        [item] = response.json()["results"]
        self.assertEqual(item["profile"]["display_name"], "Mario Rossi")
        self.assertEqual(item["account_count"], 1)
        self.assertEqual(item["portfolio_count"], 0)
        self.assertAlmostEqual(item["total_wealth"], 1500)
        self.assertEqual(item["state_count"], 0)

    def test_admin_revokes_another_users_sessions(self) -> None:
        self.setup_and_login()
        created = self.client.post(
            "/api/users",
            json={"username": "ospite", "password": "password-ospite"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        guest_id = str(created.json()["id"])

        # L'ospite si collega da un altro "dispositivo" (un client separato).
        guest = TestClient(app, raise_server_exceptions=False)
        try:
            response = guest.post(
                "/api/auth/login",
                json={"username": "ospite", "password": "password-ospite"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(guest.get("/api/auth/me").status_code, 200)

            response = self.client.delete(f"/api/users/{guest_id}/sessions")
            self.assertEqual(response.status_code, 204)

            # La sessione dell'ospite e' morta; il suo utente resta attivo.
            self.assertEqual(guest.get("/api/auth/me").status_code, 401)
            again = guest.post(
                "/api/auth/login",
                json={"username": "ospite", "password": "password-ospite"},
            )
            self.assertEqual(again.status_code, 200, again.text)
        finally:
            guest.close()

    def test_members_cannot_revoke_sessions(self) -> None:
        self.setup_and_login()
        response = self.client.post(
            "/api/users",
            json={"username": "ospite", "password": "password-ospite"},
        )
        admin_id = None
        for item in self.client.get("/api/users").json()["results"]:
            if item["role"] == "admin":
                admin_id = item["id"]
        self.assertEqual(response.status_code, 200, response.text)
        self.client.post("/api/auth/logout")
        response = self.client.post(
            "/api/auth/login",
            json={"username": "ospite", "password": "password-ospite"},
        )
        self.assertEqual(response.status_code, 200)

        response = self.client.delete(f"/api/users/{admin_id}/sessions")
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
