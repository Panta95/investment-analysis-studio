"""Profili gestiti: persone senza login di cui l'utente principale cura i dati.

I confini da tenere: i dati del profilo restano suoi e non si mescolano con
quelli di chi lo gestisce; nessuno accede come profilo; solo il suo gestore
lavora per lui; i permessi li decide sempre chi ha fatto login.
"""

from __future__ import annotations

import unittest

from _api_support import ApiTestCase
from app.db.users import get_user_by_id


class ManagedProfileTests(ApiTestCase):
    def _create_profile(self, name: str = "Mario Rossi") -> dict:
        response = self.client.post("/api/profiles", json={"display_name": name})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _act_as(self, profile_id: str | None):
        return self.client.post("/api/auth/acting", json={"user_id": profile_id})

    def _account_names(self) -> list[str]:
        response = self.client.get("/api/accounts")
        self.assertEqual(response.status_code, 200, response.text)
        return [a["name"] for a in response.json()["results"]]

    def test_profile_data_stay_separate_from_the_manager(self) -> None:
        self.setup_and_login()
        self.client.post("/api/accounts", json={"name": "Mio conto"})
        profile = self._create_profile()

        acting = self._act_as(profile["id"])
        self.assertEqual(acting.status_code, 200, acting.text)
        self.assertEqual(acting.json()["acting_as"]["id"], profile["id"])
        self.assertEqual(acting.json()["user"]["username"], "tester")
        self.assertEqual(self._account_names(), [])

        created = self.client.post(
            "/api/accounts", json={"name": "Conto di Mario", "opening_balance": 50000}
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.headers["X-Authenticated-User"], profile["id"])
        self.assertEqual(self._account_names(), ["Conto di Mario"])

        self.assertEqual(self._act_as(None).status_code, 200)
        self.assertEqual(self._account_names(), ["Mio conto"])

    def test_session_reports_profiles_and_who_is_acting(self) -> None:
        self.setup_and_login()
        profile = self._create_profile("Lucia")
        session = self.client.get("/api/auth/session").json()
        self.assertIsNone(session["acting_as"])
        self.assertEqual(
            [p["display_name"] for p in session["managed_profiles"]], ["Lucia"]
        )
        self._act_as(profile["id"])
        session = self.client.get("/api/auth/session").json()
        self.assertEqual(session["acting_as"]["display_name"], "Lucia")
        self.assertEqual(session["user"]["role"], "admin")

    def test_a_profile_cannot_log_in(self) -> None:
        self.setup_and_login()
        profile = self._create_profile()
        for password in ("!", "", "password-sicura"):
            response = self.client.post(
                "/api/auth/login",
                json={"username": profile["username"], "password": password or "x"},
            )
            self.assertEqual(response.status_code, 401, response.text)

    def test_profiles_are_not_login_users(self) -> None:
        self.setup_and_login()
        profile = self._create_profile()
        users = self.client.get("/api/users").json()["results"]
        self.assertNotIn(profile["id"], [u["id"] for u in users])
        # Dalla pagina Utenti non si puo' dare una password a un profilo.
        response = self.client.patch(
            f"/api/users/{profile['id']}", json={"password": "una-password-qualsiasi"}
        )
        self.assertEqual(response.status_code, 404)

    def test_admin_powers_follow_the_session_user(self) -> None:
        self.setup_and_login()
        profile = self._create_profile()
        self._act_as(profile["id"])
        # Lavorando per Mario si resta l'utente principale.
        self.assertEqual(self.client.get("/api/users").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").json()["username"], "tester")
        changed = self.client.post(
            "/api/auth/password",
            json={
                "current_password": "password-sicura",
                "new_password": "password-nuova",
            },
        )
        self.assertEqual(changed.status_code, 204, changed.text)
        self.client.post("/api/auth/logout")
        login = self.client.post(
            "/api/auth/login",
            json={"username": "tester", "password": "password-nuova"},
        )
        self.assertEqual(login.status_code, 200, login.text)

    def test_only_the_manager_acts_for_a_profile(self) -> None:
        self.setup_and_login()
        profile = self._create_profile()
        self.client.post(
            "/api/users",
            json={"username": "socio", "password": "password-socio"},
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "socio", "password": "password-socio"},
        )
        self.assertEqual(self._act_as(profile["id"]).status_code, 403)
        self.assertEqual(self.client.get("/api/profiles").status_code, 403)

    def test_unknown_profile_is_not_found(self) -> None:
        self.setup_and_login()
        self.assertEqual(self._act_as("non-esiste").status_code, 404)

    def test_rename_and_delete_take_the_data_away(self) -> None:
        self.setup_and_login()
        profile = self._create_profile()
        renamed = self.client.patch(
            f"/api/profiles/{profile['id']}", json={"display_name": "Mario R."}
        )
        self.assertEqual(renamed.json()["display_name"], "Mario R.")

        self._act_as(profile["id"])
        self.client.post("/api/accounts", json={"name": "Conto di Mario"})
        deleted = self.client.delete(f"/api/profiles/{profile['id']}")
        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertIsNone(get_user_by_id(profile["id"]))

        # La sessione che lavorava per lui torna al suo titolare.
        session = self.client.get("/api/auth/session").json()
        self.assertIsNone(session["acting_as"])
        self.assertEqual(session["managed_profiles"], [])
        self.assertEqual(self._account_names(), [])

    def test_name_is_required(self) -> None:
        self.setup_and_login()
        response = self.client.post("/api/profiles", json={"display_name": "   "})
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
