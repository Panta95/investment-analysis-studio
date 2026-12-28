"""API reali: nessun gestore di fixture, dalla scrittura ordinaria al recupero."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from fastapi.testclient import TestClient

from _api_support import ApiTestCase, HistoryApi
from app.db import history as history_db
from app.db.history_transactions import transaction_snapshot
from app.db.instrument_cards import insert_instrument_card
from app.db.users import update_user
from app.main import app
from app.services.transaction_history import comparable_snapshot


class HistoryTransactionApiTests(HistoryApi, ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.user_id = self.client.get("/api/auth/me").json()["id"]
        self.card_id = insert_instrument_card(
            {
                "primary_identifier": "IT0005425233",
                "primary_identifier_type": "isin",
                "instrument_type": "bond",
                "isin": "IT0005425233",
                "name": "Obbligazione",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "quotation_mode": "clean",
                "status": "active",
            }
        )["id"]
        self.make_portfolio()

    def make_portfolio(self):
        self.account_id = self.client.post(
            "/api/accounts", json={"name": "Conto", "opening_balance": 10000}
        ).json()["id"]
        self.portfolio_id = self.client.post(
            "/api/portfolios",
            json={"name": "Reale", "kind": "real", "account_id": self.account_id},
        ).json()["id"]
        self.path = f"/api/portfolios/{self.portfolio_id}/transactions"
        self.body = {
            "card_id": self.card_id,
            "type": "buy",
            "trade_date": "2026-01-05",
            "quantity": 1000,
            "price": 98,
            "accrued_interest": 12.5,
            "fees": 2,
        }

    def create(self, **kwargs):
        response = self.client.post(self.path, json=self.body, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_ordinary_client_records_action_and_restores_bond_cash_and_identity(self):
        original = self.create()
        before = comparable_snapshot(transaction_snapshot(original["id"]))
        state = self.state()
        self.assertTrue(state["can_undo"])
        self.assertEqual(state["undo_action"]["kind"], "transaction")
        self.assertIn("Reale", state["undo_action"]["label"])
        undo = self.command("undo")
        self.assertEqual(undo.status_code, 200, undo.text)
        self.assertIsNone(transaction_snapshot(original["id"]))
        self.assertEqual(
            self.client.get(f"/api/accounts/{self.account_id}").json()["balance"], 10000
        )
        redo = self.command("redo")
        self.assertEqual(redo.status_code, 200, redo.text)
        self.assertEqual(
            comparable_snapshot(transaction_snapshot(original["id"])), before
        )
        self.assertEqual(
            self.client.get(f"/api/accounts/{self.account_id}").json()["balance"],
            9005.5,
        )
        self.assertEqual(redo.json()["resources"]["portfolio_ids"], [self.portfolio_id])

    def test_create_retry_after_later_write_returns_original_response_without_duplicate(
        self,
    ):
        headers = self.headers("create")
        original = self.create(headers=headers)
        self.client.post("/api/accounts", json={"name": "Altro conto"})
        replay = self.create(headers=headers)
        self.assertEqual(replay, original)
        self.assertEqual(self.client.get(self.path).json()["total"], 1)
        self.assertEqual(len(self.state()["actions"]), 1)

    def test_patch_retry_after_undo_does_not_reapply_the_edit(self):
        original = self.create()
        path = f"{self.path}/{original['id']}"
        headers = self.headers("patch")
        first = self.client.patch(path, json={"price": 99}, headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(self.command("undo").status_code, 200)
        replay = self.client.patch(path, json={"price": 99}, headers=headers)
        self.assertEqual(replay.json(), first.json())
        self.assertEqual(
            transaction_snapshot(original["id"])["transaction"]["price"], 98
        )
        self.assertTrue(self.state()["can_redo"])

    def test_delete_retry_remains_204_and_does_not_create_an_extra_action(self):
        original = self.create()
        headers = self.headers("delete")
        path = f"{self.path}/{original['id']}"
        self.assertEqual(self.client.delete(path, headers=headers).status_code, 204)
        retry = self.client.delete(path, headers=headers)
        self.assertEqual(retry.status_code, 204)
        self.assertEqual(retry.content, b"")
        self.assertEqual(len(self.state()["actions"]), 2)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(
            transaction_snapshot(original["id"])["transaction"]["accrued_interest"],
            12.5,
        )

    def test_body_before_normalization_participates_in_fingerprint(self):
        headers = self.headers("fingerprint")
        self.create(headers=headers)
        for change in (
            {"price": 99},
            {"unused": "different"},
            {"fees_currency": "eur"},
        ):
            response = self.client.post(
                self.path, json={**self.body, **change}, headers=headers
            )
            self.assert_conflict(response, "idempotency_key_reused")

    def test_stale_revision_and_invalid_headers_write_nothing(self):
        headers = self.headers()
        self.create()
        self.assert_conflict(
            self.client.post(self.path, json=self.body, headers=headers),
            "history_changed",
        )
        for value in ("-1", "invalid"):
            response = self.client.post(
                self.path, json=self.body, headers={"X-History-Revision": value}
            )
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get(self.path).json()["total"], 1)

    def test_noop_and_failed_save_keep_redo_and_do_not_claim_key(self):
        original = self.create()
        path = f"{self.path}/{original['id']}"
        self.client.patch(path, json={"price": 99})
        self.command("undo")
        state = self.state()
        self.assertEqual(self.client.patch(path, json={"price": 98}).status_code, 200)
        headers = self.headers("failure")
        invalid = self.client.post(
            self.path,
            json={**self.body, "type": "sell", "quantity": 10000},
            headers=headers,
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.state(), state)
        self.create(headers=headers)
        self.assertFalse(self.state()["can_redo"])

    def test_new_insert_after_undo_discards_branch_and_old_retry_does_not_resurrect_it(
        self,
    ):
        headers = self.headers("first")
        original = self.create(headers=headers)
        self.command("undo")
        new = self.create()
        replay = self.create(headers=headers)
        self.assertEqual(replay, original)
        self.assertIsNone(transaction_snapshot(original["id"]))
        self.assertIsNotNone(transaction_snapshot(new["id"]))
        self.assertFalse(self.state()["can_redo"])
        self.assertEqual(len(self.state()["actions"]), 1)

    def test_other_users_cannot_edit_or_recover_transactions(self):
        original = self.create()
        action = self.state()["undo_action"]["id"]
        self.client.post(
            "/api/users", json={"username": "guest", "password": "password-guest"}
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "guest", "password": "password-guest"}
        )
        response = self.client.patch(
            f"{self.path}/{original['id']}", json={"price": 99}
        )
        self.assertEqual(response.status_code, 404)
        response = self.client.post(
            "/api/history/undo",
            json={"action_id": action, "expected_revision": self.state()["revision"]},
            headers={"Idempotency-Key": "foreign"},
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.state()["actions"], [])

    def test_member_can_undo_own_insert_and_permission_is_rechecked_before_redo_delete(
        self,
    ):
        self.client.post(
            "/api/users", json={"username": "member", "password": "password-member"}
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-member"},
        )
        user_id = self.client.get("/api/auth/me").json()["id"]
        self.make_portfolio()
        original = self.create()
        path = f"{self.path}/{original['id']}"
        self.assertEqual(self.client.delete(path).status_code, 403)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.command("redo").status_code, 200)
        update_user(user_id, {"can_delete": True})
        self.assertEqual(self.client.delete(path).status_code, 204)
        self.assertEqual(self.command("undo").status_code, 200)
        update_user(user_id, {"can_delete": False})
        self.assertEqual(self.command("redo").status_code, 403)
        self.assertIsNotNone(transaction_snapshot(original["id"]))

    def test_mutation_receipt_failure_rolls_back_actual_operation_and_movement(self):
        before = self.state()
        with patch.object(
            history_db, "insert_receipt", side_effect=RuntimeError("disco")
        ):
            response = self.client.post(
                self.path, json=self.body, headers=self.headers()
            )
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.client.get(self.path).json()["total"], 0)
        self.assertEqual(
            self.client.get(f"/api/accounts/{self.account_id}/movements").json()[
                "total"
            ],
            0,
        )

    def test_concurrent_creates_with_same_key_produce_one_operation(self):
        headers = self.headers("simultaneous")
        barrier = Barrier(2)

        def submit():
            client = TestClient(app)
            try:
                client.cookies.update(self.client.cookies)
                barrier.wait(timeout=5)
                return client.post(self.path, json=self.body, headers=headers)
            finally:
                client.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit) for _ in range(2)]
            responses = [future.result(timeout=15) for future in futures]
        self.assertEqual([r.status_code for r in responses], [200, 200])
        self.assertEqual(responses[0].json(), responses[1].json())
        self.assertEqual(self.client.get(self.path).json()["total"], 1)

    def test_regular_account_change_invalidates_redo_and_real_portfolio_change_conflicts(
        self,
    ):
        original = self.create()
        self.command("undo")
        state = self.state()
        self.client.patch(f"/api/accounts/{self.account_id}", json={"name": "Conto"})
        self.assertEqual(self.state(), state)
        self.client.patch(
            f"/api/accounts/{self.account_id}", json={"name": "Nuovo conto"}
        )
        self.assertFalse(self.state()["can_redo"])
        self.assertIsNone(transaction_snapshot(original["id"]))
        self.create()
        self.client.patch(
            f"/api/portfolios/{self.portfolio_id}", json={"account_id": None}
        )
        self.assert_conflict(self.command("undo"), "history_dependency_conflict")
