import base64
import os
from unittest.mock import patch

import _temp
from _broker_import_support import (
    BOND_ISIN,
    FUND_HEADERS,
    BrokerImportFixture,
    cells,
    compact_trade_cells,
    directa_cells,
    directa_lines,
    form_pdf,
    pdf,
    trade_row,
    xlsx,
)
from app.db.connection import get_connection
from app.db.history_transactions import transaction_snapshot
from app.db.instrument_cards import insert_instrument_card
from app.services.transaction_history import comparable_snapshot


class BrokerImportApiTests(BrokerImportFixture):
    def test_fund_excel_aggregates_costs_and_preserves_buy_and_sell_cash(self):
        buy = trade_row(quantity="10,00", total="1010,00")[:11]
        buy[2] = "Compravendita \ntitoli"
        batch = self.upload(xlsx([buy + ["6,95", 1.05, "0,50", "1,50"]], FUND_HEADERS))
        row = self.preview(batch)["rows"][0]
        self.assertEqual(row["status"], "ready")
        self.assertEqual(row["payload"]["fees"], 10)
        self.assertEqual(row["payload"]["price"], 100)
        self.assertEqual(self.commit(batch).status_code, 200)
        tx = self.transactions()[0]
        self.assertEqual(tx["fees"], 10)
        self.assertEqual(tx["amount_eur"], -1010)

        sale = trade_row(
            kind="V", quantity="10,00", total="1093,00", date="08/05/2025"
        )[:11]
        batch = self.upload(xlsx([sale + [2, 1, 0.5, 1.5]], FUND_HEADERS))
        row = self.preview(batch)["rows"][0]
        self.assertEqual(row["status"], "incomplete")
        self.assertIn("tax", row["missing"])
        self.assertEqual(self.commit(batch).status_code, 409)
        self.edit(row, fields={"tax": 2})
        row = self.preview(batch)["rows"][0]
        self.assertEqual(row["status"], "ready")
        self.assertEqual(row["payload"]["fees"], 5)
        self.assertEqual(row["payload"]["price"], 110)
        self.assertEqual(self.commit(batch).status_code, 200)
        sale_tx = next(t for t in self.transactions() if t["type"] == "sell")
        self.assertEqual(sale_tx["fees"], 5)
        self.assertEqual(sale_tx["amount_eur"], 1093)
        with get_connection() as c:
            amounts = [
                r[0]
                for r in c.execute(
                    "SELECT amount FROM account_movements WHERE account_id=? ORDER BY amount",
                    (self.account,),
                )
            ]
        self.assertEqual(amounts, [-1010, 1093])
        self.assertEqual(
            self.client.get(f"/api/accounts/{self.account}").json()["balance"],
            10083,
        )

    def test_compact_bond_pdf_import_preserves_cash_and_accrued_interest(self):
        card = insert_instrument_card(
            {
                "primary_identifier": BOND_ISIN,
                "primary_identifier_type": "isin",
                "isin": BOND_ISIN,
                "instrument_type": "bond",
                "currency": "EUR",
                "name": "Obbligazione anonima",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        batch = self.upload(form_pdf(compact_trade_cells("buy", True)), "compact.pdf")
        row = self.preview(batch)["rows"][0]
        self.assertEqual(row["status"], "ready")
        self.assertEqual(row["payload"]["card_id"], card["id"])
        self.assertEqual(self.commit(batch).status_code, 200)
        tx = self.transactions()[0]
        self.assertEqual(tx["amount_eur"], -2035.85)
        self.assertEqual(tx["accrued_interest"], 13)
        self.assertEqual(tx["fees"], 2.95)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.transactions(), [])
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(self.transactions()[0]["amount_eur"], -2035.85)

    def test_bond_documents_give_the_issue_discount_as_capital_income(self):
        """BTP 15GE26 su Fineco: scarto 1,52 all'acquisto e 2,00 al rimborso.

        Il rimborso stampa solo la ritenuta (0,25 al 12,5%). Lo scarto maturato
        nel possesso, 0,48, è reddito di capitale: la minus è 2.000 - 2.022,85
        - 0,48 = -23,33, al 48,08% -11,22, come nello zainetto della banca.
        """
        insert_instrument_card(
            {
                "primary_identifier": BOND_ISIN,
                "primary_identifier_type": "isin",
                "isin": BOND_ISIN,
                "instrument_type": "bond",
                "issuer_type": "government",
                "currency": "EUR",
                "name": "Obbligazione anonima",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        for kind in ("buy", "redemption"):
            batch = self.upload(pdf(cells(kind, True)), f"{kind}.pdf")
            self.assertEqual(self.commit(batch).status_code, 200)
        wallet = self.client.post(
            "/api/tax-wallets",
            json={
                "name": "Fineco",
                "portfolio_ids": [self.portfolio],
                "confirmed_zero": True,
            },
        ).json()
        url = f"/api/tax-wallets/{wallet['id']}"
        event = self.client.get(url).json()["state"]["events"][0]
        self.assertEqual(event["source"], "documento")
        self.assertEqual(event["capital_income"], 0.48)
        self.assertEqual(event["generated"], 11.22)
        self.assertTrue(any("2,00 € all'uscita" in w for w in event["warnings"]))
        # A manual capital income, even zero, replaces the documents.
        redemption = next(t for t in self.transactions() if t["type"] == "redemption")
        values = {
            "name": "Fineco",
            "portfolio_ids": [self.portfolio],
            "confirmed_zero": True,
            "adjustments": {redemption["id"]: {"capital_income_eur": "0"}},
            "expected_revision": wallet["revision"],
        }
        self.assertEqual(self.client.put(url, json=values).status_code, 200)
        event = self.client.get(url).json()["state"]["events"][0]
        self.assertEqual((event["source"], event["generated"]), ("stimato", 10.99))

    def test_excel_buy_reconstructs_execution_and_atomic_history(self):
        batch = self.upload()
        p = self.preview(batch)
        row = p["rows"][0]
        self.assertEqual(row["status"], "ready")
        self.assertEqual(row["payload"]["price"], 28.06)
        result = self.commit(batch)
        self.assertEqual(result.status_code, 200, result.text)
        tx = self.transactions()[0]
        self.assertEqual(tx["amount_eur"], -1490.13)
        snapshot = comparable_snapshot(transaction_snapshot(tx["id"]))
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.transactions(), [])
        self.assertEqual(self.preview(batch)["rows"][0]["status"], "ready")
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(comparable_snapshot(transaction_snapshot(tx["id"])), snapshot)

    def test_same_document_retry_and_reupload_after_clear(self):
        batch = self.upload()
        p = self.preview(batch)
        h = {
            "Idempotency-Key": "same",
            "X-History-Revision": str(
                self.client.get("/api/history").json()["revision"]
            ),
        }
        first = self.commit(batch, p, headers=h)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(self.commit(batch, p, headers=h).json(), first.json())
        self.assertEqual(self.upload(), batch)
        self.assertEqual(len(self.transactions()), 1)
        self.assertEqual(self.client.delete("/api/import-documents").status_code, 200)
        self.assertFalse(self.preview(batch)["documents"][0]["available"])
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.command("redo").status_code, 200)
        self.upload()
        self.assertTrue(self.preview(batch)["documents"][0]["available"])

    def test_portfolio_cards_count_open_draft_rows_without_the_preview(self):
        # L'anteprima di una bozza grande costa secondi: l'elenco dei
        # portafogli conta le righe aperte senza chiederla.
        r = trade_row(isin=BOND_ISIN)
        t = trade_row()
        t[2] = "Scarico giro Interno Depositi"
        t[5] = " "
        batch = self.upload(xlsx([trade_row(), r, t]))
        p = self.preview(batch)
        self.assertEqual(self.commit(batch, p, rows=[p["rows"][0]]).status_code, 200)
        with patch(
            "app.services.imports.service.BrokerImportService.preview",
            side_effect=AssertionError("anteprima calcolata dall'elenco"),
        ):
            response = self.client.get("/api/real-portfolios/overview")
        self.assertEqual(response.status_code, 200, response.text)
        card = next(
            c for c in response.json()["portfolios"] if c["id"] == self.portfolio
        )
        drafts = [t for t in card["todo"] if t["kind"] == "import_draft"]
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0]["batch_id"], batch)
        # Una registrata, una esclusa: resta da lavorare la riga senza scheda.
        self.assertEqual((drafts[0]["rows_to_work"], drafts[0]["row_count"]), (1, 3))
        self.assertEqual(drafts[0]["document_count"], 1)

    def test_partial_import_retains_missing_bond_and_excluded_rows(self):
        r = trade_row(isin=BOND_ISIN)
        t = trade_row()
        t[2] = "Scarico giro Interno Depositi"
        t[5] = " "
        batch = self.upload(xlsx([trade_row(), r, t]))
        p = self.preview(batch)
        self.assertEqual(
            [r["status"] for r in p["rows"]], ["ready", "incomplete", "excluded"]
        )
        response = self.commit(batch, p, rows=[p["rows"][0]])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            [r["status"] for r in self.preview(batch)["rows"]],
            ["imported", "incomplete", "excluded"],
        )

    def test_pdf_enriches_excel_draft_without_new_transaction(self):
        batch = self.upload()
        self.upload(pdf(cells()), "detail.pdf", batch)
        p = self.preview(batch)
        excel, detail = p["rows"]
        self.assertEqual(excel["status"], "ready")
        self.assertEqual(detail["status"], "merged")
        p = self.preview(batch)
        self.assertEqual([r["status"] for r in p["rows"]], ["ready", "merged"])
        self.assertEqual(len(p["rows"][0]["origins"]), 2)
        self.assertEqual(self.commit(batch, p, rows=[p["rows"][0]]).status_code, 200)
        self.assertEqual(len(self.transactions()), 1)

    def test_pdf_update_preserves_identity_and_manual_note(self):
        tx = self.client.post(
            f"/api/portfolios/{self.portfolio}/transactions",
            json={
                "card_id": self.card,
                "type": "buy",
                "trade_date": "2025-05-07",
                "quantity": 53,
                "price": 28,
                "note": "Nota personale",
            },
        ).json()
        old = comparable_snapshot(transaction_snapshot(tx["id"]))
        batch = self.upload(pdf(cells()), "detail.pdf")
        p = self.preview(batch)
        self.assertEqual(p["rows"][0]["status"], "incomplete")
        self.edit(p["rows"][0], target_id=tx["id"], resolution="pdf")
        response = self.commit(batch)
        self.assertEqual(response.status_code, 200, response.text)
        result = self.transactions()[0]
        self.assertEqual(result["id"], tx["id"])
        self.assertEqual(result["note"], "Nota personale")
        self.assertEqual(result["amount_eur"], -1490.13)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(comparable_snapshot(transaction_snapshot(tx["id"])), old)

    def test_two_identical_trades_need_explicit_distinct_decisions(self):
        batch = self.upload(xlsx([trade_row(), trade_row()]))
        for row in self.preview(batch)["rows"]:
            self.edit(row, target_id="new")
        result = self.commit(batch)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(len(self.transactions()), 2)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.transactions(), [])
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(len(self.transactions()), 2)

    def test_failure_during_second_write_rolls_back_entire_batch(self):
        batch = self.upload(xlsx([trade_row(), trade_row(date="08/05/2025")]))
        from app.services.imports.service import insert_transaction

        count = 0

        def fail(*args):
            nonlocal count
            count += 1
            if count == 2:
                raise RuntimeError("injected")
            return insert_transaction(*args)

        with patch("app.services.imports.service.insert_transaction", side_effect=fail):
            self.assertEqual(self.commit(batch).status_code, 500)
        self.assertEqual(self.transactions(), [])
        self.assertTrue(
            all(r["status"] == "ready" for r in self.preview(batch)["rows"])
        )
        self.assertEqual(self.client.get("/api/history").json()["actions"], [])

    def test_stale_preview_and_row_versions_rejected(self):
        batch = self.upload()
        old = self.preview(batch)
        self.edit(old["rows"][0], fields={"note": "Modifica"})
        self.assertEqual(self.commit(batch, old).status_code, 409)
        r = self.client.patch(
            "/api/import-rows/" + old["rows"][0]["id"],
            json={"version": 0, "fields": {"note": "Vecchia"}},
        )
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.transactions(), [])

    def test_sale_without_holdings_rolls_back(self):
        batch = self.upload(pdf(cells("sell")), "sale.pdf")
        response = self.commit(batch)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self.transactions(), [])

    def test_bad_reconciliation_and_missing_tax_cannot_commit(self):
        batch = self.upload()
        row = self.preview(batch)["rows"][0]
        self.edit(row, fields={"price": 30})
        self.assertEqual(self.preview(batch)["rows"][0]["status"], "incomplete")
        self.assertEqual(self.commit(batch).status_code, 409)
        batch = self.upload(xlsx([trade_row(kind="V")]), "sales.xlsx")
        self.assertIn("tax", self.preview(batch)["rows"][0]["missing"])

    def test_other_user_cannot_access_documents_batches_rows_or_commits(self):
        batch = self.upload()
        p = self.preview(batch)
        self.client.post(
            "/api/users",
            json={"username": "other", "password": "password-sicura", "role": "user"},
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-sicura"}
        )
        for path in [
            f"/api/imports/{batch}",
            f"/api/import-documents/{p['documents'][0]['id']}",
        ]:
            self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(
            self.client.patch(
                "/api/import-rows/" + p["rows"][0]["id"], json={"version": 0}
            ).status_code,
            404,
        )

    def test_an_upload_reviews_only_its_own_rows(self):
        """Ogni file costa come il primo: il caricamento non ricalcola la bozza."""
        from unittest.mock import patch

        from app.services.imports import service as import_service

        batch = self.upload(xlsx([trade_row(), trade_row(date="08/05/2025")]))
        calls = []
        original = import_service.view_row

        def counted(service, row, *args):
            calls.append(row["id"])
            return original(service, row, *args)

        with (
            patch.object(
                import_service.BrokerImportService,
                "preview",
                side_effect=AssertionError("anteprima completa durante il caricamento"),
            ),
            patch.object(import_service, "view_row", counted),
        ):
            self.upload(pdf(cells()), "contabile.pdf", batch)
        self.assertLessEqual(len(calls), 1)

    def test_a_pdf_opens_in_the_viewer_other_files_stay_downloads(self):
        batch = self.upload(pdf(cells()), "contabile.pdf")
        self.upload(xlsx([trade_row()]), "movimenti.xlsx", batch)
        documents = {d["filename"]: d["id"] for d in self.preview(batch)["documents"]}
        viewed = self.client.get(
            f"/api/import-documents/{documents['contabile.pdf']}?inline=true"
        )
        self.assertEqual(viewed.status_code, 200)
        self.assertEqual(viewed.headers["content-type"], "application/pdf")
        self.assertTrue(viewed.headers["content-disposition"].startswith("inline"))
        self.assertEqual(viewed.headers["x-content-type-options"], "nosniff")
        self.assertTrue(viewed.content.startswith(b"%PDF-"))
        # Solo un file che comincia come un PDF si apre in linea.
        disguised = self.client.get(
            f"/api/import-documents/{documents['movimenti.xlsx']}?inline=true"
        )
        self.assertEqual(disguised.headers["content-type"], "application/octet-stream")
        self.assertTrue(
            disguised.headers["content-disposition"].startswith("attachment")
        )
        plain = self.client.get(f"/api/import-documents/{documents['contabile.pdf']}")
        self.assertTrue(plain.headers["content-disposition"].startswith("attachment"))

    def test_schema_and_document_backup_separation(self):
        batch = self.upload()
        with get_connection() as c:
            self.assertGreaterEqual(c.execute("PRAGMA user_version").fetchone()[0], 23)
        from app.services.imports.service import documents_dir

        self.assertFalse(documents_dir().is_relative_to(self.test_dir / "data"))
        self.assertTrue(self.preview(batch)["documents"][0]["available"])

    def test_overlapping_export_and_changed_target_require_new_review(self):
        batch = self.upload()
        self.assertEqual(self.commit(batch).status_code, 200)
        tx = self.transactions()[0]
        other = self.upload(
            xlsx([trade_row(), trade_row(date="08/05/2025")]), "overlap.xlsx"
        )
        p = self.preview(other)
        self.assertEqual(p["rows"][0]["status"], "already_recorded")
        self.client.patch(
            f"/api/portfolios/{self.portfolio}/transactions/{tx['id']}",
            json={"note": "Modifica concorrente"},
        )
        p = self.preview(other)
        self.assertEqual(p["rows"][0]["status"], "incomplete")
        self.assertEqual(self.commit(other, p).status_code, 409)
        self.assertEqual(len(self.transactions()), 1)

    def test_pdf_first_can_complete_later_excel_without_duplicate(self):
        batch = self.upload(pdf(cells()), "first.pdf")
        later = self.upload()
        excel = self.preview(later)["rows"][0]
        self.assertEqual(excel["status"], "ready")
        self.assertEqual(self.preview(batch)["rows"][0]["status"], "merged")
        self.assertEqual(self.commit(later).status_code, 200)
        self.assertEqual(len(self.transactions()), 1)

    def test_restore_without_documents_preserves_drafts_receipts_and_history(self):
        import shutil
        from pathlib import Path

        from app.db.schema import init_db
        from app.services.backups import BackupService

        batch = self.upload()
        self.assertEqual(self.commit(batch).status_code, 200)
        snapshot = comparable_snapshot(
            transaction_snapshot(self.transactions()[0]["id"])
        )
        backup = BackupService().create()
        restored = self.test_dir / "restored"
        restored.mkdir()
        shutil.copy2(
            Path(backup.directory) / backup.filename, restored / "market_cache.sqlite3"
        )
        with _temp.overridden_settings(
            data_dir=restored, db_path=restored / "market_cache.sqlite3"
        ):
            init_db()
            self.assertFalse(self.preview(batch)["documents"][0]["available"])
            self.assertEqual(self.command("undo").status_code, 200)
            self.assertEqual(self.command("redo").status_code, 200)
            self.assertEqual(
                comparable_snapshot(transaction_snapshot(self.transactions()[0]["id"])),
                snapshot,
            )

    def test_concurrent_commit_same_key_returns_same_receipt(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from fastapi.testclient import TestClient

        from app.main import app

        batch = self.upload()
        p = self.preview(batch)
        headers = {
            "Idempotency-Key": "parallel-import",
            "X-History-Revision": str(
                self.client.get("/api/history").json()["revision"]
            ),
        }
        body = {
            "preview_token": p["preview_token"],
            "rows": [{"id": r["id"], "version": r["version"]} for r in p["rows"]],
        }
        barrier = Barrier(2)

        # Non avviare il lifespan/provider nel test: client ordinari come ApiTestCase.
        def submit():
            client = TestClient(app, raise_server_exceptions=False)
            try:
                client.cookies.update(self.client.cookies)
                barrier.wait()
                return client.post(
                    f"/api/imports/{batch}/commit", json=body, headers=headers
                )
            finally:
                client.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: submit(), range(2)))
        self.assertEqual([r.status_code for r in results], [200, 200])
        self.assertEqual(results[0].json(), results[1].json())
        self.assertEqual(len(self.transactions()), 1)

    def test_original_extraction_survives_pdf_merge_and_document_deletion(self):
        batch = self.upload()
        before = self.preview(batch)["rows"][0]["source"]["details"]
        self.upload(pdf(cells()), "details.pdf", batch)
        p = self.preview(batch)
        self.assertEqual(p["rows"][1]["status"], "merged")
        self.client.delete("/api/import-documents")
        merged = self.preview(batch)["rows"][0]
        self.assertEqual(merged["origins"][0]["extracted"]["details"], before)
        self.assertEqual(merged["origins"][1]["extracted"]["payload"]["price"], 28.06)
        self.assertEqual(self.commit(batch, rows=[merged]).status_code, 200)

    def test_clear_also_removes_originals_after_portfolio_deleted(self):
        from app.services.imports.service import document_path

        batch = self.upload()
        doc = self.preview(batch)["documents"][0]["id"]
        path = document_path(self.user_id, doc)
        self.assertTrue(path.exists())
        self.assertEqual(
            self.client.delete(f"/api/portfolios/{self.portfolio}").status_code, 204
        )
        self.assertEqual(
            self.client.delete("/api/import-documents").json()["deleted"], 1
        )
        self.assertFalse(path.exists())

    def test_known_broker_execution_cannot_be_inserted_twice_as_distinct(self):
        batch = self.upload(pdf(cells()), "details.pdf")
        self.assertEqual(self.commit(batch).status_code, 200)
        values = cells() + [(40, 450, "Documento rigenerato")]
        later = self.upload(pdf(values), "details-regenerated.pdf")
        self.edit(self.preview(later)["rows"][0], target_id="new")
        self.assertEqual(self.preview(later)["rows"][0]["status"], "incomplete")
        self.assertEqual(self.commit(later).status_code, 409)
        self.assertEqual(len(self.transactions()), 1)

    def test_upload_limit_accounts_for_base64_but_rejects_oversized_binary(self):
        # ZIP valido oltre 7,5 MiB, ma sotto il limite binario 10 MiB.
        from io import BytesIO
        from zipfile import ZipFile

        buffer = BytesIO(self.default_document)
        with ZipFile(buffer, "a") as archive:
            archive.writestr("padding.bin", b"x" * (8 * 1024 * 1024))
        content = buffer.getvalue()
        batch = self.upload(content)
        self.assertEqual(self.preview(batch)["rows"][0]["status"], "ready")
        huge = base64.b64encode(b"x" * (10 * 1024 * 1024 + 1)).decode()
        response = self.client.post(
            self.path, json={"filename": "x.xlsx", "content_base64": huge}
        )
        self.assertEqual(response.status_code, 400, response.text)

    def test_document_directory_rejects_data_and_unexcluded_project_paths(self):
        from app.core.config import settings
        from app.services.errors import ServiceError
        from app.services.imports.service import documents_dir

        for path in (
            settings.data_dir,
            settings.data_dir / "nested",
            settings.project_dir / "unexcluded-documents",
        ):
            with patch.dict(os.environ, {"IMPORT_DOCUMENTS_DIR": str(path)}):
                with self.assertRaises(ServiceError):
                    documents_dir()

    def test_same_day_buy_and_sale_without_times_require_pdf(self):
        batch = self.upload(xlsx([trade_row(), trade_row(kind="V")]))
        rows = self.preview(batch)["rows"]
        self.assertTrue(all(r["status"] == "incomplete" for r in rows))
        self.assertTrue(any("orario" in e for e in rows[0]["errors"]))
        self.assertEqual(self.commit(batch).status_code, 409)


