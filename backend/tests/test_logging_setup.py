from __future__ import annotations

import logging
import unittest
from logging.handlers import RotatingFileHandler

import _temp
from app.core.logging_setup import setup_file_logging, teardown_file_logging


class FileLoggingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.test_dir = _temp.isolate(self, "logging", init=False)

    def tearDown(self) -> None:
        # Prima si chiudono gli handler, poi si cancella: su Windows un file
        # di log aperto rende la cartella incancellabile.
        teardown_file_logging()

    def test_records_land_in_the_rotating_file(self) -> None:
        target = setup_file_logging()

        self.assertIsNotNone(target)
        assert target is not None
        logging.getLogger("app.test.logging").info("riga di prova nel file")
        for handler in logging.getLogger().handlers:
            handler.flush()

        content = target.read_text(encoding="utf-8")
        self.assertIn("riga di prova nel file", content)
        self.assertIn("app.test.logging", content)
        self.assertIn("INFO", content)

    def test_setup_is_idempotent(self) -> None:
        setup_file_logging()
        before = len(logging.getLogger().handlers)

        setup_file_logging()

        self.assertEqual(len(logging.getLogger().handlers), before)

    def test_teardown_detaches_the_file_handlers(self) -> None:
        setup_file_logging()
        teardown_file_logging()

        root = logging.getLogger()
        self.assertFalse(
            any(isinstance(handler, RotatingFileHandler) for handler in root.handlers)
        )


if __name__ == "__main__":
    unittest.main()
