"""Cronologia dei conti attraverso autenticazione, API e gestori ordinari."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from _api_support import ApiTestCase, HistoryApi
from app.db import history as history_db
from app.db.accounts import insert_movement
from app.db.connection import get_connection
from app.db.history_movements import movement_snapshot, transfer_snapshot
from app.db.instrument_cards import insert_instrument_card
from app.db.users import update_user
from app.main import app
from app.services import accounts as accounts_module
from app.services.transaction_history import comparable_snapshot


class HistoryMovementApiTests(HistoryApi, ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.user_id = self.client.get("/api/auth/me").json()["id"]
        self.make_accounts()
        self.body = {
            "movement_date": "2026-01-05",
            "amount": 74,
            "tax": 26,
            "description": "Nota privata",
        }

    def make_accounts(self):
        self.accounts = [
            self.client.post(
                "/api/accounts", json={"name": name, "opening_balance": opening}
            ).json()["id"]
            for name, opening in [("Banca", 1000), ("Risparmio", 200)]
        ]
        self.path = f"/api/accounts/{self.accounts[0]}/movements"
        self.transfer_body = {
            "from_account_id": self.accounts[0],
            "to_account_id": self.accounts[1],
            "movement_date": "2026-01-05",
            "amount": 123.45,
            "description": "Nota giroconto privata",
        }

    def create(self, *, transfer=False, **kwargs):
        response = self.client.post(
            "/api/accounts/transfers" if transfer else self.path,
            json=self.transfer_body if transfer else self.body,
            **kwargs,
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def balances(self):
        return [
            self.client.get(f"/api/accounts/{account}").json()["balance"]
            for account in self.accounts
        ]

    def test_manual_insert_delete_cycles_keep_identity_tax_and_balance(self):
        row = self.create()
        original = comparable_snapshot(movement_snapshot(row["id"]))
        self.assertEqual(row["gross"], 100)
        self.assertEqual(self.balances(), [1074, 200])
        self.assertNotIn("Nota privata", str(self.state()))
        self.assertIn("Banca", self.state()["undo_action"]["label"])
        self.run_command("undo")
        self.assertIsNone(movement_snapshot(row["id"]))
        self.assertEqual(self.balances(), [1000, 200])
        self.run_command("redo")
        self.assertEqual(comparable_snapshot(movement_snapshot(row["id"])), original)
        self.assertEqual(
            self.client.delete(f"{self.path}/{row['id']}").status_code, 204
        )
        self.run_command("undo")
        self.assertEqual(comparable_snapshot(movement_snapshot(row["id"])), original)
        self.run_command("redo")
        self.assertEqual(self.balances(), [1000, 200])

    def test_consecutive_manual_updates_restore_all_values_without_timestamp_conflict(
        self,
    ):
        row = self.create()
        snapshots = [comparable_snapshot(movement_snapshot(row["id"]))]
        for body in [
            {
                "amount": -50,
                "tax": 0,
                "description": "Spesa",
                "movement_date": "2026-02-03",
            },
            {"amount": 22, "tax": 3, "description": None, "category": "giroconto"},
        ]:
            response = self.client.patch(f"{self.path}/{row['id']}", json=body)
            self.assertEqual(response.status_code, 200, response.text)
            snapshots.append(comparable_snapshot(movement_snapshot(row["id"])))
        for expected in reversed(snapshots[:-1]):
            self.run_command("undo")
            self.assertEqual(
                comparable_snapshot(movement_snapshot(row["id"])), expected
            )
        for expected in snapshots[1:]:
            self.run_command("redo")
            self.assertEqual(
                comparable_snapshot(movement_snapshot(row["id"])), expected
            )

    def test_transfer_insert_delete_cycles_preserve_pair_and_both_balances(self):
        transfer = self.create(transfer=True)
        group = transfer["transfer_group"]
        original = comparable_snapshot(transfer_snapshot(group))
        self.assertEqual(len(self.state()["actions"]), 1)
        self.assertNotIn("Nota giroconto privata", str(self.state()))
        self.assertEqual(self.balances(), [876.55, 323.45])
        result = self.run_command("undo")
        self.assertCountEqual(result["resources"]["account_ids"], self.accounts)
        self.assertIsNone(transfer_snapshot(group))
        self.assertEqual(self.balances(), [1000, 200])
        self.run_command("redo")
        self.assertEqual(comparable_snapshot(transfer_snapshot(group)), original)
        self.assertEqual(
            self.client.delete(f"/api/accounts/transfers/{group}").status_code, 204
        )
        self.run_command("undo")
        self.assertEqual(comparable_snapshot(transfer_snapshot(group)), original)
        self.run_command("redo")
        self.assertEqual(self.balances(), [1000, 200])

    def test_transfer_legs_cannot_be_edited_or_deleted_independently(self):
        transfer = self.create(transfer=True)
        before = self.state()
        for row in transfer["movements"]:
            path = f"/api/accounts/{row['account_id']}/movements/{row['id']}"
            self.assertEqual(
                self.client.patch(path, json={"amount": 1}).status_code, 400
            )
            self.assertEqual(self.client.delete(path).status_code, 400)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.balances(), [876.55, 323.45])

    def test_noop_and_failed_patch_preserve_redo_and_original_timestamp(self):
        row = self.create()
        path = f"{self.path}/{row['id']}"
        self.client.patch(path, json={"amount": 80})
        self.run_command("undo")
        before, snapshot = self.state(), movement_snapshot(row["id"])
        for body, expected in [
            ({"amount": 74}, 200),
            ({}, 200),
            ({"amount": 0}, 422),
            ({"amount": None}, 400),
            ({"tax": None}, 400),
            ({"movement_date": None}, 400),
        ]:
            self.assertEqual(self.client.patch(path, json=body).status_code, expected)
        self.assertEqual(self.state(), before)
        self.assertEqual(movement_snapshot(row["id"]), snapshot)

    def test_new_transfer_discards_manual_redo_branch(self):
        self.create()
        self.run_command("undo")
        self.create(transfer=True)
        self.assertFalse(self.state()["can_redo"])
        self.assertEqual([row["kind"] for row in self.state()["actions"]], ["transfer"])

    def test_creation_retries_after_undo_return_receipt_without_reapplying(self):
        for transfer in (False, True):
            with self.subTest(transfer=transfer):
                headers = self.headers()
                original = self.create(transfer=transfer, headers=headers)
                self.run_command("undo")
                before = self.state()
                self.assertEqual(
                    self.create(transfer=transfer, headers=headers), original
                )
                self.assertEqual(self.state(), before)
                self.assertEqual(self.balances(), [1000, 200])

    def test_patch_and_delete_retry_preserve_responses_and_do_not_reapply(self):
        row = self.create()
        path = f"{self.path}/{row['id']}"
        headers = self.headers()
        response = self.client.patch(path, json={"tax": 10}, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.run_command("undo")
        self.assertEqual(
            self.client.patch(path, json={"tax": 10}, headers=headers).json(),
            response.json(),
        )
        self.assertEqual(movement_snapshot(row["id"])[0]["tax"], 26)
        headers = self.headers()
        self.assertEqual(self.client.delete(path, headers=headers).status_code, 204)
        self.run_command("undo")
        response = self.client.delete(path, headers=headers)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.assertIsNotNone(movement_snapshot(row["id"]))

    def test_transfer_delete_retry_after_clear_keeps_receipt(self):
        transfer = self.create(transfer=True)
        path = f"/api/accounts/transfers/{transfer['transfer_group']}"
        headers = self.headers()
        self.assertEqual(self.client.delete(path, headers=headers).status_code, 204)
        self.run_command("undo")
        self.assertEqual(
            self.client.post(
                "/api/history/clear",
                json={"expected_revision": self.state()["revision"]},
                headers={"Idempotency-Key": "clear"},
            ).status_code,
            200,
        )
        self.assertEqual(self.client.delete(path, headers=headers).status_code, 204)
        self.assertIsNotNone(transfer_snapshot(transfer["transfer_group"]))
        self.assertEqual(self.state()["actions"], [])

    def test_fingerprint_uses_raw_body_path_method_and_revision(self):
        for transfer in (False, True):
            headers = self.headers()
            self.create(transfer=transfer, headers=headers)
            path = "/api/accounts/transfers" if transfer else self.path
            body = self.transfer_body if transfer else self.body
            for extra in ({"unused": True}, {"amount": 12}):
                self.assert_conflict(
                    self.client.post(path, json={**body, **extra}, headers=headers),
                    "idempotency_key_reused",
                )
            self.assert_conflict(
                self.client.post(
                    path,
                    json=body,
                    headers={
                        **headers,
                        "X-History-Revision": str(self.state()["revision"]),
                    },
                ),
                "idempotency_key_reused",
            )
            self.assert_conflict(
                self.client.post(
                    f"/api/accounts/{self.accounts[1]}/movements",
                    json=self.body,
                    headers=headers,
                ),
                "idempotency_key_reused",
            )

    def test_stale_revision_and_invalid_headers_leave_data_unchanged(self):
        headers = self.headers()
        self.create()
        for transfer in (False, True):
            path = "/api/accounts/transfers" if transfer else self.path
            body = self.transfer_body if transfer else self.body
            self.assert_conflict(
                self.client.post(path, json=body, headers=headers), "history_changed"
            )
            for value in ("-1", "invalid"):
                self.assertEqual(
                    self.client.post(
                        path, json=body, headers={"X-History-Revision": value}
                    ).status_code,
                    422,
                )
        self.assertEqual(self.balances(), [1074, 200])

    def test_currency_change_blocks_recovery_but_rename_does_not(self):
        self.create(transfer=True)
        self.client.patch(
            f"/api/accounts/{self.accounts[0]}", json={"name": "Nuovo nome"}
        )
        self.assertTrue(self.state()["can_undo"])
        self.client.patch(f"/api/accounts/{self.accounts[1]}", json={"currency": "USD"})
        self.assertFalse(self.state()["can_undo"])
        self.assert_conflict(self.command("undo"), "history_dependency_conflict")
        self.assertEqual(self.balances(), [876.55, 323.45])

    def test_missing_account_blocks_recovery_without_changing_surviving_leg(self):
        transfer = self.create(transfer=True)
        self.assertEqual(
            self.client.delete(f"/api/accounts/{self.accounts[1]}").status_code, 204
        )
        before = transfer_snapshot(transfer["transfer_group"])
        self.assertFalse(self.state()["can_undo"])
        self.assertEqual(self.command("undo").status_code, 404)
        self.assertEqual(transfer_snapshot(transfer["transfer_group"]), before)

    def test_changed_manual_row_conflicts(self):
        row = self.create()
        with get_connection() as connection:
            connection.execute(
                "UPDATE account_movements SET amount = 9 WHERE id = ?", (row["id"],)
            )
        self.assert_conflict(self.command("undo"), "history_state_conflict")
        self.assertEqual(movement_snapshot(row["id"])[0]["amount"], 9)

    def test_extra_transfer_leg_conflicts_and_is_never_deleted(self):
        transfer = self.create(transfer=True)
        insert_movement(
            self.accounts[0],
            {**self.body, "transfer_group": transfer["transfer_group"]},
        )
        before = transfer_snapshot(transfer["transfer_group"])
        self.assert_conflict(self.command("undo"), "history_state_conflict")
        self.assert_conflict(
            self.client.delete(f"/api/accounts/transfers/{transfer['transfer_group']}"),
            "history_state_conflict",
        )
        self.assertEqual(transfer_snapshot(transfer["transfer_group"]), before)

    def test_reused_transfer_movement_id_conflicts_before_restoring_either_leg(self):
        transfer = self.create(transfer=True)
        self.run_command("undo")
        foreign = insert_movement(self.accounts[0], self.body)
        with get_connection() as connection:
            connection.execute(
                "UPDATE account_movements SET id = ? WHERE id = ?",
                (transfer["movements"][0]["id"], foreign["id"]),
            )
        self.assert_conflict(self.command("redo"), "history_state_conflict")
        self.assertIsNone(transfer_snapshot(transfer["transfer_group"]))
        self.assertEqual(self.balances(), [1074, 200])

    def test_second_transfer_insert_failure_rolls_back_pair_registry_and_receipt(self):
        headers = self.headers()
        before = self.state()
        real_insert = accounts_module.insert_movement
        calls = 0

        def failing_insert(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("seconda scrittura")
            return real_insert(*args, **kwargs)

        with patch.object(
            accounts_module, "insert_movement", side_effect=failing_insert
        ):
            response = self.client.post(
                "/api/accounts/transfers", json=self.transfer_body, headers=headers
            )
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.balances(), [1000, 200])
        self.create(transfer=True, headers=headers)

    def test_second_transfer_restore_failure_rolls_back_pair_and_history(self):
        transfer = self.create(transfer=True)
        self.run_command("undo")
        before = self.state()
        with get_connection() as connection:
            connection.execute(
                f"CREATE TRIGGER fail_second BEFORE INSERT ON account_movements WHEN NEW.id = '{sorted(row['id'] for row in transfer['movements'])[1]}' BEGIN SELECT RAISE(ABORT, 'seconda gamba'); END"
            )
        self.assertEqual(self.command("redo").status_code, 500)
        self.assertEqual(self.state(), before)
        self.assertIsNone(transfer_snapshot(transfer["transfer_group"]))
        self.assertEqual(self.balances(), [1000, 200])
        with get_connection() as connection:
            connection.execute("DROP TRIGGER fail_second")
        self.run_command("redo")

    def test_second_transfer_delete_failure_rolls_back_both_legs(self):
        transfer = self.create(transfer=True)
        group = transfer["transfer_group"]
        before, snapshot = self.state(), transfer_snapshot(group)
        with get_connection() as connection:
            connection.execute(
                f"CREATE TRIGGER fail_second BEFORE DELETE ON account_movements WHEN OLD.id = '{snapshot[1]['id']}' BEGIN SELECT RAISE(ABORT, 'seconda gamba'); END"
            )
        self.assertEqual(
            self.client.delete(f"/api/accounts/transfers/{group}").status_code, 500
        )
        self.assertEqual(self.command("undo").status_code, 500)
        self.assertEqual(self.state(), before)
        self.assertEqual(transfer_snapshot(group), snapshot)

    def test_registry_and_receipt_failures_roll_back_mutations_and_commands(self):
        for function in ("append_action", "insert_receipt"):
            for transfer in (False, True):
                before = self.state()
                headers = self.headers()
                with patch.object(
                    history_db, function, side_effect=RuntimeError("disco")
                ):
                    response = self.client.post(
                        "/api/accounts/transfers" if transfer else self.path,
                        json=self.transfer_body if transfer else self.body,
                        headers=headers,
                    )
                self.assertEqual(response.status_code, 500)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.balances(), [1000, 200])
        transfer = self.create(transfer=True)
        before, snapshot = self.state(), transfer_snapshot(transfer["transfer_group"])
        with patch.object(
            history_db, "insert_receipt", side_effect=RuntimeError("disco")
        ):
            self.assertEqual(self.command("undo").status_code, 500)
        self.assertEqual(self.state(), before)
        self.assertEqual(transfer_snapshot(transfer["transfer_group"]), snapshot)

    def test_member_permissions_for_manual_and_transfer_history(self):
        self.client.post(
            "/api/users", json={"username": "member", "password": "password-member"}
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-member"},
        )
        user = self.client.get("/api/auth/me").json()["id"]
        self.make_accounts()
        for transfer in (False, True):
            original = self.create(transfer=transfer)
            path = (
                f"/api/accounts/transfers/{original['transfer_group']}"
                if transfer
                else f"{self.path}/{original['id']}"
            )
            self.assertEqual(self.client.delete(path).status_code, 403)
            self.run_command("undo")
            self.run_command("redo")
            update_user(user, {"can_delete": True})
            self.assertEqual(self.client.delete(path).status_code, 204)
            self.run_command("undo")
            update_user(user, {"can_delete": False})
            self.assertEqual(self.command("redo").status_code, 403)
            self.assertFalse(self.state()["can_redo"])

    def test_foreign_user_cannot_modify_delete_transfer_or_recover_action(self):
        row = self.create()
        transfer = self.create(transfer=True)
        action = self.state()["undo_action"]["id"]
        self.client.post(
            "/api/users",
            json={
                "username": "other",
                "password": "password-other",
                "can_delete": True,
            },
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-other"}
        )
        other = self.client.get("/api/auth/me").json()["id"]
        update_user(other, {"can_delete": True})
        self.assertEqual(
            self.client.patch(
                f"{self.path}/{row['id']}", json={"amount": 1}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/accounts/transfers/{transfer['transfer_group']}"
            ).status_code,
            404,
        )
        self.assertEqual(self.client.post(self.path, json=self.body).status_code, 404)
        self.assertEqual(
            self.client.post(
                "/api/accounts/transfers", json=self.transfer_body
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                "/api/history/undo",
                json={
                    "action_id": action,
                    "expected_revision": self.state()["revision"],
                },
                headers={"Idempotency-Key": "foreign"},
            ).status_code,
            404,
        )
        self.assertEqual(self.state()["actions"], [])

    def test_concurrent_transfers_same_key_and_distinct_keys_same_revision(self):
        for same_key in (True, False):
            with self.subTest(same_key=same_key):
                headers = self.headers()
                barrier = Barrier(2)

                def submit(index):
                    client = TestClient(app)
                    try:
                        client.cookies.update(self.client.cookies)
                        request_headers = {
                            **headers,
                            "Idempotency-Key": headers["Idempotency-Key"]
                            if same_key
                            else str(index),
                        }
                        barrier.wait(timeout=5)
                        return client.post(
                            "/api/accounts/transfers",
                            json=self.transfer_body,
                            headers=request_headers,
                        )
                    finally:
                        client.close()

                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = [pool.submit(submit, index) for index in range(2)]
                    responses = [future.result(timeout=20) for future in futures]
                self.assertEqual(
                    sorted(r.status_code for r in responses),
                    [200, 200] if same_key else [200, 409],
                )
                if same_key:
                    self.assertEqual(responses[0].json(), responses[1].json())
                self.assertEqual(self.balances(), [876.55, 323.45])
                self.run_command("undo")

    def test_preexisting_manual_and_transfer_records_are_recoverable(self):
        manual = insert_movement(self.accounts[0], self.body)
        group = str(uuid4())
        for account, amount in zip(self.accounts, [-10, 10]):
            insert_movement(
                account,
                {
                    **self.body,
                    "amount": amount,
                    "tax": 0,
                    "category": "giroconto",
                    "transfer_group": group,
                },
            )
        snapshots = (
            comparable_snapshot(movement_snapshot(manual["id"])),
            comparable_snapshot(transfer_snapshot(group)),
        )
        self.assertEqual(self.state()["actions"], [])
        self.assertEqual(
            self.client.patch(
                f"{self.path}/{manual['id']}", json={"amount": 75}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.delete(f"/api/accounts/transfers/{group}").status_code, 204
        )
        self.run_command("undo")
        self.run_command("undo")
        self.assertEqual(
            comparable_snapshot(movement_snapshot(manual["id"])), snapshots[0]
        )
        self.assertEqual(comparable_snapshot(transfer_snapshot(group)), snapshots[1])

    def test_mixed_operations_movements_and_transfers_and_derived_rejection(self):
        portfolio = self.client.post(
            "/api/portfolios",
            json={"name": "Reale", "kind": "real", "account_id": self.accounts[0]},
        ).json()["id"]
        card = insert_instrument_card(
            {
                "primary_identifier": "IT0005425233",
                "primary_identifier_type": "isin",
                "instrument_type": "bond",
                "isin": "IT0005425233",
                "name": "Bond",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "quotation_mode": "clean",
                "status": "active",
            }
        )["id"]
        response = self.client.post(
            f"/api/portfolios/{portfolio}/transactions",
            json={
                "card_id": card,
                "type": "buy",
                "trade_date": "2026-01-05",
                "quantity": 100,
                "price": 98,
                "accrued_interest": 1,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        derived = self.client.get(self.path).json()["results"][0]
        state = self.state()
        self.assertEqual(
            self.client.patch(
                f"{self.path}/{derived['id']}", json={"amount": 1}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.delete(f"{self.path}/{derived['id']}").status_code, 400
        )
        self.assertEqual(self.state(), state)
        self.create()
        self.create(transfer=True)
        self.assertEqual(
            [row["kind"] for row in self.state()["actions"]],
            ["transfer", "movement", "transaction"],
        )
        balances = self.balances()
        for _ in range(3):
            self.run_command("undo")
        self.assertEqual(self.balances(), [1000, 200])
        for _ in range(3):
            self.run_command("redo")
        self.assertEqual(self.balances(), balances)
        self.assertEqual(
            comparable_snapshot(movement_snapshot(derived["id"]))[0]["amount"], -99
        )
