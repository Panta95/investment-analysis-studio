from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from _broker_import_support import BrokerImportFixture, cells, pdf, trade_row, xlsx
from app.db.connection import get_connection, transaction
from app.db.history_transactions import transaction_snapshot
from app.services.imports.service import document_path
from app.services.transaction_history import comparable_snapshot


class ClearImportsTests(BrokerImportFixture):
    def test_delete_one_draft_preserves_other_batches_and_allows_reupload(self):
        content = pdf([(20, 20, "Modello sconosciuto")])
        batch = self.upload(content, "errore.pdf")
        stale = self.preview(batch)
        document = stale["documents"][0]["id"]
        other = self.upload()
        other_before = self.preview(other)
        response = self.client.delete(f"/api/imports/{batch}")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["deleted_batches"], 1)
        self.assertEqual(response.json()["deleted_rows"], 1)
        self.assertEqual(response.json()["deleted_documents"], 1)
        self.assertFalse(document_path(self.user_id, document).exists())
        other_after = self.preview(other)
        self.assertEqual(other_after["rows"], other_before["rows"])
        self.assertEqual(other_after["documents"], other_before["documents"])
        self.assertEqual(self.commit(batch, stale).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/imports/{batch}").status_code, 404)
        reloaded = self.upload(content, "errore.pdf")
        self.assertNotEqual(reloaded, batch)
        self.assertEqual(len(self.preview(reloaded)["rows"]), 1)

    def test_delete_mixed_batch_preserves_transactions_balance_and_history(self):
        batch = self.upload()
        self.assertEqual(self.commit(batch).status_code, 200)
        self.upload(xlsx([trade_row(date="08/05/2025")]), batch=batch)
        other = self.upload(xlsx([trade_row(date="09/05/2025")]))
        before = self.transactions()
        snapshot = comparable_snapshot(transaction_snapshot(before[0]["id"]))
        balance = self.client.get(f"/api/accounts/{self.account}").json()["balance"]
        self.assertEqual(self.client.delete(f"/api/imports/{batch}").status_code, 200)
        self.assertEqual(self.transactions(), before)
        self.assertEqual(
            self.client.get(f"/api/accounts/{self.account}").json()["balance"], balance
        )
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.transactions(), [])
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(
            comparable_snapshot(transaction_snapshot(before[0]["id"])), snapshot
        )
        self.assertEqual(self.preview(other)["rows"][0]["status"], "ready")

    def test_delete_merged_destination_reactivates_surviving_draft(self):
        first = self.upload()
        later = self.upload(pdf(cells()), "detail.pdf")
        stale = self.preview(first)
        self.assertEqual(stale["rows"][0]["status"], "merged")
        self.assertEqual(self.client.delete(f"/api/imports/{later}").status_code, 200)
        restored = self.preview(first)
        self.assertEqual(restored["rows"][0]["status"], "ready")
        self.assertGreater(restored["rows"][0]["version"], stale["rows"][0]["version"])
        self.assertEqual(self.commit(first, stale).status_code, 409)
        self.assertEqual(self.commit(first).status_code, 200)
        self.assertEqual(len(self.transactions()), 1)

    def test_delete_merged_donor_preserves_combined_data(self):
        first = self.upload(pdf(cells()), "detail.pdf")
        later = self.upload()
        before = self.preview(later)
        self.assertEqual(self.client.delete(f"/api/imports/{first}").status_code, 200)
        self.assertEqual(self.preview(later)["rows"], before["rows"])
        self.assertEqual(self.commit(later).status_code, 200)
        self.assertEqual(self.transactions()[0]["amount_eur"], -1490.13)

    def test_delete_recorded_destination_does_not_make_donor_a_new_trade(self):
        first = self.upload()
        later = self.upload(pdf(cells()), "detail.pdf")
        self.assertEqual(self.commit(later).status_code, 200)
        before = self.transactions()
        self.assertEqual(self.client.delete(f"/api/imports/{later}").status_code, 200)
        self.assertEqual(self.preview(first)["rows"][0]["status"], "duplicate")
        self.assertEqual(self.commit(first).status_code, 409)
        self.assertEqual(self.transactions(), before)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.preview(first)["rows"][0]["status"], "ready")
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(self.preview(first)["rows"][0]["status"], "duplicate")

    def test_delete_conflicting_donor_removes_obsolete_comparison(self):
        first = self.upload(xlsx([trade_row(total="1491,13")]))
        later = self.upload(pdf(cells()), "detail.pdf")
        self.assertEqual(self.preview(later)["rows"][0]["status"], "incomplete")
        self.assertEqual(self.client.delete(f"/api/imports/{first}").status_code, 200)
        row = self.preview(later)["rows"][0]
        self.assertEqual(row["status"], "ready")
        self.assertNotIn("source_row_id", row["reconciliation"])
        self.assertEqual(self.commit(later).status_code, 200)

    def test_delete_batch_checks_ownership_and_authentication(self):
        batch = self.upload()
        self.client.post(
            "/api/users", json={"username": "other", "password": "password-sicura"}
        )
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-sicura"}
        )
        self.assertEqual(self.client.delete(f"/api/imports/{batch}").status_code, 404)
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.delete(f"/api/imports/{batch}").status_code, 401)
        with get_connection() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0], 1
            )

    def test_clear_keeps_transactions_movements_balances_and_history(self):
        batch = self.upload()
        self.assertEqual(self.commit(batch).status_code, 200)
        detail = self.upload(pdf(cells()), "detail.pdf")
        self.assertEqual(self.commit(detail).status_code, 200)
        self.upload(xlsx([trade_row(date="08/05/2025")]), "draft.xlsx")
        before = self.transactions()
        snapshot = transaction_snapshot(before[0]["id"])
        balance = self.client.get(f"/api/accounts/{self.account}").json()["balance"]
        with get_connection() as c:
            files = [
                document_path(self.user_id, r[0])
                for r in c.execute("SELECT id FROM import_documents")
            ]
        response = self.client.delete(self.path)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "deleted_batches": 3,
                "deleted_rows": 3,
                "deleted_documents": 3,
                "remaining_files": 0,
            },
        )
        self.assertEqual(self.client.get(self.path).json(), [])
        self.assertEqual(self.transactions(), before)
        self.assertEqual(transaction_snapshot(before[0]["id"]), snapshot)
        self.assertEqual(
            self.client.get(f"/api/accounts/{self.account}").json()["balance"], balance
        )
        self.assertTrue(all(not path.exists() for path in files))
        for table in ("import_batches", "import_rows", "import_documents"):
            with get_connection() as c:
                self.assertEqual(
                    c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0
                )
        # Both the enrichment and original purchase remain undoable, even though
        # their source rows no longer exist. Redo never resurrects the drafts.
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(len(self.transactions()), 1)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.transactions(), [])
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(
            comparable_snapshot(transaction_snapshot(before[0]["id"])),
            comparable_snapshot(snapshot),
        )
        self.assertEqual(self.client.get(self.path).json(), [])

    def test_scope_permissions_stale_clients_and_reupload(self):
        batch = self.upload()
        stale = self.preview(batch)
        self.assertEqual(self.commit(batch).status_code, 200)
        other = self.client.post(
            "/api/portfolios",
            json={"name": "Altro", "kind": "real", "account_id": self.account},
        ).json()["id"]
        self.path = f"/api/portfolios/{other}/imports"
        other_batch = self.upload()
        other_document = self.preview(other_batch)["documents"][0]["id"]
        self.path = f"/api/portfolios/{self.portfolio}/imports"
        self.assertEqual(self.client.delete(self.path).status_code, 200)
        self.assertEqual(self.client.delete(self.path).json()["deleted_batches"], 0)
        self.assertEqual(self.client.get(f"/api/imports/{batch}").status_code, 404)
        self.assertEqual(self.commit(batch, stale).status_code, 404)
        self.assertEqual(
            self.client.patch(
                f"/api/import-rows/{stale['rows'][0]['id']}",
                json={"version": stale["rows"][0]["version"]},
            ).status_code,
            404,
        )
        self.assertEqual(len(self.preview(other_batch)["rows"]), 1)
        self.assertTrue(document_path(self.user_id, other_document).exists())
        new_batch = self.upload()
        self.assertNotEqual(new_batch, batch)
        self.assertEqual(
            self.preview(new_batch)["rows"][0]["status"], "already_recorded"
        )
        self.assertEqual(len(self.transactions()), 1)
        self.client.post(
            "/api/users", json={"username": "other", "password": "password-sicura"}
        )
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-sicura"}
        )
        self.assertEqual(self.client.delete(self.path).status_code, 404)
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.delete(self.path).status_code, 401)
        with get_connection() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0], 2
            )

    def test_clear_with_pending_redo_keeps_redo_available(self):
        batch = self.upload()
        self.assertEqual(self.commit(batch).status_code, 200)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.client.delete(self.path).status_code, 200)
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(len(self.transactions()), 1)
        self.assertEqual(self.client.get(self.path).json(), [])

    def test_database_failure_keeps_drafts_and_originals(self):
        batch = self.upload()
        doc = self.preview(batch)["documents"][0]["id"]

        @contextmanager
        def failing_commit():
            with transaction() as c:
                yield c
                raise RuntimeError("simulated commit failure")

        with patch("app.services.imports.service.transaction", failing_commit):
            for url in (self.path, f"/api/imports/{batch}"):
                self.assertEqual(self.client.delete(url).status_code, 500)
        self.assertTrue(document_path(self.user_id, doc).exists())
        self.assertEqual(len(self.preview(batch)["rows"]), 1)

    def test_file_failure_reports_partial_cleanup_without_touching_transactions(self):
        batch = self.upload()
        self.assertEqual(self.commit(batch).status_code, 200)
        before = self.transactions()
        with patch.object(Path, "unlink", side_effect=PermissionError("simulated")):
            response = self.client.delete(self.path)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["remaining_files"], 1)
        self.assertEqual(self.client.get(self.path).json(), [])
        self.assertEqual(self.transactions(), before)
