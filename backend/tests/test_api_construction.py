import base64
import copy
import json
import sqlite3
import time
from unittest.mock import patch

import _temp
from _api_support import ApiTestCase
from _cma_support import config, import_payload, pdf_bytes, workbook_bytes
from app.core.config import settings
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.db.schema import init_db
from app.services.construction_jobs import construction_jobs


class ConstructionApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.payload = import_payload()
        preview = self.client.post("/api/cma/import/preview", json=self.payload)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.payload["preview_token"] = preview.json()["preview_token"]
        response = self.client.post("/api/cma/import", json=self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.edition = response.json()
        self.config = config(self.edition)

    def tearDown(self):
        construction_jobs.shutdown()
        super().tearDown()

    def test_pdf_matches_excel_and_rejects_lost_last_row(self):
        result = self.client.post(
            "/api/cma/import/preview", json=import_payload(pdf_bytes(), "cma.pdf")
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["data"]["assets"], self.edition["assets"])
        self.assertEqual(
            result.json()["data"]["correlation"], self.edition["correlation"]
        )
        missing = self.client.post(
            "/api/cma/import/preview",
            json=import_payload(pdf_bytes(missing_last=True), "cma.pdf"),
        )
        self.assertEqual(missing.status_code, 400)

    def test_idempotent_import_percent_units_and_revision_pin(self):
        self.assertEqual(
            self.client.post("/api/cma/import", json=self.payload).json()["id"],
            self.edition["id"],
        )
        percent = import_payload(workbook_bytes(percent_cells=True))
        r = self.client.post("/api/cma/import/preview", json=percent)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["assets"], self.edition["assets"])

        def literal_percent(sheet):
            for row in sheet.iter_rows(min_row=3, min_col=2, max_col=5):
                for cell in row:
                    cell.number_format = '0.00"%"'

        literal = self.client.post(
            "/api/cma/import/preview",
            json=import_payload(workbook_bytes(literal_percent)),
        )
        self.assertEqual(literal.status_code, 200, literal.text)
        self.assertEqual(literal.json()["data"]["assets"], self.edition["assets"])
        altered = {**self.payload, "as_of": "2025-10-01"}
        self.assertEqual(
            self.client.post("/api/cma/import", json=altered).status_code, 409
        )
        self.assertEqual(len(self.client.get("/api/cma").json()), 1)

    def test_parser_rejects_missing_reordered_or_wrong_columns(self):
        mutations = [
            lambda s: setattr(s["C5"], "value", None),
            lambda s: setattr(s["F2"], "value", "Gold"),
            lambda s: setattr(s["G4"], "value", 0.9),
            lambda s: setattr(s["A1"], "value", "USD assumptions"),
            lambda s: setattr(s["C2"], "value", "Arithmetic Return 2025 (%)"),
        ]
        for mutate in mutations:
            r = self.client.post(
                "/api/cma/import/preview", json=import_payload(workbook_bytes(mutate))
            )
            self.assertEqual(r.status_code, 400, r.text)
        r = self.client.post(
            "/api/cma/import/preview",
            json={**self.payload, "columns": {"arithmetic": "E"}},
        )
        self.assertEqual(r.status_code, 400)

    def test_project_conflict_and_incomplete_draft(self):
        values = {"name": "Progetto", "configuration": self.config}
        r = self.client.post("/api/construction/projects", json=values)
        self.assertEqual(r.status_code, 200, r.text)
        project = r.json()
        listed = self.client.get("/api/construction/projects").json()[0]
        self.assertEqual(listed["edition_id"], self.config["edition_id"])
        self.assertEqual(listed["allocations"], len(self.config["allocations"]))
        self.assertEqual(listed["scenarios"], len(self.config["scenarios"]))
        self.assertNotIn("configuration", listed)
        path = f"/api/construction/projects/{project['id']}"
        self.assertEqual(
            self.client.put(path, json={**values, "expected_revision": 0}).status_code,
            409,
        )
        self.assertEqual(
            self.client.put(path, json={**values, "expected_revision": 1}).json()[
                "revision"
            ],
            1,
        )
        incomplete = copy.deepcopy(values)
        incomplete["configuration"]["allocations"][0]["positions"] = []
        self.assertEqual(
            self.client.put(
                path, json={**incomplete, "expected_revision": 1}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/construction/preview", json=incomplete["configuration"]
            ).status_code,
            400,
        )

    def test_matrix_corrections_require_acceptance_and_larger_changes_block(self):
        def changed_sheet(sheet, correlation):
            for row in range(5, 8):
                sheet.cell(row, 3).value = 5
                sheet.cell(row, 4).value = 1
                for col in range(8, 11):
                    sheet.cell(row, col).value = (
                        1 if col - 8 == row - 5 else correlation
                    )

        for coefficient, expected in [(-0.501, 200), (-0.55, 400)]:
            payload = import_payload(
                workbook_bytes(lambda s: changed_sheet(s, coefficient))
            )
            preview = self.client.post("/api/cma/import/preview", json=payload).json()
            edition = self.client.post(
                "/api/cma/import",
                json={**payload, "preview_token": preview["preview_token"]},
            ).json()
            configuration = config(edition)
            configuration["allocations"][0]["positions"] = [
                {"asset_id": "developed-world-equity", "weight_pct": 40},
                {"asset_id": "euro-government-bonds", "weight_pct": 30},
                {"asset_id": "gold", "weight_pct": 30},
            ]
            response = self.client.post("/api/construction/preview", json=configuration)
            self.assertEqual(response.status_code, expected, response.text)
            if expected == 200:
                self.assertTrue(response.json()["snapshot"]["corrections"])
                body = {
                    "configuration": configuration,
                    "preview_token": response.json()["preview_token"],
                }
                self.assertEqual(
                    self.client.post("/api/construction/runs", json=body).status_code,
                    400,
                )
                accepted = self.client.post(
                    "/api/construction/runs", json={**body, "accept_corrections": True}
                )
                self.assertEqual(accepted.status_code, 202, accepted.text)
                construction_jobs.thread.join(30)
                self.assertEqual(
                    self.client.get(
                        f"/api/construction/runs/{accepted.json()['id']}"
                    ).json()["status"],
                    "completed",
                )

    def card(self, kind="etf"):
        return insert_instrument_card(
            {
                "primary_identifier": "CMA-" + kind,
                "primary_identifier_type": "ticker",
                "instrument_type": kind,
                "name": "Fondo sintetico",
                "currency": "EUR",
                "status": "active",
                "expense_ratio": 0.002,
                "morningstar_item_range": 0,
            }
        )["id"]

    def test_mapping_cost_freeze_and_model_creation_receipt(self):
        card = self.card()
        values = {
            "edition_id": self.edition["id"],
            "card_id": card,
            "exposures": [{"asset_id": "developed-world-equity", "weight_pct": 100}],
            "confirmed": True,
        }
        r = self.client.post("/api/construction/mappings", json=values)
        self.assertEqual(r.status_code, 200, r.text)
        mapping = r.json()
        self.assertEqual(
            self.client.post("/api/construction/mappings", json=values).status_code, 409
        )
        self.config["allocations"][0].update(
            kind="instruments",
            positions=[
                {"card_id": card, "mapping_id": mapping["id"], "weight_pct": 100}
            ],
        )
        preview = self.client.post("/api/construction/preview", json=self.config).json()
        self.assertEqual(preview["snapshot"]["allocations"][0]["costs"], [0.002])
        request = {
            "configuration": self.config,
            "allocation_id": "a",
            "name": "Creato da CMA",
            "request_id": "one",
        }
        created = self.client.post("/api/construction/models", json=request)
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(
            created.json()["id"],
            self.client.post("/api/construction/models", json=request).json()["id"],
        )
        imported = self.client.get(
            f"/api/construction/models/{created.json()['id']}"
        ).json()
        self.assertEqual(imported["positions"][0]["weight_pct"], 100)
        with get_connection() as c:
            c.execute(
                "UPDATE instrument_cards SET expense_ratio=.003 WHERE id=?", (card,)
            )
        stale = self.client.post(
            "/api/construction/runs",
            json={
                "configuration": self.config,
                "preview_token": preview["preview_token"],
            },
        )
        self.assertEqual(stale.status_code, 409)
        stock = self.card("stock")
        self.assertEqual(
            self.client.post(
                "/api/construction/mappings", json={**values, "card_id": stock}
            ).status_code,
            400,
        )

    def test_run_persistence_export_restart_and_backup(self):
        project = self.client.post(
            "/api/construction/projects",
            json={"name": "Da ripristinare", "configuration": self.config},
        ).json()
        mapping = self.client.post(
            "/api/construction/mappings",
            json={
                "edition_id": self.edition["id"],
                "card_id": self.card(),
                "exposures": [
                    {"asset_id": "developed-world-equity", "weight_pct": 100}
                ],
                "confirmed": True,
            },
        ).json()
        preview = self.client.post("/api/construction/preview", json=self.config)
        self.assertEqual(preview.status_code, 200, preview.text)
        response = self.client.post(
            "/api/construction/runs",
            json={
                "configuration": self.config,
                "preview_token": preview.json()["preview_token"],
                "project_id": project["id"],
            },
        )
        self.assertEqual(response.status_code, 202, response.text)
        identifier = response.json()["id"]
        construction_jobs.thread.join(timeout=30)
        result = self.client.get(f"/api/construction/runs/{identifier}").json()
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["result"]["paths"], 10000)
        export = self.client.get(
            f"/api/construction/runs/{identifier}/export?format=csv"
        )
        self.assertIn("terminal_median", export.json()["content"])
        before = result["snapshot"]
        construction_jobs.startup()
        self.assertEqual(
            self.client.get(f"/api/construction/runs/{identifier}").json()["snapshot"],
            before,
        )
        backup = self.test_dir / "backup.sqlite3"
        with sqlite3.connect(settings.db_path) as src, sqlite3.connect(backup) as dst:
            src.backup(dst)
        with sqlite3.connect(backup) as c:
            self.assertEqual(
                json.loads(
                    c.execute("SELECT snapshot_json FROM construction_runs").fetchone()[
                        0
                    ]
                ),
                before,
            )
            self.assertEqual(
                c.execute("SELECT original FROM cma_editions").fetchone()[0],
                base64.b64decode(self.payload["content_base64"]),
            )
        with _temp.overridden_settings(db_path=backup):
            init_db()
            restored = self.client.get(f"/api/construction/runs/{identifier}").json()
            self.assertEqual(restored["snapshot"], before)
            self.assertEqual(restored["result"], result["result"])
            self.assertEqual(
                self.client.get(f"/api/construction/projects/{project['id']}").json()[
                    "configuration"
                ],
                project["configuration"],
            )
            self.assertEqual(
                self.client.get(
                    f"/api/construction/mappings?edition_id={self.edition['id']}"
                ).json()[0]["id"],
                mapping["id"],
            )

    def test_concurrent_worker_cancel_and_interrupted_status(self):
        from app.services.construction_math import SimulationCancelled

        def slow(snapshot, cancelled, progress):
            while not cancelled():
                time.sleep(0.005)
            raise SimulationCancelled()

        preview = self.client.post("/api/construction/preview", json=self.config).json()
        body = {"configuration": self.config, "preview_token": preview["preview_token"]}
        with patch("app.services.construction_jobs.simulate", slow):
            r = self.client.post("/api/construction/runs", json=body)
            identifier = r.json()["id"]
            self.assertEqual(
                self.client.post("/api/construction/runs", json=body).status_code, 409
            )
            self.client.post(f"/api/construction/runs/{identifier}/cancel")
            construction_jobs.thread.join(5)
            self.assertEqual(
                self.client.get(f"/api/construction/runs/{identifier}").json()[
                    "status"
                ],
                "cancelled",
            )
        with get_connection() as c:
            c.execute(
                "UPDATE construction_runs SET status='running' WHERE id=?",
                (identifier,),
            )
        construction_jobs.startup()
        self.assertEqual(
            self.client.get(f"/api/construction/runs/{identifier}").json()["status"],
            "interrupted",
        )

    def test_user_isolation_and_admin_permissions(self):
        project = self.client.post(
            "/api/construction/projects",
            json={"name": "Privato", "configuration": self.config},
        ).json()
        self.client.post(
            "/api/users",
            json={"username": "other", "password": "password-sicura", "role": "member"},
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-sicura"}
        )
        self.assertEqual(len(self.client.get("/api/cma").json()), 1)
        self.assertEqual(self.client.get("/api/construction/projects").json(), [])
        self.assertEqual(
            self.client.get(f"/api/construction/projects/{project['id']}").status_code,
            404,
        )
        self.assertEqual(
            self.client.post("/api/cma/import/preview", json=self.payload).status_code,
            403,
        )
