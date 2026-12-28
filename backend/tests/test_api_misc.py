"""Confini HTTP trasversali: health, static fallback, limiti e validazioni."""

from __future__ import annotations

import _temp
from _api_support import ApiTestCase
from app.core.body_limit import MAX_BODY_BYTES


class HealthTests(ApiTestCase):
    def test_health_ok(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_health_failure_is_generic(self) -> None:
        """Il 503 non deve far trapelare percorsi o messaggi SQLite."""
        broken = self.test_dir / "non-esiste" / "db.sqlite3"
        with _temp.overridden_settings(db_path=broken):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 503)
        detail = response.json()["detail"]
        self.assertEqual(detail, "Servizio non disponibile.")


class StaticFallbackTests(ApiTestCase):
    def test_fonts_are_binary_and_missing_assets_never_become_html(self) -> None:
        dist = self.test_dir / "dist"
        fonts = dist / "fonts"
        fonts.mkdir(parents=True)
        (dist / "index.html").write_text("<!doctype html><title>app</title>")
        binary = b"wOF2\x00\x01font-test"
        (fonts / "test.woff2").write_bytes(binary)
        with _temp.overridden_settings(frontend_dist_dir=dist):
            response = self.client.get("/fonts/test.woff2")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "font/woff2")
            self.assertEqual(response.content, binary)
            self.assertEqual(self.client.head("/fonts/test.woff2").status_code, 200)
            for path in (
                "/fonts/missing.woff2",
                "/assets/missing.js",
                "/missing.css",
                "/fonts",
                "/api",
            ):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 404, path)
                self.assertNotIn("text/html", response.headers["content-type"])

    def test_font_paths_cannot_escape_the_font_directory(self) -> None:
        dist = self.test_dir / "dist"
        (dist / "fonts").mkdir(parents=True)
        (dist / "private.txt").write_text("not a font")
        with _temp.overridden_settings(frontend_dist_dir=dist):
            response = self.client.get("/fonts/..%2Fprivate.txt")
            self.assertEqual(response.status_code, 404)
            self.assertNotIn("not a font", response.text)

    def test_missing_dist_returns_503_page(self) -> None:
        empty_dist = self.test_dir / "dist-vuota"
        with _temp.overridden_settings(frontend_dist_dir=empty_dist):
            for path in ("/", "/portfolios/qualunque"):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 503, path)
                self.assertIn("Frontend non compilato", response.text)

    def test_existing_dist_is_served_also_as_spa_fallback(self) -> None:
        dist = self.test_dir / "dist"
        dist.mkdir()
        (dist / "index.html").write_text(
            "<!doctype html><title>app</title>", encoding="utf-8"
        )
        with _temp.overridden_settings(frontend_dist_dir=dist):
            for path in ("/", "/portfolios/qualunque"):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200, path)
                self.assertIn("text/html", response.headers["content-type"])

    def test_index_is_revalidated_and_hashed_assets_are_immutable(self) -> None:
        """Dopo un aggiornamento basta un F5: index.html non resta in cache."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.main import _HashedAssets

        dist = self.test_dir / "dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "fonts").mkdir()
        (dist / "index.html").write_text("<!doctype html><title>app</title>")
        (dist / "assets" / "index-abc123.js").write_text("console.log(1)")
        (dist / "fonts" / "f.woff2").write_bytes(b"wOF2")
        with _temp.overridden_settings(frontend_dist_dir=dist):
            for path in ("/", "/portfolios/qualunque"):
                response = self.client.get(path)
                self.assertEqual(response.headers["cache-control"], "no-cache", path)
            font = self.client.get("/fonts/f.woff2")
            self.assertIn("max-age", font.headers["cache-control"])

        assets = FastAPI()
        assets.mount("/assets", _HashedAssets(directory=dist / "assets"))
        with TestClient(assets) as client:
            response = client.get("/assets/index-abc123.js")
            self.assertEqual(response.status_code, 200)
            self.assertIn("immutable", response.headers["cache-control"])
            again = client.get(
                "/assets/index-abc123.js",
                headers={"if-none-match": response.headers["etag"]},
            )
            self.assertEqual(again.status_code, 304)
            self.assertIn("immutable", again.headers["cache-control"])

    def test_presence_reports_the_server_version(self) -> None:
        from app.version import APP_VERSION

        self.setup_and_login()
        response = self.client.post("/api/presence")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["app_version"], APP_VERSION)

    def test_unknown_api_route_is_404_not_html(self) -> None:
        response = self.client.get("/api/rotta-inesistente")
        self.assertEqual(response.status_code, 404)


class CashflowValidationTests(ApiTestCase):
    def test_inverted_date_range_is_422(self) -> None:
        self.setup_and_login()
        response = self.client.get(
            "/api/cashflow", params={"date_from": "2026-02-01", "date_to": "2026-01-01"}
        )
        self.assertEqual(response.status_code, 422)

    def test_valid_range_is_200(self) -> None:
        self.setup_and_login()
        response = self.client.get(
            "/api/cashflow", params={"date_from": "2026-01-01", "date_to": "2026-02-01"}
        )
        self.assertEqual(response.status_code, 200)


class BodyLimitTests(ApiTestCase):
    def test_oversized_body_is_413(self) -> None:
        self.setup_and_login()
        oversized = b"x" * (MAX_BODY_BYTES + 1)
        response = self.client.post(
            "/api/accounts",
            content=oversized,
            headers={"content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 413)
        # E niente deve essere stato scritto.
        self.assertEqual(self.client.get("/api/accounts").json()["total"], 0)

    def test_normal_body_passes(self) -> None:
        self.setup_and_login()
        response = self.client.post(
            "/api/accounts", json={"name": "Conto", "opening_balance": 1}
        )
        self.assertEqual(response.status_code, 200)


class CsvSizeLimitTests(ApiTestCase):
    def test_csv_text_above_field_limit_is_422(self) -> None:
        self.setup_and_login()
        huge_csv = "a" * 2_000_001
        response = self.client.post(
            "/api/cards/qualunque/holdings/refresh",
            json={"source_type": "manual_csv", "csv_text": huge_csv},
        )
        self.assertEqual(response.status_code, 422)
