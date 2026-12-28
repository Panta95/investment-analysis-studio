"""Selection-based aggregation counts document occurrences, not signatures."""

import base64
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

import _temp
from _broker_import_support import BrokerImportFixture, cells, pdf
from app.db.connection import get_connection
from app.db.history import encode
from app.services.errors import ServiceError
from app.services.imports import aggregation


def sample(quantity=50, copy=0, order="ORDER-ANONIMO"):
    total = f"{quantity * 74.55:.2f}".replace(".", ",")
    changes = {
        "53,000": f"{quantity},000",
        "28,06000": "74,55000",
        "2,95 EUR": "0,00 EUR",
        "1490,13 EUR": total + " EUR",
        "ORDER-ANONIMO": order,
    }
    return pdf(
        [(x, y, changes.get(t, t)) for x, y, t in cells()]
        + [(40, 450, f"Documento {copy}")]
    )


class SelectedPartsTests(BrokerImportFixture):
    def aggregate(self, batch, rows=None, preview=None):
        p = preview or self.preview(batch)
        rows = (
            rows
            if rows is not None
            else [
                r
                for r in p["rows"]
                if r["aggregation"]
                and r["status"] not in ("imported", "already_recorded")
            ]
        )
        return self.client.post(
            f"/api/imports/{batch}/aggregate",
            json={
                "preview_token": p["preview_token"],
                "rows": [{"id": r["id"], "version": r["version"]} for r in rows],
            },
        )

    def upload_new(self, batch, content, request_id=None):
        return self.client.post(
            self.path,
            json={
                "filename": "same.pdf",
                "content_base64": base64.b64encode(content).decode(),
                "batch_id": batch,
                "as_new_part": True,
                "upload_id": request_id or str(uuid4()),
            },
        )

    def test_seven_identical_economics_order_independent_and_history(self):
        for quantities in ([50, 50, 50, 50, 50, 5, 80], [80, 5, 50, 50, 50, 50, 50]):
            with self.subTest(quantities=quantities):
                batch = None
                for index, quantity in enumerate(quantities):
                    batch = self.upload(
                        sample(quantity, index), f"part-{index}.pdf", batch
                    )
                p = self.preview(batch)
                self.assertEqual(len(p["rows"]), 7)
                self.assertFalse(any(r["merged_into"] for r in p["rows"]))
                (group,) = p["orders"]
                self.assertEqual(len(group["row_ids"]), 7)
                self.assertIsNone(group["error"])
                self.assertEqual(group["summary"]["parts"], 7)
                self.assertEqual(group["summary"]["quantity"], 335)
                self.assertEqual(group["summary"]["total"], 24974.25)
                response = self.aggregate(batch)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(self.preview(batch)["orders"], [])
                (row,) = self.ready(batch)
                self.assertEqual(row["payload"]["quantity"], 335)
                self.assertEqual(row["payload"]["price"], 74.55)
                self.assertEqual(row["cash_amount"], -24974.25)
                self.assertEqual(
                    len(
                        {
                            r["execution_part_id"]
                            for r in row["source"]["order_executions"]
                        }
                    ),
                    7,
                )
                self.assertEqual(self.transactions(), [])
                (listed,) = self.client.get(self.path).json()
                self.assertEqual(
                    [listed[k] for k in ("row_count", "open_rows", "document_count")],
                    [7, 1, 7],
                )
                self.assertEqual(self.commit(batch, rows=[row]).status_code, 200)
                (listed,) = self.client.get(self.path).json()
                self.assertEqual([listed["recorded_rows"], listed["open_rows"]], [1, 0])
                self.assertEqual(len(self.transactions()), 1)
                self.assertEqual(self.command("undo").status_code, 200)
                self.assertEqual(self.transactions(), [])
                self.assertEqual(self.command("redo").status_code, 200)
                self.assertEqual(self.transactions()[0]["quantity"], 335)
                self.assertEqual(self.command("undo").status_code, 200)
                self.client.delete(f"/api/imports/{batch}")

    def aggregate_orders(self, batch, token=None):
        return self.client.post(
            f"/api/imports/{batch}/aggregate-orders",
            json={"preview_token": token or self.preview(batch)["preview_token"]},
        )

    def test_all_orders_in_one_click_each_with_its_own_parts(self):
        """Un clic al posto di uno per ordine: ogni ordine resta un'operazione sua."""
        batch = None
        for order, quantities in (("ORD-A", (50, 5)), ("ORD-B", (20, 30, 10))):
            for index, quantity in enumerate(quantities):
                batch = self.upload(
                    sample(quantity, index, order), f"{order}-{index}.pdf", batch
                )
        batch = self.upload(sample(7, 0, "ORD-SOLO"), "solo.pdf", batch)
        p = self.preview(batch)
        self.assertEqual(len(p["orders"]), 2)

        stale = p["preview_token"]
        self.edit(
            next(r for r in p["rows"] if r["source"]["broker_order"] == "ORD-SOLO"),
            fields={"note": "nota"},
        )
        self.assertEqual(self.aggregate_orders(batch, stale).status_code, 409)

        response = self.aggregate_orders(batch)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(
            sorted(
                (a["broker_order"], a["summary"]["quantity"])
                for a in body["aggregated"]
            ),
            [("ORD-A", 55), ("ORD-B", 60)],
        )
        self.assertEqual(body["skipped"], [])
        after = self.preview(batch)
        self.assertEqual(after["orders"], [])
        open_rows = {
            r["source"]["broker_order"]: r["payload"]["quantity"]
            for r in after["rows"]
            if not r["merged_into"]
        }
        self.assertEqual(open_rows, {"ORD-A": 55, "ORD-B": 60, "ORD-SOLO": 7})
        # Niente da registrare: si scrive solo la bozza.
        self.assertEqual(self.transactions(), [])
        # Un secondo clic non ha piu' niente da sommare.
        again = self.aggregate_orders(batch).json()
        self.assertEqual([again["aggregated"], again["skipped"]], [[], []])

    def test_an_order_that_cannot_be_summed_is_skipped_with_its_reason(self):
        batch = self.upload(sample(50, 0, "ORD-OK"), "ok-0.pdf")
        self.upload(sample(5, 1, "ORD-OK"), "ok-1.pdf", batch)
        self.upload(sample(10, 0, "ORD-KO"), "ko-0.pdf", batch)
        self.upload(sample(20, 1, "ORD-KO"), "ko-1.pdf", batch)
        groups = {g["broker_order"]: g for g in self.preview(batch)["orders"]}
        broken = ServiceError("Le contabili non tornano.")
        real = aggregation.plan_aggregation

        def plan(selected, all_rows, portfolio_id):
            if selected[0]["source"].get("broker_order") == "ORD-KO":
                raise broken
            return real(selected, all_rows, portfolio_id)

        with patch.object(aggregation, "plan_aggregation", side_effect=plan):
            body = self.aggregate_orders(batch).json()
        self.assertEqual([a["broker_order"] for a in body["aggregated"]], ["ORD-OK"])
        self.assertEqual(
            body["skipped"],
            [{"broker_order": "ORD-KO", "reason": "Le contabili non tornano."}],
        )
        self.assertEqual(len(groups), 2)
        remaining = self.preview(batch)["orders"]
        self.assertEqual([g["broker_order"] for g in remaining], ["ORD-KO"])

    def test_exact_file_requires_explicit_choice_and_retry_is_idempotent(self):
        content = sample()
        batch = self.upload(content, "same.pdf")
        self.upload(content, "copy.pdf", batch)
        self.assertEqual(len(self.preview(batch)["rows"]), 1)
        request_id = str(uuid4())
        for _ in range(2):
            response = self.upload_new(batch, content, request_id)
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(self.preview(batch)["rows"]), 2)
        self.assertEqual(self.upload_new(batch, sample(5), request_id).status_code, 409)
        self.assertEqual(self.aggregate(batch).status_code, 200)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.upload(content, "again.pdf", batch)
        self.assertEqual(self.ready(batch)[0]["payload"]["quantity"], 100)

    def test_add_identical_part_updates_same_transaction_only_at_commit(self):
        batch = self.upload(sample(), "first.pdf")
        self.assertEqual(self.commit(batch).status_code, 200)
        tx = self.transactions()[0]
        self.assertEqual(
            self.client.patch(
                f"/api/portfolios/{self.portfolio}/transactions/{tx['id']}",
                json={"note": "Nota aggiornata nel registro"},
            ).status_code,
            200,
        )
        response = self.upload_new(batch, sample())
        self.assertEqual(response.status_code, 200, response.text)
        # Una sola contabile aperta, ma l'ordine ha una tranche registrata.
        (group,) = self.preview(batch)["orders"]
        self.assertEqual(len(group["row_ids"]), 1)
        self.assertEqual(group["summary"]["target_id"], tx["id"])
        self.assertEqual(group["summary"]["quantity"], 100)
        response = self.aggregate(batch)
        self.assertEqual(response.status_code, 200, response.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["target_id"], tx["id"])
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertEqual(self.transactions()[0]["quantity"], 50)
        self.assertEqual(self.commit(batch, rows=[row]).status_code, 200)
        self.assertEqual(self.transactions()[0]["id"], tx["id"])
        self.assertEqual(self.transactions()[0]["quantity"], 100)
        self.assertEqual(self.transactions()[0]["note"], "Nota aggiornata nel registro")
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.transactions()[0]["quantity"], 50)
        self.assertEqual(self.command("redo").status_code, 200)

    def test_stale_incompatible_foreign_rows_and_rollback(self):
        batch = self.upload(sample(), "a.pdf")
        self.upload(sample(copy=1), "b.pdf", batch)
        p = self.preview(batch)
        self.edit(p["rows"][0], fields={"note": "updated"})
        self.assertEqual(self.aggregate(batch, preview=p).status_code, 409)
        p = self.preview(batch)
        repeated = [p["rows"][0], p["rows"][0]]
        self.assertEqual(self.aggregate(batch, rows=repeated).status_code, 400)
        foreign = deepcopy(p["rows"][0])
        foreign["id"] = str(uuid4())
        self.assertEqual(self.aggregate(batch, rows=[foreign]).status_code, 409)
        with patch(
            "app.services.imports.service.BrokerImportService._record_review",
            side_effect=RuntimeError("rollback"),
        ):
            self.assertEqual(self.aggregate(batch).status_code, 500)
        self.assertEqual(self.preview(batch)["preview_token"], p["preview_token"])
        self.upload(sample(copy=2, order="OTHER"), "c.pdf", batch)
        self.assertEqual(self.aggregate(batch).status_code, 400)

    def test_recover_legacy_merged_origins(self):
        batch = self.upload(sample(), "a.pdf")
        self.upload(sample(copy=1), "b.pdf", batch)
        first, second = self.preview(batch)["rows"]
        with get_connection() as c:
            c.execute(
                "UPDATE import_rows SET origins_json=? WHERE id=?",
                (encode(first["origins"] + second["origins"]), first["id"]),
            )
            c.execute(
                "UPDATE import_rows SET merged_into=? WHERE id=?",
                (first["id"], second["id"]),
            )
        p = self.preview(batch)
        self.assertEqual(p["rows"][0]["aggregation"]["parts"], 2)
        self.assertEqual(self.aggregate(batch).status_code, 200)
        self.assertEqual(self.ready(batch)[0]["payload"]["quantity"], 100)

    def test_correct_one_of_identical_parts_and_reupload(self):
        batch = self.upload(sample(), "a.pdf")
        self.upload(sample(copy=1), "b.pdf", batch)
        self.assertEqual(self.aggregate(batch).status_code, 200)
        (row,) = self.ready(batch)
        response = self.decide(
            batch,
            row,
            "manual",
            document=row["origins"][0],
            fields={"price": 74.54, "fees": 0.5},
        )
        self.assertEqual(response.status_code, 200, response.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertAlmostEqual(row["payload"]["price"], 74.545)
        self.assertEqual(row["payload"]["fees"], 0.5)
        self.upload(sample(copy=2), "regenerated.pdf", batch)
        self.assertEqual(self.ready(batch)[0]["payload"]["quantity"], 100)

    def test_subset_then_later_aggregation_preserves_corrections(self):
        batch = self.upload(sample(), "a.pdf")
        self.upload(sample(copy=1), "b.pdf", batch)
        self.upload(sample(5, copy=2), "c.pdf", batch)
        rows = self.preview(batch)["rows"]
        self.assertEqual(self.aggregate(batch, rows=rows[:2]).status_code, 200)
        row = self.ready(batch)[0]
        self.assertEqual(row["payload"]["quantity"], 100)
        response = self.decide(
            batch,
            row,
            "manual",
            document=row["origins"][0],
            fields={"price": 74.54, "fees": 0.5},
        )
        self.assertEqual(response.status_code, 200, response.text)
        response = self.aggregate(batch)
        self.assertEqual(response.status_code, 200, response.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 105)
        self.assertAlmostEqual(row["payload"]["price"], (50 * 74.54 + 55 * 74.55) / 105)
        self.assertEqual(row["payload"]["fees"], 0.5)
        self.upload(sample(copy=3), "copy.pdf", batch)
        self.assertEqual(self.ready(batch)[0]["payload"]["quantity"], 105)

    def test_other_user_cannot_aggregate(self):
        batch = self.upload(sample(), "a.pdf")
        self.upload(sample(copy=1), "b.pdf", batch)
        preview = self.preview(batch)
        self.client.post(
            "/api/users",
            json={"username": "other", "password": "password-sicura", "role": "user"},
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-sicura"}
        )
        self.assertEqual(self.aggregate(batch, preview=preview).status_code, 404)

    def test_unselected_identical_document_survives_single_part_correction(self):
        batch = self.upload(sample(), "a.pdf")
        self.upload(sample(copy=1), "b.pdf", batch)
        self.upload(sample(copy=2), "c.pdf", batch)
        rows = self.preview(batch)["rows"]
        self.assertEqual(self.aggregate(batch, rows=rows[:2]).status_code, 200)
        row = self.ready(batch)[0]
        result = self.decide(
            batch,
            row,
            "manual",
            document=row["origins"][0],
            fields={"price": 74.54, "fees": 0.5},
        )
        self.assertEqual(result.status_code, 200, result.text)
        remaining = next(
            r for r in self.preview(batch)["rows"] if r["id"] == rows[2]["id"]
        )
        self.assertIsNone(remaining["merged_into"])
        self.assertEqual(self.aggregate(batch).status_code, 200)
        self.assertEqual(self.ready(batch)[0]["payload"]["quantity"], 150)

    def test_known_regenerated_pdf_after_commit_does_not_add_a_part(self):
        batch = self.upload(sample(), "a.pdf")
        self.upload(sample(copy=1), "b.pdf", batch)
        self.assertEqual(self.aggregate(batch).status_code, 200)
        self.assertEqual(self.commit(batch, rows=self.ready(batch)).status_code, 200)
        later = self.upload(sample(copy=2), "regenerated.pdf")
        (row,) = self.preview(later)["rows"]
        self.assertEqual(row["status"], "already_recorded", row["errors"])
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertEqual(self.transactions()[0]["quantity"], 100)

    def test_backup_restores_identical_occurrences_and_history(self):
        import shutil
        from pathlib import Path

        from app.db.schema import init_db
        from app.services.backups import BackupService

        batch = self.upload(sample(), "a.pdf")
        self.assertEqual(self.upload_new(batch, sample()).status_code, 200)
        self.assertEqual(self.aggregate(batch).status_code, 200)
        (row,) = self.ready(batch)
        self.assertEqual(self.commit(batch, rows=[row]).status_code, 200)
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
            p = self.preview(batch)
            self.assertEqual(
                p["rows"][0]["source"]["order_executions"],
                row["source"]["order_executions"],
            )
            self.assertEqual(len(p["documents"]), 2)
            self.assertTrue(all(not d["available"] for d in p["documents"]))
            self.assertEqual(self.command("undo").status_code, 200)
            self.assertEqual(self.command("redo").status_code, 200)
            self.assertEqual(self.transactions()[0]["quantity"], 100)
