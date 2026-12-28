"""Prove del deploy sul Raspberry (deploy/), senza sudo, rete o dati personali.

Si verificano lo script dell'archivio
(guardia e backup notturno) e la coerenza fra manifesto, unità e file env di esempio.
"""

from __future__ import annotations

import importlib.util
import os
import re
import sqlite3
import tempfile
import tomllib
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "deploy_archive", ROOT / "deploy/archive.py"
)
archive = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(archive)

APP_ID = "analisi-investimenti"


class DataTests(unittest.TestCase):
    def test_backup_includes_uncheckpointed_wal_and_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data, destination = root / "data", root / "backup"
            data.mkdir()
            (data / "instance-id").write_text("test-identity")
            connection = sqlite3.connect(data / "market_cache.sqlite3")
            try:
                connection.executescript(
                    "PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=0;"
                    "CREATE TABLE example(value); INSERT INTO example VALUES (42);"
                    "PRAGMA user_version=18;"
                )
                archive.backup(data, destination, commit="a" * 40)
                self.assertFalse(
                    (destination / "data/market_cache.sqlite3-wal").exists()
                )
                with closing(
                    sqlite3.connect(destination / "data/market_cache.sqlite3")
                ) as copy:
                    self.assertEqual(
                        copy.execute("SELECT value FROM example").fetchall(), [(42,)]
                    )
                self.assertEqual(
                    (destination / "data/instance-id").read_text(), "test-identity"
                )
                metadata = (destination / "database.json").read_text()
                self.assertIn('"schema_version": 18', metadata)
                self.assertIn("a" * 40, metadata)
            finally:
                connection.close()

    def test_backup_contains_no_configuration_or_code(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "data"
            data.mkdir()
            with closing(sqlite3.connect(data / "market_cache.sqlite3")) as connection:
                connection.execute("CREATE TABLE example(value)")
            archive.backup(data, root / "backup")
            self.assertEqual(
                sorted(p.name for p in (root / "backup").iterdir()),
                ["data", "database.json"],
            )

    def test_missing_database_with_identity_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "instance-id").write_text("existing")
            with self.assertRaises(RuntimeError):
                archive.backup(root, root / "backup")

    def _initialized_archive(self, state: Path) -> Path:
        data = state / "data"
        data.mkdir()
        with closing(sqlite3.connect(data / "market_cache.sqlite3")) as connection:
            connection.executescript(
                "CREATE TABLE app_meta(key,value);"
                "INSERT INTO app_meta VALUES('instance_id','same-instance');"
            )
            connection.commit()
        (data / "instance-id").write_text("same-instance")
        return data

    def test_initialized_archive_cannot_be_replaced_with_empty_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "data").mkdir()
            archive.guard(state)  # prima installazione: niente DB, niente sentinella
            self.assertFalse((state / "initialized").exists())
            (state / "data").rmdir()
            data = self._initialized_archive(state)
            archive.guard(state)  # DB e identità presenti: nasce la sentinella
            self.assertEqual((state / "initialized").read_text(), "same-instance")
            archive.guard(state)
            (data / "market_cache.sqlite3").unlink()
            with self.assertRaises(RuntimeError):
                archive.guard(state)
            (data / "market_cache.sqlite3").touch()
            with self.assertRaises(RuntimeError):
                archive.guard(
                    state
                )  # anche un file vuoto allo stesso percorso è rifiutato
            (data / "instance-id").write_text("different-instance")
            with self.assertRaises(RuntimeError):
                archive.guard(state)

    def test_sentinel_copied_from_old_install_is_honoured(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            self._initialized_archive(state)
            (state / "initialized").write_text("other-instance")
            with self.assertRaises(RuntimeError):
                archive.guard(state)

    def test_code_commit_from_detached_head(self):
        with tempfile.TemporaryDirectory() as directory:
            code = Path(directory)
            (code / ".git").mkdir()
            (code / ".git/HEAD").write_text("b" * 40 + "\n")
            self.assertEqual(archive.code_commit(code), "b" * 40)
            (code / ".git/refs/heads").mkdir(parents=True)
            (code / ".git/refs/heads/main").write_text("c" * 40 + "\n")
            (code / ".git/HEAD").write_text("ref: refs/heads/main\n")
            self.assertEqual(archive.code_commit(code), "c" * 40)
            self.assertIsNone(archive.code_commit(code / "assente"))


class ScheduledTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.data = self.state / "data"
        self.data.mkdir()
        self.backups = self.state / "backups"
        self.db = sqlite3.connect(self.data / "market_cache.sqlite3")
        self.addCleanup(self.db.close)
        self.db.executescript(
            "PRAGMA journal_mode=WAL; CREATE TABLE examples(value); INSERT INTO examples VALUES(0);"
        )

    def snapshot(self, number, category="daily"):
        destination = (
            self.backups / category / f"20260101T0000{number:02d}000000Z-{number:012x}"
        )
        archive.backup(self.data, destination)
        return destination

    def scheduled(self):
        archive.scheduled_backup(self.state, self.backups, "d" * 40)

    def test_unchanged_checkpoint_and_mtime_preserve_all_old_versions(self):
        for i in range(15):
            self.db.execute("UPDATE examples SET value=?", (i,))
            self.db.commit()
            self.snapshot(i)
        before = sorted(self.backups.rglob("*"))
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        os.utime(self.data / "market_cache.sqlite3", None)
        self.scheduled()
        self.scheduled()
        self.assertEqual(sorted(self.backups.rglob("*")), before)
        self.assertEqual(len(archive.managed_backups(self.backups / "daily")), 15)

    def test_changed_wal_creates_snapshot_then_rotates_by_count(self):
        for i in range(14):
            self.snapshot(i)
        self.db.execute("INSERT INTO examples VALUES(42)")
        self.db.commit()
        self.scheduled()
        copies = archive.managed_backups(self.backups / "daily")
        self.assertEqual(len(copies), 14)
        with closing(sqlite3.connect(copies[0] / "data/market_cache.sqlite3")) as copy:
            self.assertEqual(
                copy.execute("SELECT value FROM examples").fetchall(), [(0,), (42,)]
            )
        self.assertIn("d" * 40, (copies[0] / "database.json").read_text())

    def test_preupdate_also_prevents_duplicate_nightly_backup(self):
        self.snapshot(0, "pre-update")
        self.scheduled()
        self.assertEqual(archive.managed_backups(self.backups / "daily"), [])

    def test_hl_preupdate_copies_are_ignored(self):
        # hl copia il DB come file singolo in pre-update/: non è un backup di questo formato.
        (self.backups / "pre-update").mkdir(parents=True)
        (self.backups / "pre-update/market_cache.sqlite3.20261123-180000").write_bytes(
            b"x"
        )
        self.scheduled()
        self.assertEqual(len(archive.managed_backups(self.backups / "daily")), 1)

    def test_write_during_backup_does_not_mix_two_database_versions(self):
        original = archive.database_digest
        first = True

        def concurrent_write(connection):
            nonlocal first
            digest = original(connection)
            if first:
                first = False
                self.db.execute("INSERT INTO examples VALUES(99)")
                self.db.commit()
            return digest

        with patch.object(archive, "database_digest", side_effect=concurrent_write):
            destination = self.snapshot(0)
        with closing(
            sqlite3.connect(destination / "data/market_cache.sqlite3")
        ) as copy:
            self.assertEqual(
                copy.execute("SELECT value FROM examples").fetchall(), [(0,)]
            )
        self.assertEqual(
            self.db.execute("SELECT value FROM examples").fetchall(), [(0,), (99,)]
        )

    def test_corrupted_previous_backup_is_replaced_even_when_db_unchanged(self):
        previous = self.snapshot(0)
        (previous / "data/market_cache.sqlite3").write_bytes(b"corrupted")
        self.scheduled()
        self.assertEqual(len(archive.managed_backups(self.backups / "daily")), 2)
        self.assertTrue(previous.exists())

    def test_failure_never_publishes_partial_backup_or_rotates_existing(self):
        (self.data / "instance-id").write_text("x")
        previous = self.snapshot(0)
        self.db.execute("INSERT INTO examples VALUES(1)")
        self.db.commit()
        with patch.object(archive.shutil, "copy2", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.scheduled()
        self.assertEqual(archive.managed_backups(self.backups / "daily"), [previous])
        self.assertEqual(list((self.backups / "daily").glob(".pending-*")), [])

    def test_empty_initial_install_does_not_create_database_or_fake_backup(self):
        empty = self.state / "empty"
        (empty / "data").mkdir(parents=True)
        archive.scheduled_backup(empty, self.backups)
        self.assertEqual(list((empty / "data").iterdir()), [])
        self.assertFalse(self.backups.exists())

    def test_deleting_data_changes_digest(self):
        self.snapshot(0)
        self.db.execute("DELETE FROM examples")
        self.db.commit()
        self.scheduled()
        self.assertEqual(len(archive.managed_backups(self.backups / "daily")), 2)


class ManifestTests(unittest.TestCase):
    """Coerenza fra manifesto, unità e file env."""

    @classmethod
    def setUpClass(cls):
        cls.manifest = tomllib.loads((ROOT / "deploy/app.toml").read_text())
        cls.units = {
            p.name: p.read_text()
            for p in (ROOT / "deploy/systemd").iterdir()
            if p.is_file()
        }

    def test_declared_units_exist_and_nothing_else(self):
        e = self.manifest["esecuzione"]
        declared = set(e["servizi"]) | set(e["timer"])
        declared |= {t.removesuffix(".timer") + ".service" for t in e["timer"]}
        self.assertEqual(set(self.units), declared)
        self.assertIn(f"{APP_ID}.service", e["servizi"])

    def test_units_follow_the_standard(self):
        for name, text in self.units.items():
            if not name.endswith(".service"):
                continue
            for line in (
                f"User={APP_ID}",
                f"Group={APP_ID}",
                "NoNewPrivileges=yes",
                "PrivateTmp=yes",
                "ProtectSystem=strict",
                "ProtectHome=yes",
                "UMask=0077",
                f"StateDirectory={APP_ID}",
            ):
                self.assertIn(line + "\n", text, f"{name}: manca {line}")
            self.assertNotIn("/var/opt", text)
            self.assertNotIn("/etc/opt", text)
            for script in re.findall(r"/opt/analisi-investimenti/(\S+\.py)", text):
                self.assertTrue(
                    (ROOT / script).is_file(), f"{name}: {script} non esiste"
                )

    def test_main_unit_uses_env_file_and_port_variables(self):
        text = self.units[f"{APP_ID}.service"]
        self.assertIn(f"EnvironmentFile=/etc/{APP_ID}/{APP_ID}.env\n", text)
        self.assertIn("--host ${ANALISI_HOST} --port ${ANALISI_PORT} --workers 1", text)

    def test_env_example_matches_manifest(self):
        prefix = self.manifest["app"]["prefisso_env"]
        values = {}
        for line in (ROOT / f"deploy/{APP_ID}.env.example").read_text().splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                self.assertTrue(key.startswith(prefix), key)
                values[key] = value
        self.assertEqual(values[f"{prefix}HOST"], self.manifest["rete"]["bind"])
        self.assertEqual(values[f"{prefix}PORT"], str(self.manifest["rete"]["porta"]))
        self.assertEqual(values[f"{prefix}CRYPTO_SECRETS_KEY"], "")

    def test_backup_paths_match_state_directory(self):
        self.assertEqual(
            self.manifest["backup"]["sqlite"],
            [f"/var/lib/{APP_ID}/data/market_cache.sqlite3"],
        )


if __name__ == "__main__":
    unittest.main()
