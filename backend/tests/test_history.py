from __future__ import annotations

import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import _temp
from app.db import history as db
from app.db.accounts import insert_account, insert_movement
from app.db.connection import get_connection, transaction
from app.db.schema import init_db
from app.db.users import insert_user
from app.schemas.accounts import AccountCreateRequest, Movement
from app.services.accounts import AccountService
from app.services.backups import BackupService
from app.services.errors import AuthorizationError, ConflictError, ServiceError
from app.services.history import HistoryService, MutationResult, request_fingerprint


class HistoryTestCase(_temp.IsolatedDataTestCase):
    temp_name = "history"

    def setUp(self) -> None:
        super().setUp()
        self.user_id = insert_user(username="one", password_hash="x", role="member")[
            "id"
        ]
        self.other_id = insert_user(username="two", password_hash="x", role="member")[
            "id"
        ]
        self.accounts = AccountService()
        self.account_id = insert_account(
            self.user_id,
            AccountCreateRequest(name="Conto", opening_balance=100).model_dump(
                mode="json"
            ),
        )["id"]
        self.service = HistoryService()
        self.now = db.utc_now()

    def draft(self):
        return db.ActionDraft(
            kind="movement",
            operation="insert",
            label="Movimento · Conto",
            before=None,
            after={"amount": 25},
            dependencies={"account_id": self.account_id, "currency": "EUR"},
            resources={"account_ids": [self.account_id]},
        )

    def mutate(self):
        # La fixture registra una sola azione tramite il coordinatore in prova.
        movement = insert_movement(
            self.account_id, {"movement_date": "2026-01-05", "amount": 25}
        )
        response = Movement(**movement).model_dump(mode="json")
        return MutationResult(response, 201, replace(self.draft(), after=response))

    def run_mutation(self, **kwargs):
        args = dict(
            method="POST",
            path=f"/api/accounts/{self.account_id}/movements",
            body={"amount": 25, "movement_date": "2026-01-05"},
            authorize=lambda: None,
            mutate=self.mutate,
        )
        args.update(kwargs)
        return self.service.run_mutation(self.user_id, **args)

    def state(self, user_id=None):
        with get_connection() as connection:
            return (
                db.revision(connection, user_id or self.user_id),
                db.list_actions(connection, user_id or self.user_id),
            )

    def mark_undone(self, action_id):
        # Solo fixture del ramo redo: nessun ripristino di dominio implementato qui.
        with transaction() as connection:
            connection.execute(
                "UPDATE history_actions SET applied = 0 WHERE id = ?", (action_id,)
            )


