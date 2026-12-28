"""Configurazione sul Raspberry: prefisso ANALISI_ e cartella dati da systemd.

Con `hl` il file env ha i nomi con il prefisso dell'app e i dati stanno nella
StateDirectory di systemd; in sviluppo resta tutto come prima (.env senza prefisso,
DATA_DIR o backend/data).
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.core import config


class PrefixTests(unittest.TestCase):
    def test_prefixed_names_become_plain_names(self):
        environ = {
            "ANALISI_SESSION_TTL_HOURS": "48",
            "ANALISI_CRYPTO_SECRETS_KEY": "chiave",
            "SESSION_COOKIE_SECURE": "false",
            "ANALISI_": "nome vuoto",
        }
        config.adotta_prefisso(environ)
        self.assertEqual(environ["SESSION_TTL_HOURS"], "48")
        self.assertEqual(environ["CRYPTO_SECRETS_KEY"], "chiave")
        self.assertEqual(environ["SESSION_COOKIE_SECURE"], "false")
        self.assertNotIn("", environ)

    def test_prefixed_name_wins_over_plain_name(self):
        environ = {"ANALISI_SESSION_TTL_HOURS": "48", "SESSION_TTL_HOURS": "720"}
        config.adotta_prefisso(environ)
        self.assertEqual(environ["SESSION_TTL_HOURS"], "48")


class DataDirTests(unittest.TestCase):
    def settings_with(self, **environ):
        with patch.dict(os.environ, environ, clear=False):
            for name in ("DATA_DIR", "STATE_DIRECTORY"):
                if name not in environ:
                    os.environ.pop(name, None)
            return config.Settings()

    def test_state_directory_gives_data_subfolder(self):
        s = self.settings_with(STATE_DIRECTORY="/var/lib/analisi-investimenti")
        self.assertEqual(s.data_dir, Path("/var/lib/analisi-investimenti/data"))
        self.assertEqual(
            s.db_path, Path("/var/lib/analisi-investimenti/data/market_cache.sqlite3")
        )

    def test_data_dir_wins_over_state_directory(self):
        s = self.settings_with(DATA_DIR="/tmp/prova", STATE_DIRECTORY="/var/lib/x")
        self.assertEqual(s.data_dir, Path("/tmp/prova"))

    def test_without_either_the_backend_folder_is_used(self):
        s = self.settings_with()
        self.assertEqual(s.data_dir, config.BACKEND_DIR / "data")


class CommitTests(unittest.TestCase):
    def test_commit_from_detached_head_or_branch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(config, "PROJECT_DIR", root):
                self.assertIsNone(config.installed_commit())
                (root / ".git/refs/heads").mkdir(parents=True)
                (root / ".git/HEAD").write_text("a" * 40 + "\n")
                self.assertEqual(config.installed_commit(), "a" * 40)
                (root / ".git/refs/heads/main").write_text("b" * 40 + "\n")
                (root / ".git/HEAD").write_text("ref: refs/heads/main\n")
                self.assertEqual(config.installed_commit(), "b" * 40)
                (root / "COMMIT").write_text("c" * 40 + "\n")
                self.assertEqual(config.installed_commit(), "c" * 40)


if __name__ == "__main__":
    unittest.main()
