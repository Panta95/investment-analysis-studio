from __future__ import annotations

import sqlite3
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import _temp
from app.core.config import settings
from app.services.backups import BackupService
from app.services.errors import NotFoundError, ServiceError


class BackupTestCase(_temp.IsolatedDataTestCase):
    temp_name = "backups"

    def setUp(self) -> None:
        super().setUp()
        self.service = BackupService()

    def _backups_dir(self) -> Path:
        return settings.data_dir / "backups"


class CreateBackupTests(BackupTestCase):
    def test_two_backups_at_the_same_instant_are_both_preserved(self) -> None:
        with patch("app.services.backups.datetime") as clock:
            clock.now.return_value = datetime(2026, 9, 19, 12, 0, 0)
            clock.fromtimestamp.side_effect = datetime.fromtimestamp
            first = self.service.create()
            second = self.service.create()
        self.assertNotEqual(first.filename, second.filename)
        self.assertEqual(len(self.service.list()), 2)
        self.assertTrue(self.service.path_for(first.filename).is_file())

    def test_backup_is_a_valid_sqlite_copy_of_the_schema(self) -> None:
        backup = self.service.create()

        path = self._backups_dir() / backup.filename
        self.assertTrue(path.is_file())
        self.assertEqual(backup.size_bytes, path.stat().st_size)
        self.assertGreater(backup.size_bytes, 0)
        # Non basta che il file esista: deve essere un database leggibile con
        # dentro lo schema, non un byte-dump interrotto a meta'.
        connection = sqlite3.connect(path)
        try:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        finally:
            connection.close()
        self.assertIn("users", tables)
        self.assertIn("portfolio_transactions", tables)

    def test_no_temporary_leftovers_after_create(self) -> None:
        self.service.create()

        leftovers = [
            path for path in self._backups_dir().iterdir() if path.name.endswith(".tmp")
        ]
        self.assertEqual(leftovers, [])

    def test_rotation_keeps_only_the_newest_fourteen(self) -> None:
        backups_dir = self._backups_dir()
        backups_dir.mkdir(parents=True, exist_ok=True)
        # Backup finti piu' vecchi di qualunque data reale: il timestamp sta
        # nel nome, quindi l'ordinamento per nome li mette tutti in coda.
        for index in range(20):
            (backups_dir / f"market_cache-20200101-{index:02d}0000.sqlite3").touch()

        self.service.create()

        remaining = self.service.list()
        self.assertEqual(len(remaining), 14)
        # Il piu' recente e' quello vero appena creato, non un finto del 2020.
        self.assertNotIn("20200101", remaining[0].filename)

    def test_each_backup_records_app_and_schema_version(self) -> None:
        from app.db.schema import SCHEMA_VERSION
        from app.version import APP_VERSION

        created = self.service.create()
        self.assertEqual(created.app_version, APP_VERSION)
        self.assertEqual(created.schema_version, SCHEMA_VERSION)
        sidecar = Path(created.directory) / (created.filename + ".json")
        self.assertTrue(sidecar.is_file())
        # La nota non e' un backup: non compare nell'elenco.
        self.assertEqual([b.filename for b in self.service.list()], [created.filename])

    def test_rotation_removes_the_notes_too(self) -> None:
        backups_dir = self._backups_dir()
        backups_dir.mkdir(parents=True, exist_ok=True)
        for index in range(15):
            name = f"market_cache-20200101-{index:02d}0000.sqlite3"
            (backups_dir / name).touch()
            (backups_dir / (name + ".json")).write_text("{}")

        self.service.create()

        notes = sorted(p.name for p in backups_dir.iterdir() if p.suffix == ".json")
        self.assertEqual(len(notes), 14)

    def test_chosen_folder_is_remembered_only_if_writable(self) -> None:
        chosen = (self.test_dir / "scelta").resolve()
        folder = self.service.choose_directory(str(chosen))
        self.assertTrue(folder.writable)
        self.assertFalse(folder.default)
        self.assertEqual(self.service.directory_for(None), chosen)
        self.assertEqual(Path(self.service.create().directory), chosen)

        blocker = self.test_dir / "un-file"
        blocker.write_text("x")
        with self.assertRaises(ServiceError):
            self.service.choose_directory(str(blocker / "sotto"))
        self.assertEqual(self.service.directory_for(None), chosen)

        back = self.service.choose_directory(None)
        self.assertTrue(back.default)
        self.assertEqual(
            self.service.directory_for(None), self._backups_dir().resolve()
        )

    def test_list_ignores_foreign_files_in_the_folder(self) -> None:
        backups_dir = self._backups_dir()
        backups_dir.mkdir(parents=True, exist_ok=True)
        (backups_dir / "note.txt").touch()
        (backups_dir / "evil.sqlite3").touch()

        self.assertEqual(self.service.list(), [])

    def test_backup_can_use_an_absolute_custom_directory(self) -> None:
        custom_dir = self.test_dir / "external-backups"

        backup = self.service.create(custom_dir)

        self.assertEqual(backup.directory, str(custom_dir.resolve()))
        self.assertTrue((custom_dir / backup.filename).is_file())
        self.assertEqual(
            [item.filename for item in self.service.list(custom_dir)],
            [backup.filename],
        )
        self.assertEqual(
            self.service.path_for(backup.filename, custom_dir),
            custom_dir / backup.filename,
        )

    def test_custom_directory_must_be_absolute(self) -> None:
        with self.assertRaises(ServiceError):
            self.service.create("relative/backups")


class DownloadPathTests(BackupTestCase):
    def test_path_for_returns_only_real_backup_names(self) -> None:
        backup = self.service.create()

        path = self.service.path_for(backup.filename)
        self.assertEqual(path.name, backup.filename)

    def test_path_for_rejects_traversal_and_unknown_names(self) -> None:
        self.service.create()

        for filename in (
            "../market_cache.sqlite3",
            "..\\market_cache.sqlite3",
            "evil.sqlite3",
            "market_cache-99999999-999999.sqlite3",
        ):
            with self.assertRaises(NotFoundError):
                self.service.path_for(filename)


if __name__ == "__main__":
    unittest.main()