class HistoryMutationTests(HistoryTestCase):
    def test_success_preserves_response_and_registers_server_snapshot(self):
        result = self.run_mutation(idempotency_key="first", expected_revision=0)
        revision, actions = self.state()
        self.assertEqual(result.status_code, 201)
        self.assertFalse(result.replayed)
        self.assertEqual(revision, 1)
        self.assertEqual(len(actions), 1)
        self.assertEqual(json.loads(actions[0]["after_json"]), result.response)
        self.assertEqual(actions[0]["user_id"], self.user_id)
        self.assertEqual(actions[0]["payload_version"], 1)
        self.assertEqual(self.accounts.get(self.user_id, self.account_id).balance, 125)

    def test_clients_without_headers_still_register_actions(self):
        self.run_mutation()
        self.run_mutation()
        self.assertEqual(self.state()[0], 2)
        self.assertEqual(len(self.state()[1]), 2)

    def test_retry_precedes_revision_check_and_keeps_original_response(self):
        first = self.run_mutation(idempotency_key="retry", expected_revision=0)
        self.run_mutation()  # la ricevuta precede una modifica successiva
        replay = self.run_mutation(idempotency_key="retry", expected_revision=0)
        self.assertTrue(replay.replayed)
        self.assertEqual((replay.response, replay.status_code), (first.response, 201))
        self.assertEqual(self.state()[0], 2)
        self.assertEqual(self.accounts.get(self.user_id, self.account_id).balance, 150)

    def test_same_key_different_request_is_conflict(self):
        self.run_mutation(idempotency_key="key", expected_revision=0)
        for field in (
            {"body": {"amount": 26}},
            {"method": "PATCH"},
            {"path": "/different"},
            {"expected_revision": 1},
        ):
            with self.subTest(field=field), self.assertRaises(ConflictError) as error:
                args = {"idempotency_key": "key", "expected_revision": 0, **field}
                self.run_mutation(**args)
            self.assertEqual(error.exception.code, "idempotency_key_reused")
        self.assertEqual(self.state()[0], 1)

    def test_stale_revision_rejects_before_domain_write(self):
        self.run_mutation()
        with self.assertRaises(ConflictError) as error:
            self.run_mutation(expected_revision=0)
        self.assertEqual(error.exception.code, "history_changed")
        self.assertEqual(self.accounts.get(self.user_id, self.account_id).balance, 125)

    def test_authorization_is_checked_again_even_for_retry(self):
        self.run_mutation(idempotency_key="key")

        def deny():
            raise AuthorizationError("Permesso revocato.")

        with self.assertRaises(AuthorizationError):
            self.run_mutation(idempotency_key="key", authorize=deny)
        self.assertEqual(self.state()[0], 1)

    def test_new_action_discards_redo_without_reusing_sequence(self):
        self.run_mutation()
        previous = self.state()[1][0]
        self.mark_undone(previous["id"])
        self.run_mutation()
        rows = self.state()[1]
        self.assertEqual(len(rows), 1)
        self.assertGreater(rows[0]["sequence"], previous["sequence"])
        self.assertNotEqual(rows[0]["id"], previous["id"])

    def test_noop_preserves_redo_and_revision_but_records_receipt(self):
        self.run_mutation()
        self.mark_undone(self.state()[1][0]["id"])
        before = self.state()
        result = self.run_mutation(
            idempotency_key="noop", mutate=lambda: MutationResult({"unchanged": True})
        )
        self.assertEqual(self.state(), before)
        retry = self.run_mutation(idempotency_key="noop")
        self.assertTrue(retry.replayed)
        self.assertEqual(retry.response, result.response)

    def test_failure_after_domain_write_rolls_back_everything(self):
        self.run_mutation()
        self.mark_undone(self.state()[1][0]["id"])
        before = self.state()

        def fail():
            self.mutate()
            raise ServiceError("Errore nella seconda scrittura.")

        with self.assertRaises(ServiceError):
            self.run_mutation(idempotency_key="failure", mutate=fail)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.accounts.get(self.user_id, self.account_id).balance, 125)
        self.assertFalse(self.run_mutation(idempotency_key="failure").replayed)

    def test_failure_in_registry_or_receipt_rolls_back_domain_and_redo(self):
        self.run_mutation()
        self.mark_undone(self.state()[1][0]["id"])
        before = self.state()
        for target in ("bump_revision", "insert_receipt"):
            with (
                self.subTest(target=target),
                patch.object(db, target, side_effect=RuntimeError("scrittura fallita")),
                self.assertRaises(RuntimeError),
            ):
                self.run_mutation(idempotency_key="failure")
            self.assertEqual(self.state(), before)
            self.assertEqual(
                self.accounts.get(self.user_id, self.account_id).balance, 125
            )

    def test_nonfinite_snapshot_rolls_back_domain_write(self):
        def invalid():
            result = self.mutate()
            return replace(
                result, action=replace(self.draft(), after={"amount": float("nan")})
            )

        with self.assertRaises(ValueError):
            self.run_mutation(mutate=invalid)
        self.assertEqual(self.state(), (0, []))
        self.assertEqual(self.accounts.get(self.user_id, self.account_id).balance, 100)

    def test_unsupported_write_invalidates_redo_and_bumps_revision(self):
        self.run_mutation()
        self.mark_undone(self.state()[1][0]["id"])
        self.run_mutation(
            mutate=lambda: MutationResult(None, 204, invalidate_history=True)
        )
        self.assertEqual(self.state(), (2, []))

    def test_clear_preserves_receipts_revision_and_current_financial_data(self):
        first = self.run_mutation(idempotency_key="persist", expected_revision=0)
        with transaction() as connection:
            self.assertTrue(db.clear_actions(connection, self.user_id, self.now))
            self.assertFalse(db.clear_actions(connection, self.user_id, self.now))
        self.assertEqual(self.state(), (2, []))
        retry = self.run_mutation(idempotency_key="persist", expected_revision=0)
        self.assertTrue(retry.replayed)
        self.assertEqual(retry.response, first.response)
        self.assertEqual(self.accounts.get(self.user_id, self.account_id).balance, 125)

    def test_users_have_independent_keys_actions_and_revisions(self):
        self.run_mutation(idempotency_key="shared")
        self.service.run_mutation(
            self.other_id,
            method="POST",
            path="/test",
            body={},
            idempotency_key="shared",
            expected_revision=0,
            authorize=lambda: None,
            mutate=lambda: MutationResult({"other": True}, action=self.draft()),
        )
        self.assertEqual(self.state(self.other_id)[0], 1)
        self.assertEqual(self.state()[0], 1)
        with transaction() as connection:
            db.clear_actions(connection, self.other_id, self.now)
        self.assertEqual(len(self.state()[1]), 1)

    def test_concurrent_retry_writes_once(self):
        barrier = Barrier(2)

        def submit():
            barrier.wait(timeout=5)
            return self.run_mutation(idempotency_key="concurrent", expected_revision=0)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit) for _ in range(2)]
            results = [future.result(timeout=10) for future in futures]
        self.assertEqual(sorted(result.replayed for result in results), [False, True])
        self.assertEqual(results[0].response, results[1].response)
        self.assertEqual(self.accounts.get(self.user_id, self.account_id).balance, 125)
        self.assertEqual(self.state()[0], 1)

    def test_concurrent_distinct_requests_with_same_revision_have_one_winner(self):
        barrier = Barrier(2)

        def submit(key):
            barrier.wait(timeout=5)
            try:
                self.run_mutation(idempotency_key=key, expected_revision=0)
                return "ok"
            except ConflictError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit, key) for key in ("a", "b")]
            results = [future.result(timeout=10) for future in futures]
        self.assertCountEqual(results, ["ok", "history_changed"])
        self.assertEqual(self.accounts.get(self.user_id, self.account_id).balance, 125)