class DirectaImportApiTests(BrokerImportFixture):
    def test_directa_notes_import_trades_with_document_withholding(self):
        buy = self.upload(pdf(directa_cells(directa_lines("buy"))), "acquisto.pdf")
        row = self.preview(buy)["rows"][0]
        self.assertEqual(row["status"], "ready", row)
        self.assertEqual(self.commit(buy).status_code, 200)
        sell_lines = [
            line.replace("7.05.2025", "8.05.2025")
            for line in directa_lines("sell", order="ORDINE2")
        ]
        sell = self.upload(pdf(directa_cells(sell_lines)), "vendita.pdf")
        row = self.preview(sell)["rows"][0]
        self.assertEqual(row["status"], "ready", row)
        self.assertEqual(row["missing"], [])
        self.assertEqual(self.commit(sell).status_code, 200)
        txs = {t["type"]: t for t in self.transactions()}
        self.assertEqual(txs["buy"]["amount_eur"], -1492.78)
        self.assertEqual(txs["buy"]["fees"], 2.95)
        self.assertEqual(txs["sell"]["amount_eur"], 2274.87)
        self.assertEqual(txs["sell"]["tax"], 12.5)
        self.assertEqual(txs["sell"]["tax_source"], "document")
        self.assertEqual(
            self.client.get(f"/api/accounts/{self.account}").json()["balance"],
            10782.09,
        )

    def test_directa_note_with_several_executions_is_one_transaction(self):
        lines = directa_lines("buy")
        position = next(i for i, line in enumerate(lines) if " Eseguito " in line)
        # Due eseguiti allo stesso prezzo: 13 x 28,11 = 365,43 e 40 x 28,11 = 1.124,40.
        lines[position : position + 1] = [
            "7.05.2025  11:00:07  Eseguito  13  365,43  28,1100  9.05.2025",
            "7.05.2025  11:00:07  Eseguito  40  1.124,40  28,1100  9.05.2025",
        ]
        batch = self.upload(pdf(directa_cells(lines)), "nota.pdf")
        row = self.preview(batch)["rows"][0]
        self.assertEqual(row["status"], "ready", row)
        self.assertEqual(self.commit(batch).status_code, 200)
        [tx] = self.transactions()
        self.assertEqual((tx["quantity"], tx["amount_eur"]), (53, -1492.78))
