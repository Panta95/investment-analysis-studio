from __future__ import annotations

import sqlite3
import unittest
from datetime import UTC, datetime, timedelta

import _temp
from app.core.config import settings
from app.db import automation as store
from app.db.connection import get_connection, read_snapshot, transaction
from app.db.instrument_cards import insert_instrument_card
from app.services.automation import task
from app.services.instrument_cards import InstrumentCardService


class DatabaseTestCase(_temp.IsolatedDataTestCase):
    temp_name = "database"


class CardListTests(DatabaseTestCase):
    """Il JSON grezzo dei provider pesa centinaia di KB per scheda: la lista non
    lo legge e non lo invia, il dettaglio si'."""

    def test_list_omits_raw_sources_and_detail_keeps_them(self) -> None:
        card = insert_instrument_card(
            {
                "primary_identifier": "IE00B4L5Y983",
                "primary_identifier_type": "isin",
                "isin": "IE00B4L5Y983",
                "name": "World",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
                "raw_sources": {"morningstar": {"pagina": "x" * 1000}},
            }
        )
        service = InstrumentCardService()

        listed = service.list_cards().model_dump(mode="json")["results"][0]
        detail = service.get(str(card["id"])).model_dump(mode="json")

        self.assertNotIn("raw_sources", listed)
        self.assertEqual(listed["name"], "World")
        self.assertEqual(detail["raw_sources"]["morningstar"]["pagina"], "x" * 1000)


class ReadSnapshotTests(DatabaseTestCase):
    def test_rejects_writes(self) -> None:
        with self.assertRaises(sqlite3.OperationalError):
            with read_snapshot() as connection:
                connection.execute(
                    "INSERT INTO app_meta (key, value) VALUES ('prova', 'x')"
                )

    def test_does_not_block_writers_and_keeps_its_instant(self) -> None:
        with read_snapshot() as connection:
            before = connection.execute("SELECT COUNT(*) FROM app_meta").fetchone()[0]
            # Un altro scrittore committa mentre la lettura e' aperta: in WAL non
            # aspetta, e la lettura continua a vedere il proprio istante.
            writer = sqlite3.connect(settings.db_path, timeout=0)
            try:
                writer.execute(
                    "INSERT INTO app_meta (key, value) VALUES ('prova', 'x')"
                )
                writer.commit()
            finally:
                writer.close()
            after = connection.execute("SELECT COUNT(*) FROM app_meta").fetchone()[0]

        self.assertEqual(before, after)
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM app_meta").fetchone()[0],
                before + 1,
            )


class AutomationRunRetentionTests(DatabaseTestCase):
    def test_finishing_a_run_drops_runs_older_than_retention(self) -> None:
        now = datetime(2026, 10, 30, 12, tzinfo=UTC)
        old = task("quotes", "card-a", "A", "2026-06-01", "2026-06-01:quotes")
        recent = task("quotes", "card-b", "B", "2026-10-01", "2026-10-01:quotes")
        old_run = store.claim(old, now - timedelta(days=store.RUN_RETENTION_DAYS + 1))
        recent_run = store.claim(recent, now - timedelta(days=29))
        assert old_run and recent_run
        store.finish(old_run, old, {"status": "updated"}, now - timedelta(days=95))

        current = task("quotes", "card-a", "A", "2026-10-30", "2026-10-30:quotes")
        current_run = store.claim(current, now)
        assert current_run
        store.finish(current_run, current, {"status": "updated"}, now)

        ids = {run["id"] for run in store.runs()}
        self.assertEqual(ids, {recent_run, current_run})


class MigrationIndexTests(DatabaseTestCase):
    def test_lookups_and_cascades_use_an_index(self) -> None:
        with transaction() as connection:
            plans = {
                sql: " ".join(
                    str(row[3])
                    for row in connection.execute(f"EXPLAIN QUERY PLAN {sql}")
                )
                for sql in (
                    (
                        "SELECT MAX(finished_at) FROM automation_runs"
                        " WHERE target='quotes' AND status='updated'"
                    ),
                    "SELECT 1 FROM import_rows WHERE document_id='x'",
                    "SELECT 1 FROM target_model_cards WHERE card_id='x'",
                    "SELECT 1 FROM account_movements WHERE transfer_group='x'",
                    "SELECT 1 FROM instrument_cards WHERE UPPER(TRIM(isin))='X'",
                )
            }
        for sql, plan in plans.items():
            with self.subTest(sql=sql):
                self.assertIn("USING", plan)
                self.assertNotIn("SCAN", plan.replace("COVERING", ""))


if __name__ == "__main__":
    unittest.main()
