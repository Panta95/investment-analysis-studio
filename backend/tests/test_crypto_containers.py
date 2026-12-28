"""Il contenitore della dichiarazione cambia dal 1° gennaio di un anno (0.54.0).

Il cambio si salva nella storia della venue e la vista lo mostra; non puo' partire
da un anno chiuso, perche' cambierebbe quello che e' gia' stato dichiarato; si
toglie con la stessa regola.
"""

from __future__ import annotations

import unittest

from app.db import crypto_registry as registry_db
from app.db.connection import transaction
from test_crypto import CryptoApiCase


class ContainerHistoryApiTests(CryptoApiCase):
    def setUp(self) -> None:
        super().setUp()
        self.enable()
        self.venue = self.post("/crypto/venues", {"name": "Ledger · Cronos 2"})
        response = self.client.patch(
            f"/api/crypto/venues/{self.venue['id']}", json={"tax_container": "Ledger"}
        )
        self.assertEqual(response.status_code, 200, response.text)

    def change(self, year: int, container: str | None):
        return self.client.put(
            f"/api/crypto/venues/{self.venue['id']}/containers",
            json={"from_year": year, "container": container},
        )

    def close(self, year: int) -> None:
        with transaction() as connection:
            registry_db.save_tax_year(
                connection,
                self.admin_id,
                year,
                status="closed",
                origin="app",
                data={},
                import_batch_id=None,
            )

    def test_a_change_is_stored_and_shown_with_the_venue(self) -> None:
        response = self.change(2026, "  Ledger Cronos  ")
        self.assertEqual(response.status_code, 200, response.text)
        view = response.json()
        self.assertEqual(view["tax_container"], "Ledger")
        self.assertEqual(
            view["container_history"],
            [{"from_year": 2026, "container": "Ledger Cronos"}],
        )
        # Lo stesso anno si riscrive; un contenitore vuoto fa la venue da sola.
        view = self.change(2026, "").json()
        self.assertEqual(
            view["container_history"], [{"from_year": 2026, "container": None}]
        )
        listed = next(
            v
            for v in self.get("/crypto/venues")["results"]
            if v["id"] == self.venue["id"]
        )
        self.assertEqual(listed["container_history"], view["container_history"])

        response = self.client.delete(
            f"/api/crypto/venues/{self.venue['id']}/containers/2026"
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["container_history"], [])
        response = self.client.delete(
            f"/api/crypto/venues/{self.venue['id']}/containers/2026"
        )
        self.assertEqual(response.status_code, 404)

    def test_a_closed_year_cannot_be_changed(self) -> None:
        self.close(2025)
        response = self.change(2025, "Altro")
        self.assertEqual(response.status_code, 400)
        self.assertIn("2026", response.json()["detail"])
        self.assertEqual(self.change(2024, "Altro").status_code, 400)
        self.assertEqual(self.change(2026, "Altro").status_code, 200)

        self.close(2026)
        response = self.client.delete(
            f"/api/crypto/venues/{self.venue['id']}/containers/2026"
        )
        self.assertEqual(response.status_code, 400)

    def test_years_out_of_range_are_refused(self) -> None:
        self.assertEqual(self.change(1999, "X").status_code, 422)
        self.assertEqual(self.change(2199, "X").status_code, 400)


if __name__ == "__main__":
    unittest.main()
