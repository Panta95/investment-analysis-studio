from _broker_import_support import BrokerImportFixture, cells, pdf, trade_row, xlsx
from app.db.connection import get_connection
from app.services.imports.service import document_path


class ImportRowDeleteTests(BrokerImportFixture):
    def delete_row(self, row):
        return self.client.delete(
            f"/api/import-rows/{row['id']}", params={"version": row["version"]}
        )

    def documents(self):
        with get_connection() as c:
            return {
                r[0]: r[1]
                for r in c.execute("SELECT id, filename FROM import_documents")
            }

    def test_delete_pdf_row_removes_its_document_and_allows_reupload(self):
        batch = self.upload(xlsx([trade_row(date="08/05/2025")]))
        content = pdf(cells())
        self.upload(content, "detail.pdf", batch=batch)
        draft = self.preview(batch)
        row = next(r for r in draft["rows"] if r["source"]["source_kind"] == "pdf")
        other = next(r for r in draft["rows"] if r["id"] != row["id"])
        document = row["origins"][0]["document_id"]
        response = self.delete_row(row)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "batch_id": batch,
                "batch_deleted": False,
                "deleted_rows": 1,
                "deleted_documents": ["detail.pdf"],
                "remaining_files": 0,
            },
        )
        self.assertFalse(document_path(self.user_id, document).exists())
        after = self.preview(batch)
        self.assertEqual(after["rows"], [other])
        self.assertEqual(
            [d["filename"] for d in after["documents"]], ["movimenti.xlsx"]
        )
        # Il documento non risulta più caricato: si può rileggere.
        self.assertEqual(self.upload(content, "detail.pdf", batch=batch), batch)
        self.assertEqual(len(self.preview(batch)["rows"]), 2)

    def test_delete_merged_operation_keeps_excel_used_by_other_rows(self):
        batch = self.upload(xlsx([trade_row(), trade_row(date="08/05/2025")]))
        self.upload(pdf(cells()), "detail.pdf", batch=batch)
        draft = self.preview(batch)
        merged = next(r for r in draft["rows"] if r["status"] == "merged")
        winner = next(r for r in draft["rows"] if r["id"] == merged["merged_into"])
        self.assertEqual(self.delete_row(merged).status_code, 409)
        response = self.delete_row(winner)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["deleted_rows"], 2)
        self.assertEqual(response.json()["deleted_documents"], ["detail.pdf"])
        rows = self.preview(batch)["rows"]
        self.assertEqual([r["payload"]["trade_date"] for r in rows], ["2025-05-08"])
        self.assertEqual(list(self.documents().values()), ["movimenti.xlsx"])

    def test_last_row_removes_empty_draft(self):
        batch = self.upload(pdf(cells()), "detail.pdf")
        other = self.upload(xlsx([trade_row(date="08/05/2025")]))
        response = self.delete_row(self.preview(batch)["rows"][0])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["batch_deleted"])
        self.assertEqual(self.client.get(f"/api/imports/{batch}").status_code, 404)
        self.assertEqual([b["id"] for b in self.client.get(self.path).json()], [other])

    def test_surviving_comparison_is_released(self):
        first = self.upload(xlsx([trade_row(total="1491,13")]))
        later = self.upload(pdf(cells()), "detail.pdf")
        self.assertEqual(self.preview(later)["rows"][0]["status"], "incomplete")
        response = self.delete_row(self.preview(first)["rows"][0])
        self.assertEqual(response.status_code, 200, response.text)
        row = self.preview(later)["rows"][0]
        self.assertEqual(row["status"], "ready")
        self.assertNotIn("source_row_id", row["reconciliation"])

    def test_recorded_stale_and_foreign_rows_are_refused(self):
        batch = self.upload()
        self.upload(xlsx([trade_row(date="08/05/2025")]), "altro.xlsx", batch=batch)
        draft = self.preview(batch)
        recorded, pending = draft["rows"]
        self.assertEqual(self.commit(batch, rows=[recorded]).status_code, 200)
        before = self.transactions()
        self.assertEqual(
            self.delete_row(self.preview(batch)["rows"][0]).status_code, 409
        )
        self.assertEqual(self.transactions(), before)
        self.assertEqual(
            self.delete_row({**pending, "version": pending["version"] + 1}).status_code,
            409,
        )
        self.client.post(
            "/api/users", json={"username": "other", "password": "password-sicura"}
        )
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-sicura"}
        )
        self.assertEqual(self.delete_row(pending).status_code, 404)
        self.client.post("/api/auth/logout")
        self.assertEqual(self.delete_row(pending).status_code, 401)
        with get_connection() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) FROM import_rows").fetchone()[0], 2
            )
        self.assertEqual(len(self.documents()), 2)
