"""Contratto HTTP della fase 1, con un gestore di fixture esplicitamente iniettato.

Il gestore qui sotto non e' registrato nell'app e non sostituisce le integrazioni
di dominio delle fasi 2–4. Usa movimenti reali del DB per verificare atomicita'
del coordinatore, senza provider e senza fingere l'esecuzione dei comandi.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from _api_support import ApiTestCase, HistoryApi
from app.api import history as api
from app.db import history as db
from app.db.accounts import (
    delete_movement,
    get_account,
    get_movement,
    insert_account,
    insert_movement,
    update_movement,
)
from app.db.connection import get_connection, transaction
from app.db.users import update_user
from app.main import app
from app.services.errors import ConflictError, NotFoundError
from app.services.history import HistoryService


def movement_row(movement_id):
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM account_movements WHERE id = ?", (movement_id,)
        ).fetchone()
        return dict(row) if row else None


class FixtureMovementHandler:
    @staticmethod
    def images(action, direction):
        before, after = (
            json.loads(action["before_json"]),
            json.loads(action["after_json"]),
        )
        return (after, before) if direction == "undo" else (before, after)

    def check(self, user_id, action, direction):
        expected, target = self.images(action, direction)
        reference = expected or target
        account = get_account(reference["account_id"], user_id=user_id)
        if account is None:
            raise NotFoundError("Conto non trovato.")
        if account["currency"] != json.loads(action["dependencies_json"])["currency"]:
            raise ConflictError(
                "Valuta del conto cambiata.", code="history_dependency_conflict"
            )
        current = movement_row(reference["id"])

        # updated_at e' deliberatamente ignorato; ID e created_at no.
        def comparable(row):
            return {k: v for k, v in row.items() if k != "updated_at"} if row else None

        if comparable(current) != comparable(expected):
            raise ConflictError(
                "Il movimento è cambiato.", code="history_state_conflict"
            )

    def apply(self, user_id, action, direction):
        expected, target = self.images(action, direction)
        with get_connection() as connection:
            connection.execute(
                "DELETE FROM account_movements WHERE id = ?",
                ((expected or target)["id"],),
            )
            if target:
                columns = (
                    "id",
                    "account_id",
                    "movement_date",
                    "amount",
                    "tax",
                    "category",
                    "description",
                    "transaction_id",
                    "transfer_group",
                    "created_at",
                    "updated_at",
                )
                connection.execute(
                    "INSERT INTO account_movements (id, account_id, movement_date, amount, tax, "
                    "category, description, transaction_id, transfer_group, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [target[column] for column in columns],
                )


class HistoryApiTests(HistoryApi, ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login("admin")
        response = self.client.post(
            "/api/users", json={"username": "member", "password": "password-member"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-member"},
        )
        self.user_id = self.client.get("/api/auth/me").json()["id"]
        # Fixture senza mutazioni del registro: la creazione ordinaria di un conto
        # ora incrementa la revisione; qui si prova il coordinatore partendo da zero.
        self.account_id = insert_account(
            self.user_id, {"name": "Conto", "opening_balance": 100}
        )["id"]
        self.handler = FixtureMovementHandler()
        self.service = HistoryService({"movement": self.handler})
        patcher = patch.object(api, "history_service", self.service)
        patcher.start()
        self.addCleanup(patcher.stop)

    def record(self, operation="insert", movement_id=None, amount=25):
        with transaction() as connection:
            before = movement_row(movement_id) if movement_id else None
            if operation == "insert":
                # Questa fixture registra la propria azione del coordinatore:
                # il servizio ordinario aggiungerebbe anche quella di dominio.
                movement = insert_movement(
                    self.account_id,
                    {
                        "movement_date": "2026-01-05",
                        "amount": amount,
                        "description": "nota privata segreta",
                    },
                )
                movement_id = movement["id"]
            elif operation == "update":
                update_movement(movement_id, {"amount": amount}, {"amount"})
            else:
                delete_movement(movement_id)
            after = movement_row(movement_id)
            action_id = db.append_action(
                connection,
                self.user_id,
                db.ActionDraft(
                    kind="movement",
                    operation=operation,
                    label="Movimento · Conto",
                    before=before,
                    after=after,
                    dependencies={"currency": "EUR"},
                    resources={
                        "account_ids": [self.account_id],
                        "private": "non pubblico",
                    },
                ),
                db.utc_now(),
            )
        return action_id, after or before

    def command(self, command, action_id=None, revision=None, key=None):
        body = {
            "expected_revision": self.state()["revision"]
            if revision is None
            else revision
        }
        if command != "clear":
            body["action_id"] = action_id
        return self.client.post(
            f"/api/history/{command}",
            json=body,
            headers={"Idempotency-Key": key or str(uuid4())},
        )

    def test_authentication_required_for_all_history_routes(self):
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/api/history").status_code, 401)
        for command in ("undo", "redo", "clear"):
            self.assertEqual(
                self.command(command, str(uuid4()), revision=0).status_code, 401
            )

    def test_empty_state_and_public_projection_with_no_internal_snapshots(self):
        empty = self.state()
        self.assertEqual(empty["revision"], 0)
        self.assertFalse(empty["can_undo"] or empty["can_redo"])
        self.assertEqual(empty["limits"], {"max_actions": 100, "retention_days": 30})
        action_id, _ = self.record()
        state = self.state()
        self.assertTrue(state["can_undo"])
        self.assertEqual(state["undo_action"]["id"], action_id)
        self.assertEqual(state["actions"][0]["state"], "applied")
        public = json.dumps(state)
        for private in (
            "nota privata segreta",
            "before_json",
            "after_json",
            "dependencies",
            "non pubblico",
            "user_id",
        ):
            self.assertNotIn(private, public)

    def test_undo_redo_keep_identity_and_original_registration_time(self):
        action_id, movement = self.record()
        original = self.state()["actions"][0]["created_at"]
        for _ in range(2):
            undone = self.command("undo", action_id)
            self.assertEqual(undone.status_code, 200, undone.text)
            self.assertIsNone(get_movement(movement["id"]))
            state = undone.json()["state"]
            self.assertTrue(state["can_redo"])
            self.assertFalse(state["can_undo"])
            self.assertEqual(
                undone.json()["resources"]["account_ids"], [self.account_id]
            )
            redone = self.command("redo", action_id)
            self.assertEqual(redone.status_code, 200, redone.text)
            self.assertEqual(movement_row(movement["id"]), movement)
            self.assertEqual(
                redone.json()["state"]["actions"][0]["created_at"], original
            )

    def test_several_edits_undo_and_redo_in_order(self):
        first, movement = self.record()
        second, _ = self.record("update", movement["id"], amount=40)
        third, _ = self.record("update", movement["id"], amount=60)
        for action_id, amount in ((third, 40), (second, 25), (first, None)):
            self.assertEqual(self.command("undo", action_id).status_code, 200)
            row = movement_row(movement["id"])
            self.assertEqual(row["amount"] if row else None, amount)
        for action_id, amount in ((first, 25), (second, 40), (third, 60)):
            self.assertEqual(self.command("redo", action_id).status_code, 200)
            self.assertEqual(movement_row(movement["id"])["amount"], amount)
        self.assertEqual(len(self.state()["actions"]), 3)

    def test_no_skipping_actions_or_reusing_a_stale_revision(self):
        first, movement = self.record()
        old_revision = self.state()["revision"]
        second, _ = self.record()
        self.assert_conflict(self.command("undo", first), "history_changed")
        self.assert_conflict(
            self.command("undo", second, revision=old_revision), "history_changed"
        )
        self.assertIsNotNone(get_movement(movement["id"]))
        self.assertEqual(self.state()["undo_action"]["id"], second)

    def test_unknown_handler_or_payload_version_blocks_without_skipping(self):
        self.record()
        action_id, movement = self.record()
        with patch.dict(self.service.handlers, {}, clear=True):
            self.assertFalse(self.state()["can_undo"])
            self.assert_conflict(
                self.command("undo", action_id), "history_state_conflict"
            )
        with transaction() as connection:
            connection.execute(
                "UPDATE history_actions SET payload_version = 999, after_json = 'unreadable' WHERE id = ?",
                (action_id,),
            )
        state = self.state()
        self.assertFalse(state["can_undo"])
        self.assertIn("Versione", state["undo_unavailable"]["message"])
        self.assert_conflict(self.command("undo", action_id), "history_state_conflict")
        self.assertEqual(movement_row(movement["id"]), movement)

    def test_required_headers_revision_and_action_and_forbidden_snapshot_input(self):
        action_id, _ = self.record()
        valid = {"action_id": action_id, "expected_revision": 1}
        self.assertEqual(
            self.client.post("/api/history/undo", json=valid).status_code, 422
        )
        for body in (
            {},
            {"expected_revision": 1},
            {**valid, "expected_revision": -1},
            {**valid, "expected_revision": "1"},
            {**valid, "expected_revision": True},
            {**valid, "snapshot": {}},
            {**valid, "user_id": "someone"},
            {**valid, "action_id": "invalid"},
        ):
            response = self.client.post(
                "/api/history/undo", json=body, headers={"Idempotency-Key": "bad"}
            )
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.state()["revision"], 1)

    def test_retry_after_clear_returns_receipt_without_reapplying(self):
        action_id, movement = self.record()
        response = self.command("undo", action_id, revision=1, key="retry")
        self.assertEqual(response.status_code, 200, response.text)
        cleared = self.command("clear")
        self.assertEqual(cleared.status_code, 200, cleared.text)
        repeated = self.command("undo", action_id, revision=1, key="retry")
        self.assertEqual(repeated.json(), response.json())
        self.assertEqual(self.state()["actions"], [])
        self.assertIsNone(get_movement(movement["id"]))

    def test_reused_key_with_another_command_or_revision_conflicts(self):
        action_id, _ = self.record()
        self.assertEqual(
            self.command("undo", action_id, revision=1, key="same").status_code, 200
        )
        self.assert_conflict(
            self.command("redo", action_id, key="same"), "idempotency_key_reused"
        )
        self.assert_conflict(
            self.command("undo", action_id, revision=2, key="same"),
            "idempotency_key_reused",
        )

    def test_clear_requires_current_revision_and_preserves_financial_data(self):
        _, movement = self.record()
        self.assert_conflict(self.command("clear", revision=0), "history_changed")
        response = self.command("clear", revision=1, key="clear")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"]["actions"], [])
        self.assertEqual(response.json()["state"]["revision"], 2)
        self.assertEqual(movement_row(movement["id"]), movement)
        self.assertEqual(
            self.command("clear", revision=1, key="clear").json(), response.json()
        )
        self.assertEqual(self.command("clear").json()["state"]["revision"], 2)

    def test_server_rechecks_state_even_after_available_read(self):
        action_id, movement = self.record()
        state = self.state()
        self.assertTrue(state["can_undo"])
        update_movement(movement["id"], {"amount": 999}, {"amount"})
        response = self.command("undo", action_id, revision=state["revision"])
        self.assert_conflict(response, "history_state_conflict")
        self.assertEqual(movement_row(movement["id"])["amount"], 999)
        self.assertFalse(self.state()["can_undo"])

    def test_dependency_change_and_missing_resource_block(self):
        action_id, _ = self.record()
        with transaction() as connection:
            connection.execute(
                "UPDATE accounts SET currency = 'USD' WHERE id = ?", (self.account_id,)
            )
        self.assert_conflict(
            self.command("undo", action_id), "history_dependency_conflict"
        )
        with transaction() as connection:
            connection.execute("DELETE FROM accounts WHERE id = ?", (self.account_id,))
        self.assertEqual(self.command("undo", action_id).status_code, 404)
        self.assertEqual(self.state()["undo_unavailable"]["code"], "not_found")

    def test_other_users_actions_are_indistinguishable_from_unknown_ids(self):
        action_id, _ = self.record()
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "admin", "password": "password-sicura"}
        )
        self.assertEqual(self.state()["actions"], [])
        foreign = self.command("undo", action_id)
        absent = self.command("undo", str(uuid4()))
        self.assertEqual(foreign.status_code, 404)
        self.assertEqual(foreign.json(), absent.json())

    def test_undo_own_insert_without_delete_permission_keeps_normal_delete_forbidden(
        self,
    ):
        action_id, movement = self.record()
        path = f"/api/accounts/{self.account_id}/movements/{movement['id']}"
        self.assertEqual(self.client.delete(path).status_code, 403)
        self.assertEqual(self.command("undo", action_id).status_code, 200)
        self.assertEqual(self.command("redo", action_id).status_code, 200)
        self.assertEqual(self.client.delete(path).status_code, 403)

    def test_redo_delete_requires_current_permission(self):
        _, movement = self.record()
        deletion, _ = self.record("delete", movement["id"])
        self.assertEqual(self.command("undo", deletion).status_code, 200)
        update_user(self.user_id, {"can_delete": True})
        self.assertTrue(self.state()["can_redo"])
        update_user(self.user_id, {"can_delete": False})
        self.assertEqual(self.command("redo", deletion).status_code, 403)
        self.assertEqual(movement_row(movement["id"]), movement)
        update_user(self.user_id, {"can_delete": True})
        self.assertEqual(self.command("redo", deletion).status_code, 200)
        self.assertIsNone(get_movement(movement["id"]))

    def test_expired_action_conflict_commits_cleanup_but_not_financial_changes(self):
        now = db.utc_now()
        with patch.object(db, "utc_now", return_value=now):
            action_id, movement = self.record()
        with patch.object(db, "utc_now", return_value=now + timedelta(days=30)):
            response = self.command("undo", action_id, revision=1)
            self.assert_conflict(response, "history_expired")
            self.assertEqual(self.state()["revision"], 2)
            self.assertEqual(self.state()["actions"], [])
        self.assertEqual(movement_row(movement["id"]), movement)

    def test_get_cleans_expired_history_without_mutating_current_data(self):
        now = db.utc_now()
        with patch.object(db, "utc_now", return_value=now):
            _, movement = self.record()
        with patch.object(db, "utc_now", return_value=now + timedelta(days=30)):
            state = self.state()
        self.assertEqual(state["revision"], 2)
        self.assertFalse(state["can_undo"])
        self.assertEqual(movement_row(movement["id"]), movement)

    def test_reading_the_state_does_not_wait_for_a_long_write(self):
        """Una scrittura lunga tiene il lock: lo stato si legge lo stesso, subito."""
        import sqlite3
        from time import monotonic

        from app.core.config import settings

        self.record()
        writer = sqlite3.connect(settings.db_path, isolation_level=None)
        try:
            writer.execute("BEGIN IMMEDIATE")
            started = monotonic()
            state = self.state()
            self.assertLess(monotonic() - started, 2)
            self.assertTrue(state["can_undo"])
        finally:
            writer.execute("ROLLBACK")
            writer.close()

    def test_handler_failure_rolls_back_data_action_and_receipt(self):
        action_id, movement = self.record()
        original_apply = self.handler.apply

        def failing(*args):
            original_apply(*args)
            raise RuntimeError("errore dopo la scrittura")

        with patch.object(self.handler, "apply", side_effect=failing):
            response = self.command("undo", action_id, revision=1, key="failure")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(movement_row(movement["id"]), movement)
        self.assertEqual(self.state()["revision"], 1)
        self.assertEqual(
            self.command("undo", action_id, revision=1, key="failure").status_code, 200
        )

    def test_receipt_failure_rolls_back_restoration_and_revision(self):
        action_id, movement = self.record()
        with patch.object(db, "insert_receipt", side_effect=RuntimeError("disco")):
            response = self.command("undo", action_id, revision=1, key="failure")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(movement_row(movement["id"]), movement)
        self.assertEqual(self.state()["revision"], 1)
        self.assertEqual(
            self.command("undo", action_id, revision=1, key="failure").status_code, 200
        )

    def test_concurrent_retries_apply_once(self):
        action_id, _ = self.record()
        barrier = Barrier(2)

        # Evitare il lifespan, come nel TestClient del supporto API (niente provider).
        def submit_without_lifespan():
            client = TestClient(app)
            try:
                client.cookies.update(self.client.cookies)
                barrier.wait(timeout=5)
                return client.post(
                    "/api/history/undo",
                    json={"action_id": action_id, "expected_revision": 1},
                    headers={"Idempotency-Key": "simultaneous"},
                )
            finally:
                client.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit_without_lifespan) for _ in range(2)]
            responses = [future.result(timeout=15) for future in futures]
        self.assertEqual([r.status_code for r in responses], [200, 200])
        self.assertEqual(responses[0].json(), responses[1].json())
        self.assertEqual(self.state()["revision"], 2)

    def test_concurrent_different_commands_cannot_undo_two_actions(self):
        first, original = self.record()
        second, latest = self.record()
        barrier = Barrier(2)

        def submit(key):
            client = TestClient(app)
            try:
                client.cookies.update(self.client.cookies)
                barrier.wait(timeout=5)
                return client.post(
                    "/api/history/undo",
                    json={"action_id": second, "expected_revision": 2},
                    headers={"Idempotency-Key": key},
                )
            finally:
                client.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit, key) for key in ("one", "two")]
            responses = [future.result(timeout=15) for future in futures]
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
        self.assertEqual(self.state()["undo_action"]["id"], first)
        self.assertEqual(movement_row(original["id"]), original)
        self.assertIsNone(movement_row(latest["id"]))

    def test_polling_and_logout_login_preserve_pending_redo(self):
        action_id, _ = self.record()
        self.assertEqual(self.command("undo", action_id).status_code, 200)
        before = self.state()
        self.assertEqual(self.state(), before)
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-member"},
        )
        self.assertEqual(self.state(), before)
        self.assertEqual(self.command("redo", action_id).status_code, 200)

    def test_clear_receipt_failure_restores_the_history(self):
        self.record()
        before = self.state()
        with patch.object(db, "insert_receipt", side_effect=RuntimeError("disco")):
            self.assertEqual(self.command("clear", revision=1).status_code, 500)
        self.assertEqual(self.state(), before)

    def test_expired_receipt_does_not_bypass_current_revision(self):
        now = db.utc_now()
        with patch.object(db, "utc_now", return_value=now):
            action_id, _ = self.record()
            self.assertEqual(
                self.command("undo", action_id, revision=1, key="day").status_code, 200
            )
        with patch.object(db, "utc_now", return_value=now + timedelta(hours=24)):
            self.assert_conflict(
                self.command("undo", action_id, revision=1, key="day"),
                "history_changed",
            )
        self.assertEqual(self.state()["revision"], 2)

    def test_diagnostics_do_not_include_snapshots_notes_or_resource_ids(self):
        action_id, _ = self.record()
        with patch("app.services.history.diagnostics.emit") as emit:
            response = self.command("undo", action_id)
        self.assertEqual(response.status_code, 200)
        events = [
            call for call in emit.call_args_list if call.args == ("history.command",)
        ]
        self.assertEqual(len(events), 1)
        args, fields = events[0]
        self.assertEqual(args, ("history.command",))
        self.assertEqual(fields["operation"], "undo")
        self.assertEqual(fields["identifier"], "movement")
        self.assertEqual(fields["status"], "ok")
        self.assertGreaterEqual(fields["duration_ms"], 0)
        for private in (
            action_id,
            self.user_id,
            self.account_id,
            "nota privata segreta",
            "before_json",
        ):
            self.assertNotIn(private, str(fields))

    def test_diagnostics_keep_kind_on_conflict_and_rollback(self):
        action_id, movement = self.record()
        with patch("app.services.history.diagnostics.emit") as emit:
            self.assert_conflict(
                self.command("undo", action_id, revision=0), "history_changed"
            )
            with patch.object(
                self.handler, "apply", side_effect=RuntimeError("nota privata segreta")
            ):
                self.assertEqual(self.command("undo", action_id).status_code, 500)
        events = [
            call.kwargs
            for call in emit.call_args_list
            if call.args == ("history.command",)
        ]
        self.assertEqual(
            [event["status"] for event in events], ["history_changed", "failed"]
        )
        for event in events:
            self.assertEqual(
                set(event), {"operation", "identifier", "status", "duration_ms"}
            )
            self.assertEqual(event["identifier"], "movement")
            self.assertGreaterEqual(event["duration_ms"], 0)
            for private in (
                action_id,
                movement["id"],
                self.user_id,
                "nota privata segreta",
            ):
                self.assertNotIn(private, str(event))
        self.assertEqual(self.state()["revision"], 1)

    def test_diagnostics_distinguish_receipt_replay_even_after_clear(self):
        action_id, _ = self.record()
        self.command("undo", action_id, revision=1, key="retry")
        self.command("clear")
        with patch("app.services.history.diagnostics.emit") as emit:
            self.assertEqual(
                self.command("undo", action_id, revision=1, key="retry").status_code,
                200,
            )
        event = next(
            call.kwargs
            for call in emit.call_args_list
            if call.args == ("history.command",)
        )
        self.assertEqual(event["status"], "replayed")
        self.assertIsNone(event["identifier"])
        self.assertEqual(self.state()["actions"], [])

    def test_diagnostics_do_not_disclose_foreign_action_kind(self):
        action_id, _ = self.record()
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "admin", "password": "password-sicura"}
        )
        with patch("app.services.history.diagnostics.emit") as emit:
            self.assertEqual(self.command("undo", action_id).status_code, 404)
        event = next(
            call.kwargs
            for call in emit.call_args_list
            if call.args == ("history.command",)
        )
        self.assertEqual(event["status"], "not_found")
        self.assertIsNone(event["identifier"])
