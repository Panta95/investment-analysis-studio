"""End-to-end invariants for incremental broker imports."""

from _broker_import_support import (
    FUND_HEADERS,
    BrokerImportFixture,
    cells,
    pdf,
    trade_row,
    xlsx,
)
from app.core.diagnostics import diagnostics
from app.db.connection import get_connection
from app.services.imports.matching import differences, same_identity


class IncrementalImportTests(BrokerImportFixture):
    def assert_excel_layouts_reconcile(self, funds_first):
        legacy = xlsx([trade_row(fees="6,95")])
        funds = xlsx([trade_row()[:11] + ["6,95", None, None, None]], FUND_HEADERS)
        first_file, second_file = (funds, legacy) if funds_first else (legacy, funds)
        first = self.upload(first_file)
        self.assertEqual(self.commit(first).status_code, 200)
        tx = self.transactions()[0]
        second = self.upload(second_file)
        row = self.preview(second)["rows"][0]
        self.assertEqual(row["status"], "already_recorded")
        self.assertEqual(row["target_id"], tx["id"])
        self.assertEqual(row["payload"]["fees"], 6.95)
        self.assertEqual(self.commit(second).status_code, 409)
        self.assertEqual(self.transactions(), [tx])

    def test_legacy_then_fund_excel_does_not_record_twice(self):
        self.assert_excel_layouts_reconcile(funds_first=False)

    def test_fund_then_legacy_excel_does_not_record_twice(self):
        self.assert_excel_layouts_reconcile(funds_first=True)

    def test_cumulative_excel_hides_known_rows_and_registers_only_new(self):
        first = self.upload()
        self.assertEqual(self.commit(first).status_code, 200)
        old = self.transactions()[0]["id"]
        second = self.upload(xlsx([trade_row(), trade_row(date="08/05/2025")]))
        preview = self.preview(second)
        self.assertEqual(
            [r["status"] for r in preview["rows"]], ["already_recorded", "ready"]
        )
        self.assertEqual(preview["rows"][0]["target_id"], old)
        self.assertEqual(
            self.commit(second, rows=[preview["rows"][1]]).status_code, 200
        )
        self.assertEqual(len(self.transactions()), 2)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual([t["id"] for t in self.transactions()], [old])
        self.assertEqual(self.command("redo").status_code, 200)

    def test_later_pdf_integrates_on_commit_only_and_undo_restores_link(self):
        first = self.upload()
        self.assertEqual(self.commit(first).status_code, 200)
        tx = self.transactions()[0]
        second = self.upload(pdf(cells()), "detail.pdf")
        row = self.preview(second)["rows"][0]
        self.assertEqual(row["status"], "integration")
        self.assertEqual(row["target_id"], tx["id"])
        self.assertEqual(self.transactions(), [tx])
        self.assertEqual(len(row["origins"]), 2)
        self.assertEqual(self.commit(second).status_code, 200)
        self.assertEqual([t["id"] for t in self.transactions()], [tx["id"]])
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.preview(second)["rows"][0]["status"], "integration")
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(self.preview(second)["rows"][0]["status"], "imported")

    def test_cumulative_excel_reuses_previously_completed_missing_tax(self):
        buy = self.upload()
        self.assertEqual(self.commit(buy).status_code, 200)
        sale = trade_row(
            kind="V", quantity="23,00", total="2287,37", fees="4,35", date="08/05/2025"
        )
        first = self.upload(xlsx([sale]))
        row = self.preview(first)["rows"][0]
        self.edit(row, fields={"tax": 0})
        self.assertEqual(self.commit(first).status_code, 200)
        cumulative = self.upload(xlsx([sale, trade_row(date="09/05/2025")]))
        known = self.preview(cumulative)["rows"][0]
        self.assertEqual(known["status"], "already_recorded")
        self.assertEqual(known["missing"], [])
        self.assertEqual(known["payload"]["tax"], 0)
        self.assertEqual(len(self.transactions()), 2)

    def test_confirmed_pdf_then_excel_is_already_recorded(self):
        first = self.upload(pdf(cells()), "detail.pdf")
        self.assertEqual(self.commit(first).status_code, 200)
        second = self.upload()
        row = self.preview(second)["rows"][0]
        self.assertEqual(row["status"], "already_recorded")
        self.assertEqual(row["source"]["source_kind"], "pdf")
        self.assertEqual(len(row["origins"]), 2)
        self.assertEqual(self.commit(second).status_code, 409)

    def test_conflicting_sources_block_until_explicit_pdf_resolution(self):
        first = self.upload(xlsx([trade_row(total="1491,13")]))
        second = self.upload(pdf(cells()), "detail.pdf")
        row = self.preview(second)["rows"][0]
        self.assertEqual(row["reconciliation"]["kind"], "conflict")
        self.assertEqual(row["status"], "incomplete")
        self.assertEqual(self.commit(second).status_code, 409)
        self.edit(row, resolution="pdf")
        self.assertEqual(self.preview(first)["rows"][0]["status"], "merged")
        self.assertEqual(self.commit(second).status_code, 200)
        self.assertEqual(len(self.transactions()), 1)
        self.assertEqual(self.transactions()[0]["amount_eur"], -1490.13)

    def test_same_cash_with_different_manual_costs_still_requires_review(self):
        response = self.client.post(
            f"/api/portfolios/{self.portfolio}/transactions",
            json={
                "card_id": self.card,
                "type": "buy",
                "trade_date": "2025-05-07",
                "quantity": 53,
                "price": 28,
                "fees": 6.13,
                "note": "Nota da conservare",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        tx = response.json()
        batch = self.upload(pdf(cells()), "detail.pdf")
        row = self.preview(batch)["rows"][0]
        self.assertEqual(row["status"], "incomplete")
        self.assertEqual(row["reconciliation"]["kind"], "conflict")
        self.assertTrue(
            any(d["field"] == "fees" for d in row["reconciliation"]["differences"])
        )
        self.edit(row, target_id=tx["id"], resolution="pdf")
        self.assertEqual(self.commit(batch).status_code, 200)
        self.assertEqual(len(self.transactions()), 1)
        self.assertEqual(self.transactions()[0]["note"], "Nota da conservare")

    def test_multiple_identical_executions_are_never_automatically_merged(self):
        first = self.upload(xlsx([trade_row(), trade_row()]))
        second = self.upload(pdf(cells()), "detail.pdf")
        self.assertTrue(
            all(r["status"] == "duplicate" for r in self.preview(first)["rows"])
        )
        self.assertEqual(self.preview(second)["rows"][0]["status"], "duplicate")
        self.assertEqual(self.commit(second).status_code, 409)

    def test_different_broker_references_remain_distinct(self):
        first = self.upload(pdf(cells()), "a.pdf")
        altered = [
            (
                x,
                y,
                {
                    "TRANS-ANONIMO": "ANOTHER-EXECUTION",
                    "ORDER-ANONIMO": "ANOTHER-ORDER",
                }.get(t, t),
            )
            for x, y, t in cells()
        ]
        second = self.upload(pdf(altered), "b.pdf")
        self.assertEqual(self.preview(first)["rows"][0]["status"], "ready")
        self.assertEqual(self.preview(second)["rows"][0]["status"], "ready")

    def test_changed_donor_requires_fresh_comparison_then_can_be_resolved(self):
        first = self.upload(xlsx([trade_row(total="1491,13")]))
        second = self.upload(pdf(cells()), "detail.pdf")
        stale = self.preview(second)["rows"][0]
        donor = self.preview(first)["rows"][0]
        self.edit(donor, fields={"fees": 3.95})
        response = self.client.patch(
            f"/api/import-rows/{stale['id']}",
            json={
                "version": stale["version"],
                "resolution": "pdf",
                "source_version": stale["reconciliation"]["source_version"],
            },
        )
        self.assertEqual(response.status_code, 409)
        fresh = self.preview(second)["rows"][0]
        self.edit(
            fresh,
            resolution="pdf",
            source_version=fresh["reconciliation"]["source_version"],
        )
        self.assertEqual(self.commit(second).status_code, 200)
        self.assertEqual(len(self.transactions()), 1)

    def test_preview_is_read_only(self):
        batch = self.upload()
        self.upload(pdf(cells()), "detail.pdf", batch)
        with get_connection() as c:
            before = [
                tuple(r) for r in c.execute("SELECT * FROM import_rows ORDER BY id")
            ]
        for _ in range(3):
            self.preview(batch)
        with get_connection() as c:
            self.assertEqual(
                before,
                [tuple(r) for r in c.execute("SELECT * FROM import_rows ORDER BY id")],
            )

    def test_pdf_failure_is_logged_without_document_text_or_eur_distraction(self):
        diagnostics.start(self.test_dir / "diagnostics")
        self.addCleanup(diagnostics.close)
        batch = self.upload(
            pdf([(20, 20, "PRIVATE-CUSTOMER-CONTENT")]), "private-name.pdf"
        )
        row = self.preview(batch)["rows"][0]
        self.assertEqual(row["source"]["error_code"], "pdf_model_unknown")
        self.assertTrue(row["diagnostic_reference"])
        self.assertNotIn("Seleziona o crea una scheda strumento in EUR.", row["errors"])
        report = self.client.get("/api/admin/diagnostics/export?category=imports")
        self.assertNotIn("PRIVATE-CUSTOMER-CONTENT", report.text)
        self.assertNotIn("private-name.pdf", report.text)
        self.assertIn("pdf_model_unknown", report.text)

    def test_comparison_uses_cash_not_excel_all_in_price(self):
        a = {
            "type": "dividend",
            "isin": "IT0005514473",
            "trade_date": "2025-05-07",
            "quantity": 2000,
        }
        self.assertFalse(same_identity(a, {**a, "quantity": 4000}))
        self.assertEqual(
            differences(
                {"source_kind": "xlsx", "total": 100, "payload": {"price": 99}},
                {"source_kind": "pdf", "total": 100.01, "payload": {"price": 90}},
            ),
            [],
        )
