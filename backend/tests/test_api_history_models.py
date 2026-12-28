"""Salvataggi e recupero dei modelli attraverso le API e il gestore ordinario."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from _api_support import ApiTestCase, HistoryApi
from app.db import history as history_db
from app.db.connection import get_connection
from app.db.history_models import model_snapshot
from app.db.instrument_cards import delete_instrument_card, insert_instrument_card
from app.db.users import update_user
from app.main import app
from app.services.transaction_history import comparable_snapshot


class HistoryModelApiTests(HistoryApi, ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.user_id = self.client.get("/api/auth/me").json()["id"]
        self.cards = [
            insert_instrument_card(
                {
                    "primary_identifier": f"TEST{index}",
                    "primary_identifier_type": "ticker",
                    "instrument_type": "stock",
                    "name": f"Strumento {index}",
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
            for index in range(3)
        ]
        self.model_id = self.create_model()
        self.path = f"/api/portfolios/{self.model_id}"

    def create_model(self, **overrides):
        response = self.client.post(
            "/api/portfolios",
            json={
                "name": "Modello",
                "description": "Descrizione privata",
                "kind": "portfolio",
                "allocation_mode": "shares",
                "rebalancing": "daily",
                "positions": [
                    {"card_id": self.cards[0], "shares": 10, "weight_pct": 60},
                    {"card_id": self.cards[1], "shares": 20, "weight_pct": 40},
                ],
                **overrides,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    def save(self, body, **kwargs):
        response = self.client.patch(self.path, json=body, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def snapshot(self, model_id=None):
        return comparable_snapshot(model_snapshot(model_id or self.model_id))

    def full_edit(self):
        return {
            "name": "Nuovo modello",
            "description": "Nuova descrizione privata",
            "allocation_mode": "weight",
            "rebalancing": "quarterly",
            "positions": [
                {
                    "card_id": self.cards[1],
                    "shares": 25,
                    "weight_pct": 35,
                    "enabled": False,
                },
                {
                    "card_id": self.cards[2],
                    "shares": 45,
                    "weight_pct": 65,
                    "enabled": True,
                },
            ],
        }

    def test_whole_save_is_one_action_and_restores_all_fields_and_position_identities(
        self,
    ):
        original = self.snapshot()
        self.save(self.full_edit())
        modified = self.snapshot()
        state = self.state()
        self.assertEqual(len(state["actions"]), 1)
        self.assertEqual(state["undo_action"]["kind"], "model")
        self.assertIn("Nuovo modello", state["undo_action"]["label"])
        self.assertNotIn("privata", str(state))
        for _ in range(2):
            result = self.run_command("undo")
            self.assertEqual(self.snapshot(), original)
            self.assertEqual(result["resources"]["portfolio_ids"], [self.model_id])
            self.assertCountEqual(result["resources"]["card_ids"], self.cards)
            self.run_command("redo")
            self.assertEqual(self.snapshot(), modified)

    def test_consecutive_edits_including_empty_positions_restore_in_order(self):
        states = [self.snapshot()]
        for body in (
            self.full_edit(),
            {"positions": []},
            {"name": "Solo nome", "description": None, "rebalancing": "none"},
        ):
            self.save(body)
            states.append(self.snapshot())
        for expected in reversed(states[:-1]):
            self.run_command("undo")
            self.assertEqual(self.snapshot(), expected)
        for expected in states[1:]:
            self.run_command("redo")
            self.assertEqual(self.snapshot(), expected)

    def test_benchmark_save_forces_weight_mode_even_without_kind_and_noop_preserves_redo(
        self,
    ):
        self.model_id = self.create_model(kind="benchmark")
        self.path = f"/api/portfolios/{self.model_id}"
        original = self.snapshot()
        self.save(
            {
                "name": "Benchmark nuovo",
                "allocation_mode": "shares",
                "rebalancing": "yearly",
            }
        )
        self.assertEqual(self.snapshot()["model"]["allocation_mode"], "weight")
        self.assertIn("benchmark", self.state()["undo_action"]["label"])
        self.run_command("undo")
        self.assertEqual(self.snapshot(), original)
        before = self.state()
        self.save({"allocation_mode": "shares"})
        self.assertEqual(self.state(), before)
        self.run_command("redo")
        self.assertEqual(self.snapshot()["model"]["rebalancing"], "yearly")

    def test_noop_ignores_position_order_generated_ids_and_normalized_numbers(self):
        self.save(self.full_edit())
        self.run_command("undo")
        before, snapshot = self.state(), model_snapshot(self.model_id)
        self.save(
            {
                "name": "Modello",
                "kind": "portfolio",
                "positions": [
                    {
                        "id": "ignored-id",
                        "created_at": "ignored",
                        "card_id": self.cards[1],
                        "shares": "20.0",
                        "weight_pct": "40",
                    },
                    {
                        "card_id": self.cards[0],
                        "shares": 10.0,
                        "weight_pct": 60,
                        "enabled": True,
                    },
                ],
            }
        )
        self.save({"positions": None})
        self.save({})
        self.assertEqual(self.state(), before)
        self.assertEqual(model_snapshot(self.model_id), snapshot)

    def test_invalid_saves_preserve_data_redo_and_do_not_claim_key(self):
        self.save({"name": "Modificato"})
        self.run_command("undo")
        before, snapshot, headers = (
            self.state(),
            model_snapshot(self.model_id),
            self.headers(),
        )
        for body, status in [
            ({"name": "   "}, 400),
            ({"positions": [{"card_id": "missing"}]}, 400),
            (
                {"positions": [{"card_id": self.cards[0]}, {"card_id": self.cards[0]}]},
                400,
            ),
            ({"positions": [{"card_id": self.cards[0], "weight_pct": -1}]}, 422),
            ({"allocation_mode": None}, 400),
            ({"rebalancing": None}, 400),
            ({"kind": None}, 400),
        ]:
            response = self.client.patch(self.path, json=body, headers=headers)
            self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(self.state(), before)
        self.assertEqual(model_snapshot(self.model_id), snapshot)
        self.save({"name": "Corretto"}, headers=headers)
        self.assertFalse(self.state()["can_redo"])

    def test_retry_after_undo_and_clear_returns_original_response_without_reapplying(
        self,
    ):
        headers = self.headers()
        response = self.save(self.full_edit(), headers=headers)
        self.run_command("undo")
        before, snapshot = self.state(), model_snapshot(self.model_id)
        self.assertEqual(self.save(self.full_edit(), headers=headers), response)
        self.assertEqual(self.state(), before)
        self.assertEqual(model_snapshot(self.model_id), snapshot)
        cleared = self.client.post(
            "/api/history/clear",
            json={"expected_revision": before["revision"]},
            headers={"Idempotency-Key": "clear"},
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(self.save(self.full_edit(), headers=headers), response)
        self.assertEqual(model_snapshot(self.model_id), snapshot)
        self.assertEqual(self.state()["actions"], [])

    def test_fingerprint_includes_raw_body_path_and_revision(self):
        other = self.create_model(name="Altro")
        headers = self.headers()
        body = {"positions": [{"card_id": self.cards[0], "shares": 15}]}
        self.save(body, headers=headers)
        for changed in (
            {**body, "ignored": "different"},
            {"positions": [{"card_id": self.cards[0], "shares": "15"}]},
        ):
            self.assert_conflict(
                self.client.patch(self.path, json=changed, headers=headers),
                "idempotency_key_reused",
            )
        self.assert_conflict(
            self.client.patch(f"/api/portfolios/{other}", json=body, headers=headers),
            "idempotency_key_reused",
        )
        self.assert_conflict(
            self.client.patch(
                self.path,
                json=body,
                headers={
                    **headers,
                    "X-History-Revision": str(self.state()["revision"]),
                },
            ),
            "idempotency_key_reused",
        )

    def test_stale_revision_and_bad_headers_write_nothing(self):
        headers = self.headers()
        self.save({"name": "Nuovo"})
        before, snapshot = self.state(), model_snapshot(self.model_id)
        self.assert_conflict(
            self.client.patch(self.path, json={"name": "Vecchio"}, headers=headers),
            "history_changed",
        )
        for header in (
            {"X-History-Revision": "-1"},
            {"X-History-Revision": "invalid"},
            {"Idempotency-Key": ""},
        ):
            self.assertEqual(
                self.client.patch(
                    self.path, json={"name": "Vecchio"}, headers=header
                ).status_code,
                422,
            )
        self.assertEqual(self.state(), before)
        self.assertEqual(model_snapshot(self.model_id), snapshot)

    def test_kind_transitions_are_external_changes_and_block_old_undo(self):
        self.save({"name": "Uno"})
        self.save({"name": "Due"})
        self.run_command("undo")
        before = self.state()
        self.save({"kind": "benchmark", "name": "Benchmark"})
        after = self.state()
        self.assertEqual(after["revision"], before["revision"] + 1)
        self.assertFalse(after["can_redo"])
        self.assertEqual(len(after["actions"]), 1)
        self.assert_conflict(self.command("undo"), "history_dependency_conflict")
        self.save({"kind": "real"})
        self.assert_conflict(self.command("undo"), "history_dependency_conflict")
        self.assertEqual(len(self.state()["actions"]), 1)

    def test_uncovered_fields_in_same_save_do_not_create_partial_action(self):
        account = self.client.post("/api/accounts", json={"name": "Conto"}).json()["id"]
        self.save({"name": "Uno"})
        self.run_command("undo")
        before = self.state()
        self.save({"account_id": account, "name": "Con conto"})
        self.assertEqual(self.state()["revision"], before["revision"] + 1)
        self.assertEqual(self.state()["actions"], [])
        self.assertEqual(self.client.get(self.path).json()["account_id"], account)

    def test_creation_and_deletion_are_not_recoverable_actions(self):
        self.assertEqual(self.state()["actions"], [])
        self.save({"name": "Nuovo"})
        self.run_command("undo")
        self.create_model(name="Altro")
        self.assertEqual(self.state()["actions"], [])
        self.save({"name": "Ultimo"})
        self.assertEqual(self.client.delete(self.path).status_code, 204)
        self.assertFalse(self.state()["can_undo"])
        self.assertEqual(self.command("undo").status_code, 404)
        self.assertIsNone(model_snapshot(self.model_id))

    def test_uncovered_changes_preserve_unrelated_compatible_undo(self):
        account = self.client.post("/api/accounts", json={"name": "Conto"}).json()["id"]
        self.save({"name": "Nuovo"})
        self.save({"account_id": account})
        self.run_command("undo")
        detail = self.client.get(self.path).json()
        self.assertEqual(detail["name"], "Modello")
        self.assertEqual(detail["account_id"], account)

    def test_missing_removed_instrument_blocks_whole_restore(self):
        self.save(self.full_edit())
        snapshot = self.snapshot()
        # La scheda rimossa non è più referenziata dalle posizioni correnti.
        delete_instrument_card(self.cards[0])
        self.assertFalse(self.state()["can_undo"])
        self.assert_conflict(self.command("undo"), "history_dependency_conflict")
        self.assertEqual(self.snapshot(), snapshot)

    def test_missing_disabled_instrument_is_still_a_dependency(self):
        self.save(self.full_edit())
        delete_instrument_card(self.cards[1])
        snapshot = self.snapshot()
        self.assertFalse(self.state()["can_undo"])
        self.assert_conflict(self.command("undo"), "history_dependency_conflict")
        self.assertEqual(self.snapshot(), snapshot)

    def test_changes_to_instrument_name_or_quote_do_not_block_recovery(self):
        from app.db.cache import upsert_prices

        self.save(self.full_edit())
        after = self.snapshot()
        with get_connection() as connection:
            connection.execute(
                "UPDATE instrument_cards SET name = 'Rinominato' WHERE id = ?",
                (self.cards[0],),
            )
        upsert_prices(
            "yahoo",
            "TEST0",
            [
                {
                    "trade_date": "2026-01-05",
                    "close": 123.0,
                    "adj_close": 123.0,
                    "fetched_at": "2026-01-06T00:00:00+00:00",
                }
            ],
        )
        with (
            patch(
                "app.services.portfolios.resolve_latest_price",
                side_effect=AssertionError("prezzi"),
            ),
            patch(
                "app.services.portfolios.convert_to_eur",
                side_effect=AssertionError("cambi"),
            ),
        ):
            self.run_command("undo")
            self.run_command("redo")
        self.assertEqual(self.snapshot(), after)

    def test_changed_position_or_model_field_is_a_state_conflict(self):
        self.save(self.full_edit())
        with get_connection() as connection:
            connection.execute(
                "UPDATE portfolio_positions SET shares = 99 WHERE portfolio_id = ?",
                (self.model_id,),
            )
        snapshot = self.snapshot()
        self.assert_conflict(self.command("undo"), "history_state_conflict")
        self.assertEqual(self.snapshot(), snapshot)

    def test_position_identity_collision_with_another_model_blocks_restore(self):
        other = self.create_model(name="Altro")
        original = self.snapshot()
        self.save(self.full_edit())
        with get_connection() as connection:
            connection.execute(
                "UPDATE portfolio_positions SET id = ? WHERE id = ?",
                (
                    original["positions"][0]["id"],
                    self.snapshot(other)["positions"][0]["id"],
                ),
            )
        snapshot, other_snapshot = self.snapshot(), self.snapshot(other)
        self.assert_conflict(self.command("undo"), "history_state_conflict")
        self.assertEqual(self.snapshot(), snapshot)
        self.assertEqual(self.snapshot(other), other_snapshot)

    def test_second_position_restore_failure_rolls_back_fields_positions_and_history(
        self,
    ):
        original = self.snapshot()
        self.save(self.full_edit())
        before, snapshot = self.state(), model_snapshot(self.model_id)
        with get_connection() as connection:
            connection.execute(
                f"CREATE TRIGGER fail_restore BEFORE INSERT ON portfolio_positions WHEN NEW.id = '{original['positions'][1]['id']}' BEGIN SELECT RAISE(ABORT, 'posizione'); END"
            )
        self.assertEqual(self.command("undo").status_code, 500)
        self.assertEqual(self.state(), before)
        self.assertEqual(model_snapshot(self.model_id), snapshot)
        with get_connection() as connection:
            connection.execute("DROP TRIGGER fail_restore")
        self.run_command("undo")
        self.assertEqual(self.snapshot(), original)

    def test_save_and_restore_receipt_failures_roll_back_everything(self):
        for function in ("append_action", "insert_receipt"):
            before, snapshot, headers = (
                self.state(),
                model_snapshot(self.model_id),
                self.headers(),
            )
            with patch.object(history_db, function, side_effect=RuntimeError("disco")):
                self.assertEqual(
                    self.client.patch(
                        self.path, json=self.full_edit(), headers=headers
                    ).status_code,
                    500,
                )
            self.assertEqual(self.state(), before)
            self.assertEqual(model_snapshot(self.model_id), snapshot)
        self.save(self.full_edit())
        before, snapshot = self.state(), model_snapshot(self.model_id)
        with patch.object(
            history_db, "insert_receipt", side_effect=RuntimeError("disco")
        ):
            self.assertEqual(self.command("undo").status_code, 500)
        self.assertEqual(self.state(), before)
        self.assertEqual(model_snapshot(self.model_id), snapshot)

    def test_second_position_save_failure_and_external_invalidation_failure_roll_back(
        self,
    ):
        import app.db.portfolios as portfolios_db

        original, before = model_snapshot(self.model_id), self.state()
        real_insert, count = portfolios_db._insert_position, 0

        def fail_second(*args):
            nonlocal count
            count += 1
            if count == 2:
                raise RuntimeError("seconda posizione")
            return real_insert(*args)

        with patch.object(portfolios_db, "_insert_position", side_effect=fail_second):
            self.assertEqual(
                self.client.patch(self.path, json=self.full_edit()).status_code, 500
            )
        self.assertEqual(model_snapshot(self.model_id), original)
        self.assertEqual(self.state(), before)
        with patch.object(
            history_db, "invalidate_redo", side_effect=RuntimeError("registro")
        ):
            self.assertEqual(
                self.client.patch(self.path, json={"kind": "benchmark"}).status_code,
                500,
            )
        self.assertEqual(model_snapshot(self.model_id), original)
        self.assertEqual(self.state(), before)

    def test_member_without_delete_permission_can_restore_edits_and_foreign_actions_stay_private(
        self,
    ):
        self.save(self.full_edit())
        foreign_action = self.state()["undo_action"]["id"]
        foreign_path = self.path
        self.client.post(
            "/api/users", json={"username": "member", "password": "password-member"}
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-member"},
        )
        self.assertEqual(
            self.client.patch(foreign_path, json={"name": "Altro"}).status_code, 404
        )
        response = self.client.post(
            "/api/history/undo",
            json={
                "action_id": foreign_action,
                "expected_revision": self.state()["revision"],
            },
            headers={"Idempotency-Key": "foreign"},
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.state()["actions"], [])
        self.model_id = self.create_model()
        self.path = f"/api/portfolios/{self.model_id}"
        before = self.snapshot()
        self.save(self.full_edit())
        self.assertEqual(self.client.delete(self.path).status_code, 403)
        self.run_command("undo")
        self.assertEqual(self.snapshot(), before)
        self.run_command("redo")
        member = self.client.get("/api/auth/me").json()["id"]
        state = self.state()
        update_user(member, {"is_active": False})
        response = self.client.post(
            "/api/history/undo",
            json={
                "action_id": state["undo_action"]["id"],
                "expected_revision": state["revision"],
            },
            headers={"Idempotency-Key": "inactive"},
        )
        self.assertEqual(response.status_code, 401)

    def test_concurrent_saves_same_key_and_same_revision(self):
        for same_key in (True, False):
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
                        else str(uuid4()),
                    }
                    barrier.wait(timeout=5)
                    return client.patch(
                        self.path, json=self.full_edit(), headers=request_headers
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
            self.assertEqual(len(self.state()["actions"]), 1)
            self.run_command("undo")

    def test_model_restore_does_not_change_real_portfolios_that_reference_it(self):
        self.save({"allocation_mode": "weight"})
        account = self.client.post(
            "/api/accounts", json={"name": "Conto", "opening_balance": 1000}
        ).json()["id"]
        real = self.create_model(
            name="Reale", kind="real", positions=[], account_id=account
        )
        response = self.client.patch(
            f"/api/portfolios/{real}",
            json={
                "model_portfolio_id": self.model_id,
                "benchmark_portfolio_id": self.model_id,
                "pac_amount": 100,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        response = self.client.post(
            f"/api/portfolios/{real}/transactions",
            json={
                "card_id": self.cards[0],
                "type": "buy",
                "trade_date": "2026-01-05",
                "quantity": 2,
                "price": 10,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        from app.db.history_transactions import transaction_snapshot

        operation = transaction_snapshot(response.json()["id"])
        real_before = self.client.get(f"/api/portfolios/{real}").json()
        self.save(self.full_edit())
        self.run_command("undo")
        self.run_command("redo")
        self.assertEqual(self.client.get(f"/api/portfolios/{real}").json(), real_before)
        self.assertEqual(transaction_snapshot(response.json()["id"]), operation)
        self.assertEqual(
            self.client.get(f"/api/accounts/{account}").json()["balance"], 980
        )

    def test_mixed_model_movement_transfer_transaction_sequence(self):
        account_ids = [
            self.client.post(
                "/api/accounts", json={"name": str(i), "opening_balance": 1000}
            ).json()["id"]
            for i in range(2)
        ]
        real = self.create_model(kind="real", positions=[], account_id=account_ids[0])
        before = self.snapshot()
        self.save(self.full_edit())
        self.assertEqual(
            self.client.post(
                f"/api/accounts/{account_ids[0]}/movements",
                json={"movement_date": "2026-01-05", "amount": 20},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/accounts/transfers",
                json={
                    "from_account_id": account_ids[0],
                    "to_account_id": account_ids[1],
                    "movement_date": "2026-01-05",
                    "amount": 30,
                },
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                f"/api/portfolios/{real}/transactions",
                json={
                    "card_id": self.cards[0],
                    "type": "buy",
                    "trade_date": "2026-01-05",
                    "quantity": 2,
                    "price": 10,
                },
            ).status_code,
            200,
        )
        self.assertEqual(
            [action["kind"] for action in self.state()["actions"]],
            ["transaction", "transfer", "movement", "model"],
        )
        for _ in range(4):
            self.run_command("undo")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(
            [
                self.client.get(f"/api/accounts/{account}").json()["balance"]
                for account in account_ids
            ],
            [1000, 1000],
        )
        for _ in range(4):
            self.run_command("redo")
        self.assertEqual(
            [
                self.client.get(f"/api/accounts/{account}").json()["balance"]
                for account in account_ids
            ],
            [970, 1030],
        )

    def test_category_model_save_undo_redo_and_reorder(self):
        self.model_id = self.create_model(
            construction_mode="categories",
            allocation_mode="weight",
            categories=[{"id": "equity", "name": "Azionario", "weight_pct": 100}],
            positions=[
                {
                    "card_id": self.cards[0],
                    "category_id": "equity",
                    "relative_weight_pct": 60,
                    "sort_order": 0,
                },
                {
                    "card_id": self.cards[1],
                    "category_id": "equity",
                    "relative_weight_pct": 40,
                    "sort_order": 1,
                },
            ],
        )
        self.path = f"/api/portfolios/{self.model_id}"
        original = self.snapshot()
        detail = self.client.get(self.path).json()
        detail["positions"][0]["sort_order"] = 1
        detail["positions"][1]["sort_order"] = 0
        detail["positions"][0]["relative_weight_pct"] = 20
        detail["categories"][0]["name"] = "Azioni globali"
        saved = self.save(
            {key: detail[key] for key in ("positions", "categories")},
            headers=self.headers(),
        )
        self.assertEqual(saved["positions"][0]["card_id"], self.cards[1])
        self.assertAlmostEqual(saved["positions"][0]["weight_pct"], 100 * 40 / 60)
        # Il nome della categoria e' quello del catalogo, non quello inviato.
        self.assertEqual(saved["categories"][0]["name"], "Azionario")
        changed = self.snapshot()
        self.run_command("undo")
        self.assertEqual(self.snapshot(), original)
        self.run_command("redo")
        self.assertEqual(self.snapshot(), changed)
        # Reposting the displayed derived weights is a no-op.
        before_revision = self.state()["revision"]
        self.save(
            {"positions": saved["positions"], "categories": saved["categories"]},
            headers=self.headers(),
        )
        self.assertEqual(self.state()["revision"], before_revision)

    def test_category_model_incomplete_and_validation_boundaries(self):
        self.model_id = self.create_model(
            construction_mode="categories",
            allocation_mode="weight",
            categories=[{"id": "bonds", "name": "Bond", "weight_pct": 100}],
            positions=[],
        )
        self.path = f"/api/portfolios/{self.model_id}"
        detail = self.client.get(self.path).json()
        self.assertFalse(detail["allocation_complete"])
        response = self.client.get(self.path + "/composition")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Modello incompleto", response.text)
        for body in [
            {"construction_mode": "instruments"},
            {"allocation_mode": "shares"},
            {
                "categories": [
                    {"id": "x", "name": "Ciclo", "parent_id": "x", "weight_pct": 100}
                ]
            },
            {
                "positions": [
                    {
                        "card_id": self.cards[0],
                        "category_id": "missing",
                        "relative_weight_pct": 100,
                    }
                ]
            },
            {
                "positions": [
                    {
                        "card_id": self.cards[0],
                        "category_id": "bonds",
                        "relative_weight_pct": 50,
                    }
                ]
                * 2
            },
        ]:
            response = self.client.patch(self.path, json=body)
            self.assertEqual(response.status_code, 400, response.text)
        response = self.client.patch(
            self.path,
            json={"categories": [{"id": "bonds", "name": "Bond", "weight_pct": 101}]},
        )
        self.assertEqual(response.status_code, 422)
