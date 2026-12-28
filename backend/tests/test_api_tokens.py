"""Token personali per l'assistente: aree, pausa, profili gestiti, backup e registro.

Un token vale per le aree scelte (in lettura o scrittura), solo mentre
e' aperto (ogni token ha la sua apertura), e sui dati di un solo proprietario: l'autore
o un suo profilo gestito. Le chiavi degli exchange e le rotte di sessione,
utenti e amministrazione non passano mai dal token. La prima scrittura del
giorno fa un backup; scritture, backup e rifiuti finiscono nel registro.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from unittest import mock

from fastapi.testclient import TestClient

from app.db.connection import get_connection
from app.main import app
from app.services import api_tokens
from app.services.backups import BackupService
from test_crypto import CryptoApiCase

ALL_WRITE = {
    "patrimonio": "write",
    "import": "write",
    "strumenti": "write",
    "analisi": "write",
    "fisco": "read",
    "cripto": "write",
}


class ApiTokenCase(CryptoApiCase):
    #: L'apertura data ai token creati da create_token; None: nascono in pausa.
    open_new: str | None = None

    def setUp(self) -> None:
        super().setUp()
        self.enable()
        # Il client del token non ha cookie: e' un altro processo, come curl.
        self.bot = TestClient(app, raise_server_exceptions=False)
        self.addCleanup(self.bot.close)

    def create_token(
        self, name: str = "Claude", days: int = 30, areas=None, **fields
    ) -> dict:
        payload = {"name": name, "days": days, "areas": areas or ALL_WRITE, **fields}
        created = self.post("/auth/tokens", payload)
        if self.open_new:
            self.open_token(created["item"]["id"], self.open_new)
        return created

    def open_token(self, token_id: str, choice: str | None, client=None) -> dict:
        response = (client or self.client).put(
            f"/api/auth/tokens/{token_id}/access", json={"open_for": choice}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def open_access(self, choice: str = "1h") -> dict:
        """Apre i token attivi dell'utente e quelli che create_token fara' dopo."""
        self.open_new = choice
        for row in self.get("/auth/tokens")["results"]:
            if row["state"] == "active":
                self.open_token(row["id"], choice)
        return self.get("/auth/tokens")["access"]

    def as_token(self, token: str, method: str, path: str, **kwargs):
        return self.bot.request(
            method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs
        )

    def activity(self) -> list[dict]:
        return self.get("/auth/tokens")["activity"]


class TokenBasicsTests(ApiTokenCase):
    def test_the_token_is_shown_once_and_only_its_hash_is_stored(self) -> None:
        created = self.create_token()
        token = created["token"]
        self.assertTrue(token.startswith(api_tokens.TOKEN_PREFIX))
        self.assertEqual(created["item"]["state"], "active")
        self.assertEqual(created["item"]["areas"], ALL_WRITE)
        self.assertEqual(created["item"]["subject_user_id"], self.admin_id)

        listed = self.get("/auth/tokens")
        self.assertEqual(listed["total"], 1)
        self.assertNotIn(token, str(listed))
        with get_connection() as connection:
            stored = connection.execute("SELECT token_hash FROM api_tokens").fetchone()
        self.assertNotEqual(stored["token_hash"], token)

    def test_the_token_reads_and_writes_its_areas(self) -> None:
        token = self.create_token()["token"]
        self.open_access()

        accounts = self.as_token(token, "GET", "/api/accounts")
        self.assertEqual(accounts.status_code, 200, accounts.text)
        self.assertEqual(accounts.headers["X-Authenticated-User"], self.admin_id)
        created = self.as_token(token, "POST", "/api/accounts", json={"name": "Conto"})
        self.assertEqual(created.status_code, 200, created.text)
        venue = self.as_token(
            token, "POST", "/api/crypto/venues", json={"name": "Ledger"}
        )
        self.assertEqual(venue.status_code, 200, venue.text)

        names = [row["name"] for row in self.get("/accounts")["results"]]
        self.assertIn("Conto", names)

    def test_session_routes_users_and_administration_never_open(self) -> None:
        token = self.create_token(admin_rights=True)["token"]
        self.open_access()
        for method, path in (
            ("GET", "/api/auth/me"),
            ("GET", "/api/auth/session"),
            ("GET", "/api/users"),
            ("GET", "/api/profiles"),
            ("GET", "/api/auth/tokens"),
            ("POST", "/api/auth/tokens"),
            ("PUT", "/api/auth/tokens/x/access"),
            ("POST", "/api/auth/tokens/pause"),
            ("GET", "/api/admin/backups"),
            ("POST", "/api/auth/acting"),
        ):
            response = self.as_token(token, method, path, json={"open_for": "always"})
            if path == "/api/auth/session":
                # Senza sessione del browser risponde «nessun utente»: il token
                # non conta, e non ne esce niente.
                self.assertIsNone(response.json().get("user"))
                continue
            self.assertEqual(response.status_code, 403, f"{method} {path}")
            self.assertIn("browser", response.json()["detail"])
        self.assertEqual(self.open_access()["state"], "timed")

    def test_exchange_keys_never_go_through_the_token(self) -> None:
        token = self.create_token()["token"]
        self.open_access()
        venue = self.post("/crypto/venues", {"name": "Manuale"})
        key = {"api_key": "k", "api_secret": "s"}

        replaced = self.as_token(
            token, "PUT", f"/api/crypto/venues/{venue['id']}/credentials", json=key
        )
        self.assertEqual(replaced.status_code, 403, replaced.text)
        connected = self.as_token(
            token,
            "POST",
            "/api/crypto/venues",
            json={
                "name": "Bybit",
                "kind": "exchange",
                "exchange": "bybit_eu",
                "credentials": key,
            },
        )
        self.assertEqual(connected.status_code, 403, connected.text)
        self.assertIn("browser", connected.json()["detail"])

    def test_revoked_and_expired_tokens_stop_working(self) -> None:
        self.open_access()
        revoked = self.create_token("revocato")
        response = self.client.delete(f"/api/auth/tokens/{revoked['item']['id']}")
        self.assertEqual(response.status_code, 204)
        refused = self.as_token(revoked["token"], "GET", "/api/crypto/overview")
        self.assertEqual(refused.status_code, 401)
        self.assertIn("revocato", refused.json()["detail"])

        expired = self.create_token("scaduto", days=7)
        past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
        with get_connection() as connection:
            connection.execute(
                "UPDATE api_tokens SET expires_at = ? WHERE id = ?",
                (past, expired["item"]["id"]),
            )
        refused = self.as_token(expired["token"], "GET", "/api/crypto/overview")
        self.assertEqual(refused.status_code, 401)

        states = {
            row["name"]: row["state"] for row in self.get("/auth/tokens")["results"]
        }
        self.assertEqual(states, {"revocato": "revoked", "scaduto": "expired"})
        reasons = [row["reason"] for row in self.activity()]
        self.assertEqual(reasons, ["token scaduto", "token revocato"])

    def test_unknown_or_malformed_tokens_are_refused(self) -> None:
        for token in ("ait_inventato", "qualcosa", "ait_"):
            response = self.as_token(token, "GET", "/api/crypto/overview")
            self.assertEqual(response.status_code, 401, token)

    def test_the_crypto_section_switch_still_applies(self) -> None:
        token = self.create_token()["token"]
        self.open_access()
        self.enable(on=False)
        response = self.as_token(token, "GET", "/api/crypto/overview")
        self.assertEqual(response.status_code, 403)


class AccessSwitchTests(ApiTokenCase):
    def test_access_starts_paused_and_a_paused_token_is_refused_and_logged(
        self,
    ) -> None:
        self.assertEqual(
            self.get("/auth/session")["assistant_access"],
            {"state": "paused", "open_until": None},
        )
        created = self.create_token()
        response = self.as_token(created["token"], "GET", "/api/accounts")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error_code"], "api_access_paused")

        listed = self.get("/auth/tokens")
        self.assertIsNone(listed["results"][0]["last_used_at"])
        refusal = listed["activity"][0]
        self.assertEqual(
            (refusal["kind"], refusal["method"], refusal["status"], refusal["reason"]),
            ("refused", "GET", 403, "token in pausa"),
        )

    def test_open_for_a_while_then_pause_again(self) -> None:
        created = self.create_token()
        token, token_id = created["token"], created["item"]["id"]
        self.assertEqual(created["item"]["access"]["state"], "paused")
        timed = self.open_token(token_id, "4h")
        self.assertEqual(timed["state"], "timed")
        until = datetime.fromisoformat(timed["open_until"])
        self.assertAlmostEqual(
            (until - datetime.now(UTC)).total_seconds(), 4 * 3600, delta=60
        )
        self.assertEqual(self.as_token(token, "GET", "/api/accounts").status_code, 200)
        self.assertEqual(self.get("/auth/session")["assistant_access"], timed)

        self.assertEqual(self.open_token(token_id, None)["state"], "paused")
        self.assertEqual(self.as_token(token, "GET", "/api/accounts").status_code, 403)

    def test_each_token_opens_on_its_own(self) -> None:
        first = self.create_token("uno")
        second = self.create_token("due")
        self.open_token(first["item"]["id"], "2h")
        self.assertEqual(
            self.as_token(first["token"], "GET", "/api/accounts").status_code, 200
        )
        self.assertEqual(
            self.as_token(second["token"], "GET", "/api/accounts").status_code, 403
        )
        listed = {
            row["name"]: row["access"] for row in self.get("/auth/tokens")["results"]
        }
        self.assertEqual(listed["uno"]["state"], "timed")
        self.assertEqual(listed["due"]["state"], "paused")

        # Il riassunto: senza scadenza se un token lo e', se no l'ultima chiusura.
        self.open_token(second["item"]["id"], "4h")
        summary = self.get("/auth/tokens")["access"]
        self.assertEqual(
            summary["open_until"],
            self.get("/auth/tokens")["results"][0]["access"]["open_until"],
        )
        self.open_token(first["item"]["id"], "always")
        self.assertEqual(
            self.get("/auth/session")["assistant_access"],
            {"state": "open", "open_until": None},
        )

    def test_pause_everything_at_once(self) -> None:
        first = self.create_token("uno")
        second = self.create_token("due")
        self.open_token(first["item"]["id"], "always")
        self.open_token(second["item"]["id"], "1h")
        response = self.client.post("/api/auth/tokens/pause")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"state": "paused", "open_until": None})
        for created in (first, second):
            refused = self.as_token(created["token"], "GET", "/api/accounts")
            self.assertEqual(refused.status_code, 403)

    def test_a_revoked_or_unknown_token_does_not_open(self) -> None:
        created = self.create_token()
        self.client.delete(f"/api/auth/tokens/{created['item']['id']}")
        response = self.client.put(
            f"/api/auth/tokens/{created['item']['id']}/access", json={"open_for": "1h"}
        )
        self.assertEqual(response.status_code, 409)
        response = self.client.put(
            "/api/auth/tokens/inventato/access", json={"open_for": "1h"}
        )
        self.assertEqual(response.status_code, 404)

    def test_an_expired_token_does_not_open(self) -> None:
        created = self.create_token()
        past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
        with get_connection() as connection:
            connection.execute(
                "UPDATE api_tokens SET expires_at = ? WHERE id = ?",
                (past, created["item"]["id"]),
            )
        response = self.client.put(
            f"/api/auth/tokens/{created['item']['id']}/access", json={"open_for": "1h"}
        )
        self.assertEqual(response.status_code, 409)
        # Mettere in pausa resta permesso.
        self.open_token(created["item"]["id"], None)

    def test_a_timed_opening_closes_by_itself(self) -> None:
        created = self.create_token()
        self.open_token(created["item"]["id"], "1h")
        past = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        with get_connection() as connection:
            connection.execute(
                "UPDATE api_tokens SET open_until = ? WHERE id = ?",
                (past, created["item"]["id"]),
            )
        self.assertEqual(
            self.get("/auth/session")["assistant_access"]["state"], "paused"
        )
        refused = self.as_token(created["token"], "GET", "/api/accounts")
        self.assertEqual(refused.status_code, 403)

    def test_the_choices_are_one_two_four_hours_or_without_end(self) -> None:
        token_id = self.create_token()["item"]["id"]
        self.assertEqual(
            self.open_token(token_id, "always"), {"state": "open", "open_until": None}
        )
        until = datetime.fromisoformat(self.open_token(token_id, "2h")["open_until"])
        self.assertAlmostEqual(
            (until - datetime.now(UTC)).total_seconds(), 2 * 3600, delta=60
        )
        for choice in ("midnight", "7d", "2y"):
            response = self.client.put(
                f"/api/auth/tokens/{token_id}/access", json={"open_for": choice}
            )
            self.assertEqual(response.status_code, 422, choice)


class AreaTests(ApiTokenCase):
    open_new = "1h"

    def test_a_closed_area_is_refused_and_logged(self) -> None:
        token = self.create_token(areas={"analisi": "write"})["token"]
        response = self.as_token(token, "GET", "/api/accounts")
        self.assertEqual(response.status_code, 403)
        self.assertIn("Patrimonio", response.json()["detail"])
        refusal = self.activity()[0]
        self.assertEqual(
            (refusal["area"], refusal["reason"]), ("patrimonio", "Patrimonio chiusa")
        )

    def test_a_read_only_area_reads_and_computes_but_does_not_write(self) -> None:
        token = self.create_token(areas={"fisco": "read", "analisi": "read"})["token"]
        self.assertEqual(
            self.as_token(token, "GET", "/api/tax-wallets").status_code, 200
        )
        refused = self.as_token(token, "POST", "/api/tax-wallets", json={})
        self.assertEqual(refused.status_code, 403)
        self.assertIn("sola lettura", refused.json()["detail"])
        # Un POST che calcola senza salvare e' una lettura: passa il token e
        # arriva alla validazione della richiesta.
        computed = self.as_token(token, "POST", "/api/analysis/compare", json={})
        self.assertEqual(computed.status_code, 422, computed.text)

    def test_deleting_needs_its_own_permission(self) -> None:
        account = self.post("/accounts", {"name": "Da togliere"})
        plain = self.create_token("senza")["token"]
        refused = self.as_token(plain, "DELETE", f"/api/accounts/{account['id']}")
        self.assertEqual(refused.status_code, 403)
        self.assertIn("cancellare", refused.json()["detail"])
        self.assertEqual(self.activity()[0]["reason"], "cancellazione non permessa")

        allowed = self.create_token("con", can_delete=True)["token"]
        deleted = self.as_token(allowed, "DELETE", f"/api/accounts/{account['id']}")
        self.assertLess(deleted.status_code, 300, deleted.text)

    def test_discarding_an_import_draft_is_not_a_deletion(self) -> None:
        token = self.create_token(areas={"import": "write"})["token"]
        response = self.as_token(token, "DELETE", "/api/imports/inesistente")
        self.assertEqual(response.status_code, 404, response.text)

    def test_administrator_rights_only_when_asked(self) -> None:
        plain = self.create_token("normale")["token"]
        refused = self.as_token(plain, "POST", "/api/cards/conflict-check", json={})
        self.assertEqual(refused.status_code, 403)
        admin = self.create_token("admin", admin_rights=True)["token"]
        allowed = self.as_token(admin, "POST", "/api/cards/conflict-check", json={})
        self.assertEqual(allowed.status_code, 200, allowed.text)


class DiagnosticsAreaTests(ApiTokenCase):
    """La diagnostica si legge con un token: in lettura, con i permessi da admin."""

    def test_the_assistant_reads_the_diagnostics(self) -> None:
        self.open_access()
        token = self.create_token(areas={"diagnostica": "read"}, admin_rights=True)[
            "token"
        ]
        for path in (
            "/api/admin/diagnostics/status",
            "/api/admin/diagnostics/issues",
            "/api/admin/diagnostics/events?level=WARNING",
            "/api/admin/diagnostics/export",
        ):
            response = self.as_token(token, "GET", path)
            self.assertEqual(response.status_code, 200, f"{path}: {response.text}")
        debug = self.as_token(
            token, "POST", "/api/admin/diagnostics/debug", json={"action": "start"}
        )
        self.assertEqual(debug.status_code, 403)
        other = self.as_token(token, "GET", "/api/accounts")
        self.assertEqual(other.status_code, 403)

    def test_only_read_and_only_with_administrator_rights(self) -> None:
        for fields in (
            {"areas": {"diagnostica": "write"}, "admin_rights": True},
            {"areas": {"diagnostica": "read"}},
        ):
            response = self.client.post(
                "/api/auth/tokens", json={"name": "x", **fields}
            )
            self.assertEqual(response.status_code, 400, fields)

    def test_without_the_area_the_diagnostics_stay_closed(self) -> None:
        self.open_access()
        token = self.create_token(admin_rights=True)["token"]
        response = self.as_token(token, "GET", "/api/admin/diagnostics/issues")
        self.assertEqual(response.status_code, 403)


class ManagedProfileTests(ApiTokenCase):
    open_new = "1h"

    def setUp(self) -> None:
        super().setUp()
        self.profile = self.post("/profiles", {"display_name": "Assistente"})

    def test_a_token_on_a_managed_profile_works_on_its_data(self) -> None:
        token = self.create_token(
            areas={"patrimonio": "write"}, subject_user_id=self.profile["id"]
        )["token"]
        created = self.as_token(token, "POST", "/api/accounts", json={"name": "Prova"})
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.headers["X-Authenticated-User"], self.profile["id"])

        mine = [row["name"] for row in self.get("/accounts")["results"]]
        self.assertNotIn("Prova", mine)
        self.post("/auth/acting", {"user_id": self.profile["id"]})
        theirs = [row["name"] for row in self.get("/accounts")["results"]]
        self.assertIn("Prova", theirs)

    def test_on_a_managed_profile_the_token_is_never_administrator(self) -> None:
        response = self.client.post(
            "/api/auth/tokens",
            json={
                "name": "x",
                "areas": {"strumenti": "write"},
                "subject_user_id": self.profile["id"],
                "admin_rights": True,
            },
        )
        self.assertEqual(response.status_code, 400)
        token = self.create_token(
            areas={"strumenti": "write"}, subject_user_id=self.profile["id"]
        )["token"]
        refused = self.as_token(token, "POST", "/api/cards/conflict-check", json={})
        self.assertEqual(refused.status_code, 403)

    def test_crypto_area_needs_the_section_on_the_subject(self) -> None:
        response = self.client.post(
            "/api/auth/tokens",
            json={
                "name": "x",
                "areas": {"cripto": "write"},
                "subject_user_id": self.profile["id"],
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Cripto", response.json()["detail"])

    def test_only_own_profiles_and_a_disabled_profile_stops_the_token(self) -> None:
        response = self.client.post(
            "/api/auth/tokens",
            json={
                "name": "x",
                "areas": {"patrimonio": "read"},
                "subject_user_id": "altro",
            },
        )
        self.assertEqual(response.status_code, 400)

        token = self.create_token(
            areas={"patrimonio": "read"}, subject_user_id=self.profile["id"]
        )["token"]
        with get_connection() as connection:
            connection.execute(
                "UPDATE users SET is_active = 0 WHERE id = ?", (self.profile["id"],)
            )
        refused = self.as_token(token, "GET", "/api/accounts")
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(self.activity()[0]["reason"], "profilo non disponibile")


class BackupAndLogTests(ApiTokenCase):
    open_new = "1h"

    def test_first_write_of_the_day_makes_one_backup_and_writes_are_logged(
        self,
    ) -> None:
        first = self.create_token("uno")["token"]
        second = self.create_token("due")["token"]
        before = len(BackupService().list())

        self.as_token(first, "GET", "/api/crypto/overview")
        self.as_token(first, "POST", "/api/analysis/compare", json={})
        self.assertEqual(len(BackupService().list()), before)

        for token, name in ((first, "Uno"), (second, "Due")):
            response = self.as_token(
                token, "POST", "/api/crypto/venues", json={"name": name}
            )
            self.assertEqual(response.status_code, 200, response.text)
        # Il backup del giorno vale per l'utente, non per il token.
        self.assertEqual(len(BackupService().list()), before + 1)

        activity = self.activity()
        self.assertEqual(
            [
                (row["kind"], row["token_name"], row["area"], row["status"])
                for row in activity
            ],
            [
                ("write", "due", "cripto", 200),
                ("write", "uno", "cripto", 200),
                ("backup", "uno", None, 200),
            ],
        )
        self.assertEqual(activity[0]["path"], "/api/crypto/venues")

    def test_a_failed_backup_blocks_the_write(self) -> None:
        token = self.create_token()["token"]
        with mock.patch.object(
            BackupService, "create", side_effect=api_tokens.ServiceError("disco pieno")
        ):
            response = self.as_token(
                token, "POST", "/api/crypto/venues", json={"name": "Mai"}
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("backup", response.json()["detail"])
        names = [venue["name"] for venue in self.get("/crypto/venues")["results"]]
        self.assertNotIn("Mai", names)
        self.assertEqual(self.activity()[0]["kind"], "backup")
        self.assertEqual(self.activity()[0]["status"], 500)


class CreationTests(ApiTokenCase):
    def test_another_user_needs_the_switch_to_create_tokens(self) -> None:
        self.switch_to_new_user(crypto_enabled=True)
        response = self.client.post(
            "/api/auth/tokens", json={"name": "x", "areas": {"patrimonio": "read"}}
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post("/api/auth/tokens/pause")
        self.assertEqual(response.status_code, 403)
        self.assertIsNone(self.get("/auth/session")["assistant_access"])

    def test_the_crypto_section_is_needed_only_for_the_crypto_area(self) -> None:
        self.enable(on=False)
        response = self.client.post(
            "/api/auth/tokens", json={"name": "x", "areas": {"cripto": "write"}}
        )
        self.assertEqual(response.status_code, 400)
        self.create_token(areas={"patrimonio": "write"})

    def test_at_least_one_area_durations_and_active_limit(self) -> None:
        for areas in ({}, {"patrimonio": None}):
            response = self.client.post(
                "/api/auth/tokens", json={"name": "x", "areas": areas}
            )
            self.assertEqual(response.status_code, 400)
        response = self.client.post(
            "/api/auth/tokens", json={"name": "x", "areas": {"pensioni": "read"}}
        )
        self.assertEqual(response.status_code, 422)
        response = self.client.post(
            "/api/auth/tokens",
            json={"name": "x", "days": 365, "areas": {"patrimonio": "read"}},
        )
        self.assertEqual(response.status_code, 422)
        for index in range(api_tokens.MAX_ACTIVE):
            self.create_token(f"t{index}")
        response = self.client.post(
            "/api/auth/tokens",
            json={"name": "oltre", "days": 7, "areas": {"patrimonio": "read"}},
        )
        self.assertEqual(response.status_code, 409)


class OtherUsersTests(ApiTokenCase):
    """Gli utenti secondari con l'interruttore acceso creano token per i propri dati."""

    def member(self, **fields) -> tuple[TestClient, str]:
        created = self.post(
            "/users", {"username": "laura", "password": "password-laura", **fields}
        )
        client = TestClient(app, raise_server_exceptions=False)
        self.addCleanup(client.close)
        response = client.post(
            "/api/auth/login",
            json={"username": "laura", "password": "password-laura"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return client, created["id"]

    def switch(self, user_id: str, on: bool) -> None:
        response = self.client.patch(
            f"/api/users/{user_id}", json={"api_tokens_enabled": on}
        )
        self.assertEqual(response.status_code, 200, response.text)

    def member_token(self, client: TestClient, **fields) -> dict:
        payload = {"name": "Claude", "areas": {"patrimonio": "write"}, **fields}
        response = client.post("/api/auth/tokens", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_with_the_switch_on_a_user_works_on_their_own_data(self) -> None:
        laura, laura_id = self.member()
        self.switch(laura_id, True)
        session = laura.get("/api/auth/session").json()
        self.assertTrue(session["user"]["api_tokens_enabled"])
        self.assertEqual(session["assistant_access"]["state"], "paused")
        listed = laura.get("/api/auth/tokens").json()
        self.assertEqual(listed["allows"], {"admin_rights": False, "can_delete": False})

        created = self.member_token(laura)
        token = created["token"]
        self.open_token(created["item"]["id"], "1h", laura)
        created = self.as_token(token, "POST", "/api/accounts", json={"name": "Suo"})
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.headers["X-Authenticated-User"], laura_id)
        names = [row["name"] for row in laura.get("/api/accounts").json()["results"]]
        self.assertIn("Suo", names)
        mine = [row["name"] for row in self.get("/accounts")["results"]]
        self.assertNotIn("Suo", mine)
        # L'accesso dell'amministratore non apre quello di Laura, ne' viceversa.
        self.assertEqual(
            self.get("/auth/session")["assistant_access"]["state"], "paused"
        )

    def test_no_administrator_rights_and_deleting_only_with_the_permission(
        self,
    ) -> None:
        laura, laura_id = self.member()
        self.switch(laura_id, True)
        for fields in (
            {"admin_rights": True},
            {"can_delete": True},
            {"subject_user_id": self.admin_id},
        ):
            response = laura.post(
                "/api/auth/tokens",
                json={"name": "x", "areas": {"patrimonio": "read"}, **fields},
            )
            self.assertEqual(response.status_code, 400, fields)
        self.client.patch(f"/api/users/{laura_id}", json={"can_delete": True})
        created = self.member_token(laura, can_delete=True)
        self.assertTrue(created["item"]["can_delete"])
        self.assertEqual(
            laura.get("/api/auth/tokens").json()["allows"]["can_delete"], True
        )

    def test_the_administrator_sees_pauses_and_revokes_but_never_paths(self) -> None:
        laura, laura_id = self.member()
        self.switch(laura_id, True)
        token = self.member_token(laura)
        self.open_token(token["item"]["id"], "always", laura)
        self.as_token(token["token"], "POST", "/api/accounts", json={"name": "Suo"})

        overview = self.get("/assistant-access/users")
        row = next(r for r in overview["results"] if r["user_id"] == laura_id)
        self.assertTrue(row["enabled"])
        self.assertEqual(row["access"]["state"], "open")
        self.assertEqual([t["name"] for t in row["tokens"]], ["Claude"])
        self.assertTrue(row["activity"])
        self.assertTrue(all(entry["path"] is None for entry in row["activity"]))
        self.assertIn("/api/accounts", str(laura.get("/api/auth/tokens").json()))

        paused = self.post(f"/assistant-access/users/{laura_id}/pause", {})
        self.assertEqual(paused["state"], "paused")
        refused = self.as_token(token["token"], "GET", "/api/accounts")
        self.assertEqual(refused.status_code, 403)
        response = self.client.delete(
            f"/api/assistant-access/users/{laura_id}/tokens/{token['item']['id']}"
        )
        self.assertEqual(response.status_code, 204)
        response = laura.put(
            f"/api/auth/tokens/{token['item']['id']}/access", json={"open_for": "1h"}
        )
        self.assertEqual(response.status_code, 409)
        refused = self.as_token(token["token"], "GET", "/api/accounts")
        self.assertEqual(refused.status_code, 401)
        # Le rotte dell'amministratore non valgono per lui stesso ne' per Laura.
        response = self.client.post(
            f"/api/assistant-access/users/{self.admin_id}/pause"
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(laura.get("/api/assistant-access/users").status_code, 403)

    def test_turning_the_switch_off_revokes_and_pauses(self) -> None:
        laura, laura_id = self.member()
        self.switch(laura_id, True)
        token = self.member_token(laura)
        self.open_token(token["item"]["id"], "always", laura)
        self.switch(laura_id, False)

        refused = self.as_token(token["token"], "GET", "/api/accounts")
        self.assertEqual(refused.status_code, 401)
        self.assertIn("revocato", refused.json()["detail"])
        self.assertEqual(laura.get("/api/auth/tokens").status_code, 403)
        self.switch(laura_id, True)
        listed = laura.get("/api/auth/tokens").json()
        self.assertEqual([t["state"] for t in listed["results"]], ["revoked"])
        self.assertEqual(listed["access"]["state"], "paused")

    def test_a_token_stops_if_the_switch_is_off_even_without_revocation(
        self,
    ) -> None:
        laura, laura_id = self.member()
        self.switch(laura_id, True)
        token = self.member_token(laura)
        self.open_token(token["item"]["id"], "1h", laura)
        with get_connection() as connection:
            connection.execute(
                "UPDATE users SET api_tokens_enabled = 0 WHERE id = ?", (laura_id,)
            )
        refused = self.as_token(token["token"], "GET", "/api/accounts")
        self.assertEqual(refused.status_code, 403)
        self.assertIn("spento", refused.json()["detail"])

    def test_the_administrator_always_creates_tokens(self) -> None:
        response = self.client.patch(
            f"/api/users/{self.admin_id}", json={"api_tokens_enabled": False}
        )
        self.assertEqual(response.status_code, 400)
        self.create_token()


if __name__ == "__main__":
    unittest.main()
