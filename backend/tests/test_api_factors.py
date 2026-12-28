import json
import sqlite3
from unittest.mock import patch

import requests

from _api_support import ApiTestCase
from _factor_support import FIXTURES, french_zip, metadata
from app.db.connection import get_connection
from app.db.schema import SCHEMA_VERSION, init_db
from app.services.backups import BackupService
from app.services.errors import ServiceError
from app.services.factors import service as factors


class FactorApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.payload = {
            "metadata": metadata().model_dump(),
            "csv_text": "date,value\n2025-01,1.5\n2025-02,\n2025-03,-2\n",
        }

    def preview(self, payload=None):
        content = payload or self.payload
        response = self.client.post("/api/factor-series/import/preview", json=content)
        self.assertEqual(response.status_code, 200, response.text)
        return {**content, "preview_digest": response.json()["digest"]}

    def imported(self):
        response = self.client.post("/api/factor-series/import", json=self.preview())
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_catalog_is_read_only_and_does_not_download(self):
        response = self.client.get("/api/factor-series")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 8)
        self.assertTrue(all(s["current_revision"] is None for s in response.json()))
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM factor_series").fetchone()[0],
                0,
            )

    def test_preview_has_no_writes_and_commit_requires_same_input(self):
        payload = self.preview()
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM factor_series").fetchone()[0],
                0,
            )
        response = self.client.post(
            "/api/factor-series/import",
            json={**payload, "csv_text": "date,value\n2025-01,42"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self.client.post(
                "/api/factor-series/import", json=self.payload
            ).status_code,
            400,
        )
        response = self.client.post("/api/factor-series/import", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()
        self.assertEqual(item["stored_unit"], "decimal")
        self.assertEqual(item["current_revision"]["missing"], 1)
        detail = self.client.get(f"/api/factor-series/{item['id']}").json()
        self.assertEqual(
            [p["value"] for p in detail["observations"]], [0.015, None, -0.02]
        )

    def test_revisions_are_immutable_and_conflicts_do_not_overwrite(self):
        first = self.imported()
        payload = self.preview(
            {
                **self.payload,
                "series_id": first["id"],
                "expected_revision": first["current_revision"]["id"],
                "csv_text": "date,value\n2025-01,2\n2025-02,3",
            }
        )
        second = self.client.post("/api/factor-series/import", json=payload)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["current_revision"]["version"], 2)
        old = self.client.get(
            f"/api/factor-series/{first['id']}?revision_id={first['current_revision']['id']}"
        ).json()
        self.assertEqual(old["observations"][0]["value"], 0.015)
        self.assertEqual(old["current_revision"]["version"], 1)
        self.assertEqual(
            self.client.post("/api/factor-series/import", json=payload).status_code, 409
        )
        self.assertEqual(
            len(
                self.client.get(f"/api/factor-series/{first['id']}").json()["revisions"]
            ),
            2,
        )
        changed = {**payload, "metadata": {**payload["metadata"], "currency": "EUR"}}
        self.assertEqual(
            self.client.post(
                "/api/factor-series/import/preview", json=changed
            ).status_code,
            400,
        )

    def test_public_sources_refresh_all_columns_and_identical_data_are_noop(self):
        for provider, blob, count in [
            ("french_developed", french_zip(), 6),
            ("french_momentum", french_zip("french-momentum.csv"), 1),
            ("ecb_estr", (FIXTURES / "ecb-estr.csv").read_bytes(), 1),
        ]:
            with (
                self.subTest(provider=provider),
                patch(
                    "app.services.factors.service.download_source", return_value=blob
                ),
            ):
                path = f"/api/factor-series/providers/{provider}/refresh"
                response = self.client.post(path)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["updated"], count)
                self.assertEqual(self.client.post(path).json()["updated"], 0)

    def test_provider_failure_or_invalid_data_leave_previous_revision_unchanged(self):
        path = "/api/factor-series/providers/french_developed/refresh"
        with patch(
            "app.services.factors.service.download_source", return_value=french_zip()
        ):
            self.assertEqual(self.client.post(path).status_code, 200)
        before = self.client.get("/api/factor-series").json()
        with patch(
            "app.services.factors.sources.requests.get", side_effect=requests.Timeout
        ):
            self.assertEqual(self.client.post(path).status_code, 400)
        with patch(
            "app.services.factors.service.download_source",
            return_value=b"<html>bad</html>",
        ):
            self.assertEqual(self.client.post(path).status_code, 400)
        self.assertEqual(self.client.get("/api/factor-series").json(), before)

    def test_failure_mid_batch_rolls_back_all_factors(self):
        original = factors.db.save_revision
        calls = 0

        def save(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ServiceError("Guasto simulato durante la pubblicazione")
            return original(*args, **kwargs)

        with (
            patch(
                "app.services.factors.service.download_source",
                return_value=french_zip(),
            ),
            patch("app.services.factors.service.db.save_revision", side_effect=save),
        ):
            self.assertEqual(
                self.client.post(
                    "/api/factor-series/providers/french_developed/refresh"
                ).status_code,
                400,
            )
        with get_connection() as connection:
            for table in ("factor_series", "factor_revisions", "factor_observations"):
                self.assertEqual(
                    connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0
                )

    def test_truncated_provider_history_cannot_replace_complete_history(self):
        path = "/api/factor-series/providers/french_developed/refresh"
        with patch(
            "app.services.factors.service.download_source", return_value=french_zip()
        ):
            self.assertEqual(self.client.post(path).status_code, 200)
        before = self.client.get("/api/factor-series").json()
        text = ",Mkt-RF,SMB,HML,RMW,CMA,RF\n199007,1.25,0.50,-0.25,0.75,1.50,0.10\n"
        with patch(
            "app.services.factors.service.download_source",
            return_value=french_zip(text=text),
        ):
            response = self.client.post(path)
            self.assertEqual(response.status_code, 400, response.text)
            self.assertIn("copertura", response.text)
        self.assertEqual(self.client.get("/api/factor-series").json(), before)

    def test_members_can_read_but_not_import_or_refresh(self):
        item = self.imported()
        response = self.client.post(
            "/api/users",
            json={
                "username": "member",
                "password": "password-sicura",
                "role": "member",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-sicura"},
        )
        self.assertEqual(
            self.client.get(f"/api/factor-series/{item['id']}").status_code, 200
        )
        for endpoint in ("/import", "/import/preview", "/providers/ecb_estr/refresh"):
            self.assertEqual(
                self.client.post(
                    f"/api/factor-series{endpoint}", json=self.payload
                ).status_code,
                403,
            )
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/api/factor-series").status_code, 401)

    def test_revision_must_belong_to_selected_series(self):
        first, second = self.imported(), self.imported()
        response = self.client.get(
            f"/api/factor-series/{first['id']}?revision_id={second['current_revision']['id']}"
        )
        self.assertEqual(response.status_code, 404)

    def test_backup_contains_exact_revisions_and_observations(self):
        item = self.imported()
        service = BackupService()
        backup = service.create()
        with sqlite3.connect(service.path_for(backup.filename)) as connection:
            self.assertEqual(
                connection.execute("PRAGMA integrity_check").fetchone()[0], "ok"
            )
            self.assertEqual(
                connection.execute(
                    "SELECT current_revision_id FROM factor_series WHERE id=?",
                    (item["id"],),
                ).fetchone()[0],
                item["current_revision"]["id"],
            )
            self.assertEqual(
                connection.execute(
                    "SELECT value FROM factor_observations ORDER BY date"
                ).fetchall(),
                [(0.015,), (None,), (-0.02,)],
            )

    def test_repeated_startup_preserves_data(self):
        item = self.imported()
        init_db()
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("PRAGMA user_version").fetchone()[0],
                SCHEMA_VERSION,
            )
            self.assertEqual(
                connection.execute("PRAGMA foreign_key_check").fetchall(), []
            )
        self.assertEqual(
            self.client.get(f"/api/factor-series/{item['id']}").status_code, 200
        )


class FactorDataOverviewTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.payload = {
            "metadata": metadata().model_dump(),
            "csv_text": "date,value\n2025-01,1.5\n2025-02,\n2025-03,-2\n",
        }

    def imported(self):
        preview = self.client.post(
            "/api/factor-series/import/preview", json=self.payload
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertEqual(body["sample_source"], ["1.5", "", "-2"])
        response = self.client.post(
            "/api/factor-series/import",
            json={**self.payload, "preview_digest": body["digest"]},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def store_configuration(self, user_id, name, configuration):
        from app.db.connection import get_connection

        with get_connection() as connection:
            connection.execute(
                "INSERT INTO factor_configurations VALUES (?, ?, ?, ?, ?)",
                (name, user_id, name, json.dumps(configuration), "2026-11-04"),
            )

    def owner_id(self):
        return self.client.get("/api/auth/me").json()["id"]

    def test_overview_lists_own_uses_with_fixed_revision_and_counts_others(self):
        item = self.imported()
        revision = item["current_revision"]["id"]
        me = self.owner_id()
        self.store_configuration(
            me,
            "Mia",
            {
                "portfolio_id": "p",
                "factors": [
                    {"source": "series", "id": item["id"], "revision_id": revision}
                ],
                "risk_free_series_id": "ecb-estr",
            },
        )
        self.store_configuration(
            me,
            "French",
            {
                "portfolio_id": "p",
                "model": "french",
                "currency": "USD",
                "include_momentum": False,
            },
        )
        self.client.post(
            "/api/users",
            json={"username": "altro", "password": "password-sicura", "role": "member"},
        )
        from app.db.connection import get_connection

        with get_connection() as connection:
            other = connection.execute(
                "SELECT id FROM users WHERE username='altro'"
            ).fetchone()[0]
        self.store_configuration(
            other,
            "Sua",
            {"portfolio_id": "p", "factors": [{"source": "series", "id": item["id"]}]},
        )
        overview = self.client.get("/api/factor-series/overview")
        self.assertEqual(overview.status_code, 200, overview.text)
        body = overview.json()
        mine = {(u["name"], u["series_id"]): u["revision_id"] for u in body["uses"]}
        self.assertEqual(mine[("Mia", item["id"])], revision)
        self.assertIsNone(mine[("Mia", "ecb-estr")])
        self.assertIn(("French", "french-developed-rf"), mine)
        self.assertIn(("French", "french-developed-cma"), mine)
        self.assertNotIn(("French", "french-developed-wml"), mine)
        self.assertEqual(body["other_uses"], {item["id"]: 1})
        self.assertEqual(body["usd_eur"]["currency"], "USD")

    def test_delete_refuses_series_in_use_and_public_sources(self):
        item = self.imported()
        self.store_configuration(
            self.owner_id(),
            "Mia",
            {"portfolio_id": "p", "factors": [{"source": "series", "id": item["id"]}]},
        )
        response = self.client.delete(f"/api/factor-series/{item['id']}")
        self.assertEqual(response.status_code, 400)
        self.assertIn("1 configurazione", response.json()["detail"])
        from app.db.connection import get_connection

        with get_connection() as connection:
            connection.execute("DELETE FROM factor_configurations")
        self.assertEqual(
            self.client.delete(f"/api/factor-series/{item['id']}").status_code, 204
        )
        self.assertEqual(
            self.client.get(f"/api/factor-series/{item['id']}").status_code, 404
        )
        with get_connection() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM factor_observations"
                ).fetchone()[0],
                0,
            )
        self.assertEqual(
            self.client.delete("/api/factor-series/ecb-estr").status_code, 404
        )