class HistoryRetentionTests(HistoryTestCase):
    def test_limit_counts_applied_and_undone_together(self):
        with transaction() as connection:
            for _ in range(101):
                db.append_action(connection, self.user_id, self.draft(), self.now)
            rows = db.list_actions(connection, self.user_id)
            connection.execute(
                "UPDATE history_actions SET applied = 0 WHERE sequence >= ?",
                (rows[-10]["sequence"],),
            )
            db.cleanup_user(connection, self.user_id, self.now)
        rows = self.state()[1]
        self.assertEqual(len(rows), 100)
        self.assertEqual(sum(not row["applied"] for row in rows), 10)
        self.assertEqual(rows[0]["sequence"], 2)

    def test_expiration_uses_original_registration_and_removes_redo_tail(self):
        with transaction() as connection:
            ids = [
                db.append_action(connection, self.user_id, self.draft(), instant)
                for instant in (
                    self.now,
                    self.now + timedelta(hours=1),
                    self.now + timedelta(days=1),
                )
            ]
            connection.execute(
                "UPDATE history_actions SET applied = 0 WHERE id != ?", (ids[0],)
            )
            # Il primo redo e' appena scaduto, il secondo avrebbe ancora un giorno.
            before = db.revision(connection, self.user_id)
            self.assertTrue(
                db.cleanup_user(
                    connection, self.user_id, self.now + timedelta(days=30, hours=1)
                )
            )
            self.assertEqual(db.revision(connection, self.user_id), before + 1)
        self.assertEqual(self.state()[1], [])

    def test_expiring_applied_prefix_keeps_still_valid_redo(self):
        with transaction() as connection:
            db.append_action(connection, self.user_id, self.draft(), self.now)
            redo = db.append_action(
                connection, self.user_id, self.draft(), self.now + timedelta(days=1)
            )
            connection.execute(
                "UPDATE history_actions SET applied = 0 WHERE id = ?", (redo,)
            )
            db.cleanup_user(connection, self.user_id, self.now + timedelta(days=30))
        self.assertEqual([row["id"] for row in self.state()[1]], [redo])

    def test_receipt_expires_at_24_hours_without_expiring_action(self):
        with patch.object(db, "utc_now", return_value=self.now):
            self.run_mutation(idempotency_key="day")
        with patch.object(
            db,
            "utc_now",
            return_value=self.now + timedelta(hours=24) - timedelta(microseconds=1),
        ):
            self.assertTrue(self.run_mutation(idempotency_key="day").replayed)
        with patch.object(db, "utc_now", return_value=self.now + timedelta(hours=24)):
            self.assertFalse(self.run_mutation(idempotency_key="day").replayed)
        self.assertEqual(len(self.state()[1]), 2)

    def test_startup_cleans_actions_and_receipts_and_updates_revision(self):
        with patch.object(db, "utc_now", return_value=self.now):
            self.run_mutation(idempotency_key="expired")
        with patch.object(db, "utc_now", return_value=self.now + timedelta(days=30)):
            init_db()
        self.assertEqual(self.state(), (2, []))
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM mutation_receipts").fetchone()[
                    0
                ],
                0,
            )

    def test_deleting_user_cascades_all_history_tables(self):
        self.run_mutation(idempotency_key="cascade")
        with transaction() as connection:
            connection.execute("DELETE FROM users WHERE id = ?", (self.user_id,))
            for table in ("user_history_state", "history_actions", "mutation_receipts"):
                self.assertEqual(
                    connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0
                )

    def test_database_rejects_missing_author_and_reused_receipt(self):
        with self.assertRaises(sqlite3.IntegrityError), transaction() as connection:
            db.append_action(connection, "missing-user", self.draft(), self.now)
        self.run_mutation(idempotency_key="unique")
        with self.assertRaises(sqlite3.IntegrityError), transaction() as connection:
            db.insert_receipt(
                connection, self.user_id, "unique", "fingerprint", 200, {}, self.now
            )

    def test_writes_require_explicit_transaction(self):
        with get_connection() as connection, self.assertRaises(RuntimeError):
            db.append_action(connection, self.user_id, self.draft(), self.now)

    def test_fingerprint_is_canonical_and_distinguishes_expected_revision(self):
        first = request_fingerprint("post", "/path", {"a": 1, "b": 2}, None)
        self.assertEqual(
            first, request_fingerprint("POST", "/path", {"b": 2, "a": 1}, None)
        )
        self.assertNotEqual(
            first, request_fingerprint("POST", "/path", {"a": 1, "b": 2}, 0)
        )


