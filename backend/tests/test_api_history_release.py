"""Collaudo del backup con tutti i gestori reali e un ramo redo pendente."""

import shutil
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import _temp
from _api_support import ApiTestCase
from app.db import history as history_db
from app.db.connection import get_connection
from app.db.history_models import model_snapshot
from app.db.history_movements import movement_snapshot, transfer_snapshot
from app.db.history_transactions import transaction_snapshot
from app.db.instrument_cards import insert_instrument_card
from app.db.schema import init_db
from app.services.backups import BackupService
from app.services.transaction_history import comparable_snapshot


class HistoryReleaseApiTests(ApiTestCase):
    def request(self, method, path, **kwargs):
        response = self.client.request(method, f"/api{path}", **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def state(self):
        return self.request("GET", "/history")

    def command(self, direction):
        state = self.state()
        return self.request(
            "POST",
            f"/history/{direction}",
            json={
                "action_id": state[f"{direction}_action"]["id"],
                "expected_revision": state["revision"],
            },
            headers={"Idempotency-Key": str(uuid4())},
        )

    def seed_history(self):
        self.setup_and_login()
        self.now = history_db.utc_now()
        self.accounts = [
            self.request(
                "POST", "/accounts", json={"name": name, "opening_balance": 10000}
            )["id"]
            for name in ("Principale", "Riserva")
        ]
        card = insert_instrument_card(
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
        real = self.request(
            "POST",
            "/portfolios",
            json={
                "name": "Reale",
                "kind": "real",
                "account_id": self.accounts[0],
            },
        )["id"]
        self.model = self.request(
            "POST",
            "/portfolios",
            json={
                "name": "Modello",
                "kind": "portfolio",
                "allocation_mode": "weight",
                "positions": [{"card_id": card, "weight_pct": 100}],
            },
        )["id"]
        self.original_model = comparable_snapshot(model_snapshot(self.model))
        self.transaction = self.request(
            "POST",
            f"/portfolios/{real}/transactions",
            json={
                "card_id": card,
                "type": "buy",
                "trade_date": "2026-01-05",
                "quantity": 1000,
                "price": 98,
                "fees": 2,
                "accrued_interest": 12.5,
            },
        )["id"]
        self.movement_path = f"/accounts/{self.accounts[0]}/movements"
        self.movement_body = {
            "movement_date": "2026-01-05",
            "amount": 74,
            "tax": 26,
            "description": "Privato",
        }
        self.movement_headers = {
            "Idempotency-Key": "saved-in-backup",
            "X-History-Revision": str(self.state()["revision"]),
        }
        self.movement_response = self.request(
            "POST",
            self.movement_path,
            json=self.movement_body,
            headers=self.movement_headers,
        )
        self.movement = self.movement_response["id"]
        self.transfer = self.request(
            "POST",
            "/accounts/transfers",
            json={
                "from_account_id": self.accounts[0],
                "to_account_id": self.accounts[1],
                "movement_date": "2026-01-05",
                "amount": 123.45,
            },
        )["transfer_group"]
        self.request(
            "PATCH",
            f"/portfolios/{self.model}",
            json={
                "name": "Modello modificato",
                "allocation_mode": "shares",
                "positions": [{"card_id": card, "shares": 7}],
            },
        )
        self.applied = self.snapshot()
        self.command("undo")  # Il backup contiene tre azioni applicate e una annullata.
        self.before = self.snapshot()

    def snapshot(self):
        return comparable_snapshot(
            {
                "transaction": transaction_snapshot(self.transaction),
                "movement": movement_snapshot(self.movement),
                "transfer": transfer_snapshot(self.transfer),
                "model": model_snapshot(self.model),
                "balances": [
                    self.request("GET", f"/accounts/{account}")["balance"]
                    for account in self.accounts
                ],
            }
        )

    def restore(self):
        before_state = self.state()
        with get_connection() as connection:
            before_dump = list(connection.iterdump())
        backup = BackupService().create()
        restored = self.test_dir / "restored"
        restored.mkdir()
        shutil.copy2(
            Path(backup.directory) / backup.filename, restored / "market_cache.sqlite3"
        )
        self.enterContext(
            _temp.overridden_settings(
                data_dir=restored, db_path=restored / "market_cache.sqlite3"
            )
        )
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("PRAGMA integrity_check").fetchone()[0], "ok"
            )
            self.assertEqual(
                connection.execute("PRAGMA foreign_key_check").fetchall(), []
            )
            self.assertEqual(list(connection.iterdump()), before_dump)
        init_db()
        self.client.cookies.clear()
        self.request(
            "POST",
            "/auth/login",
            json={"username": "tester", "password": "password-sicura"},
        )
        self.assertEqual(self.state(), before_state)
        self.assertEqual(self.snapshot(), self.before)

    def test_restored_history_replays_receipts_and_all_four_handlers(self):
        self.seed_history()
        self.restore()
        state = self.state()
        self.assertEqual(
            {action["kind"] for action in state["actions"]},
            {"transaction", "movement", "transfer", "model"},
        )
        replay = self.request(
            "POST",
            self.movement_path,
            json=self.movement_body,
            headers=self.movement_headers,
        )
        self.assertEqual(replay, self.movement_response)
        self.assertEqual(self.state(), state)
        self.assertEqual(self.snapshot(), self.before)
        self.command("redo")
        self.assertEqual(self.snapshot(), self.applied)
        for _ in range(4):
            self.command("undo")
        empty = self.snapshot()
        self.assertIsNone(empty["transaction"])
        self.assertIsNone(empty["movement"])
        self.assertIsNone(empty["transfer"])
        self.assertEqual(empty["model"], self.original_model)
        self.assertEqual(empty["balances"], [10000, 10000])
        for _ in range(4):
            self.command("redo")
        self.assertEqual(self.snapshot(), self.applied)

    def test_restored_startup_expires_receipts_and_history_without_changing_data(self):
        self.seed_history()
        self.restore()
        revision = self.state()["revision"]
        with patch.object(
            history_db, "utc_now", return_value=self.now + timedelta(hours=25)
        ):
            init_db()
            self.assertEqual(self.state()["revision"], revision)
            self.assertEqual(len(self.state()["actions"]), 4)
            with get_connection() as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) FROM mutation_receipts"
                    ).fetchone()[0],
                    0,
                )
        with patch.object(
            history_db, "utc_now", return_value=self.now + timedelta(days=31)
        ):
            init_db()
            state = self.state()
        self.assertEqual(state["actions"], [])
        self.assertGreater(state["revision"], revision)
        self.assertFalse(state["can_undo"])
        self.assertFalse(state["can_redo"])
        self.assertEqual(self.snapshot(), self.before)
