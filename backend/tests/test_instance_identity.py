"""La sentinella di identita': readiness deve accorgersi che il DB e' un altro.

Il caso coperto e' quello dell'audit: il file .sqlite3 sostituito o ricreato
vuoto mentre data/ sopravvive. Lettura e scrittura passano (init_db ricrea lo
schema), ma l'ID che data/instance-id ricorda nel database non c'e' piu' -- e
l'health check deve dire 503, non benedire il file sbagliato.
"""

from __future__ import annotations

import unittest

from _api_support import ApiTestCase
from app.core.config import settings
from app.core.instance_identity import (
    ensure_instance_identity,
    verify_instance_identity,
)
from app.db.connection import get_connection


def _sentinel_file():
    return settings.data_dir / "instance-id"


def _drop_db_identity() -> None:
    """Il 'volume sostituito': un DB con lo schema ma senza l'ID atteso."""
    with get_connection() as connection:
        connection.execute("DELETE FROM app_meta WHERE key = 'instance_id'")


class InstanceIdentityTests(ApiTestCase):
    def test_first_start_writes_both_witnesses(self) -> None:
        ensure_instance_identity()

        file_id = _sentinel_file().read_text(encoding="utf-8").strip()
        self.assertTrue(file_id)
        self.assertIsNone(verify_instance_identity())
        self.assertEqual(self.client.get("/api/health").status_code, 200)

    def test_pre_init_state_is_not_a_failure(self) -> None:
        # Prima di ensure non c'e' niente da confrontare: non e' un guasto.
        self.assertIsNone(verify_instance_identity())
        self.assertEqual(self.client.get("/api/health").status_code, 200)

    def test_replaced_database_fails_readiness_and_is_not_repaired(self) -> None:
        ensure_instance_identity()
        _drop_db_identity()

        problem = verify_instance_identity()
        self.assertIsNotNone(problem)
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 503)
        # Generico verso l'esterno: il motivo sta nel log, non nella risposta.
        self.assertNotIn("instance", response.text)

        # Un riavvio NON deve benedire il file sbagliato.
        ensure_instance_identity()
        self.assertIsNotNone(verify_instance_identity())

    def test_mismatched_witnesses_fail_readiness(self) -> None:
        ensure_instance_identity()
        _sentinel_file().write_text("altro-database", encoding="utf-8")

        self.assertIsNotNone(verify_instance_identity())
        self.assertEqual(self.client.get("/api/health").status_code, 503)

    def test_missing_file_is_adopted_from_an_existing_database(self) -> None:
        # Database nato prima della sentinella: al primo avvio col nuovo codice
        # il file non esiste ancora, e si crea dall'ID del database.
        ensure_instance_identity()
        expected = _sentinel_file().read_text(encoding="utf-8")
        _sentinel_file().unlink()

        ensure_instance_identity()

        self.assertEqual(_sentinel_file().read_text(encoding="utf-8"), expected)
        self.assertIsNone(verify_instance_identity())


if __name__ == "__main__":
    unittest.main()