class HistoryPersistenceTests(HistoryTestCase):
    def test_backup_restores_data_history_and_receipt_then_applies_expiration(self):
        with patch.object(db, "utc_now", return_value=self.now):
            first = self.run_mutation(idempotency_key="backup", expected_revision=0)
        before = self.state()
        backup = BackupService().create()
        source = Path(backup.directory) / backup.filename
        restored = self.test_dir / "restored.sqlite3"
        shutil.copy2(source, restored)
        self.enterContext(_temp.overridden_settings(db_path=restored))
        with patch.object(db, "utc_now", return_value=self.now + timedelta(hours=1)):
            init_db()
            self.assertEqual(self.state(), before)
            replay = self.run_mutation(idempotency_key="backup", expected_revision=0)
        self.assertTrue(replay.replayed)
        self.assertEqual(replay.response, first.response)
        self.assertEqual(self.accounts.get(self.user_id, self.account_id).balance, 125)
        with patch.object(db, "utc_now", return_value=self.now + timedelta(days=30)):
            init_db()
        self.assertEqual(self.state(), (2, []))
        self.assertEqual(self.accounts.get(self.user_id, self.account_id).balance, 125)

    def test_sequence_does_not_reuse_ids_after_clear_with_identical_timestamps(self):
        with transaction() as connection:
            first = db.append_action(connection, self.user_id, self.draft(), self.now)
            second = db.append_action(connection, self.user_id, self.draft(), self.now)
            rows = db.list_actions(connection, self.user_id)
            self.assertEqual([row["id"] for row in rows], [first, second])
            self.assertEqual(rows[0]["created_at"], rows[1]["created_at"])
            last_sequence = rows[-1]["sequence"]
            db.clear_actions(connection, self.user_id, self.now)
            db.append_action(connection, self.user_id, self.draft(), self.now)
            self.assertGreater(
                db.list_actions(connection, self.user_id)[0]["sequence"], last_sequence
            )
