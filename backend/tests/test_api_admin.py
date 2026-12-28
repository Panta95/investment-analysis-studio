"""Confine HTTP delle rotte admin: backup su richiesta, elenco e download.

Il punto non e' rifare i test del servizio via rete, ma i confini che solo
il TestClient attraversa: il gate require_admin (un utente secondario deve
prendere 403, non un backup) e la risposta di download con il file vero.
"""

from __future__ import annotations

import unittest

from _api_support import ApiTestCase


class AdminBackupApiTests(ApiTestCase):
    def test_admin_creates_lists_and_downloads_a_backup(self) -> None:
        self.setup_and_login()

        created = self.client.post("/api/admin/backups")
        self.assertEqual(created.status_code, 200, created.text)
        payload = created.json()
        self.assertRegex(
            payload["filename"],
            r"^market_cache-\d{8}-\d{6}-\d{6}-[0-9a-f]{32}\.sqlite3$",
        )
        self.assertGreater(payload["size_bytes"], 0)
        self.assertTrue(payload["directory"].endswith("backups"))

        listed = self.client.get("/api/admin/backups")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["directory"], payload["directory"])
        filenames = [item["filename"] for item in listed.json()["results"]]
        self.assertIn(payload["filename"], filenames)

        download = self.client.get(f"/api/admin/backups/{payload['filename']}")
        self.assertEqual(download.status_code, 200)
        # L'header magico di ogni database SQLite: e' il file vero, intero.
        self.assertTrue(download.content.startswith(b"SQLite format 3"))
        self.assertEqual(len(download.content), payload["size_bytes"])

    def test_admin_can_create_list_and_download_in_a_custom_directory(self) -> None:
        self.setup_and_login()
        custom_dir = (self.test_dir / "chosen-backups").resolve()

        created = self.client.post(
            "/api/admin/backups", json={"directory": str(custom_dir)}
        )
        self.assertEqual(created.status_code, 200, created.text)
        payload = created.json()
        self.assertEqual(payload["directory"], str(custom_dir))
        self.assertTrue((custom_dir / payload["filename"]).is_file())

        listed = self.client.get(
            "/api/admin/backups", params={"directory": str(custom_dir)}
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["directory"], str(custom_dir))
        self.assertEqual(
            [item["filename"] for item in listed.json()["results"]],
            [payload["filename"]],
        )

        download = self.client.get(
            f"/api/admin/backups/{payload['filename']}",
            params={"directory": str(custom_dir)},
        )
        self.assertEqual(download.status_code, 200, download.text)
        self.assertTrue(download.content.startswith(b"SQLite format 3"))

    def test_listing_describes_the_folder_and_the_database(self) -> None:
        self.setup_and_login()
        self.client.post("/api/admin/backups")
        listed = self.client.get("/api/admin/backups").json()
        self.assertEqual(listed["keep_last"], 14)
        self.assertGreater(listed["database_bytes"], 0)
        self.assertTrue(listed["folder"]["writable"])
        self.assertTrue(listed["folder"]["default"])
        self.assertGreater(listed["folder"]["free_bytes"], 0)
        self.assertIsNotNone(listed["results"][0]["app_version"])

    def test_chosen_folder_is_checked_then_remembered(self) -> None:
        self.setup_and_login()
        chosen = (self.test_dir / "cartella-scelta").resolve()
        checked = self.client.post(
            "/api/admin/backups/folder/check", json={"directory": str(chosen)}
        )
        self.assertEqual(checked.status_code, 200, checked.text)
        self.assertTrue(checked.json()["writable"])
        # La verifica non la salva.
        self.assertNotEqual(
            self.client.get("/api/admin/backups").json()["directory"], str(chosen)
        )

        saved = self.client.put(
            "/api/admin/backups/folder", json={"directory": str(chosen)}
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertFalse(saved.json()["default"])
        created = self.client.post("/api/admin/backups").json()
        self.assertEqual(created["directory"], str(chosen))
        self.assertEqual(
            self.client.get("/api/admin/backups").json()["directory"], str(chosen)
        )

        refused = self.client.put(
            "/api/admin/backups/folder", json={"directory": "relativa"}
        )
        self.assertEqual(refused.status_code, 400, refused.text)

    def test_relative_custom_directory_is_rejected(self) -> None:
        self.setup_and_login()

        response = self.client.post(
            "/api/admin/backups", json={"directory": "relative/backups"}
        )

        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("assoluto", response.json()["detail"])

    def test_unknown_or_malicious_filename_is_a_404(self) -> None:
        self.setup_and_login()

        missing = self.client.get(
            "/api/admin/backups/market_cache-99999999-999999.sqlite3"
        )
        self.assertEqual(missing.status_code, 404)

        traversal = self.client.get("/api/admin/backups/..%2Fmarket_cache.sqlite3")
        self.assertIn(traversal.status_code, (404, 422))

    def test_secondary_user_cannot_touch_backups(self) -> None:
        self.setup_and_login()
        created = self.client.post(
            "/api/users",
            json={
                "username": "secondario",
                "password": "password-sicura",
                "display_name": None,
                "can_delete": True,
            },
        )
        self.assertEqual(created.status_code, 200, created.text)

        login = self.client.post(
            "/api/auth/login",
            json={"username": "secondario", "password": "password-sicura"},
        )
        self.assertEqual(login.status_code, 200, login.text)

        self.assertEqual(self.client.post("/api/admin/backups").status_code, 403)
        self.assertEqual(self.client.get("/api/admin/backups").status_code, 403)


if __name__ == "__main__":
    unittest.main()
