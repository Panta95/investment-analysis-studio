from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.core.workers import ensure_single_worker


class EnsureSingleWorkerTests(unittest.TestCase):
    def test_absent_or_single_worker_passes(self) -> None:
        for value in (None, "", "1", " 1 "):
            env = {} if value is None else {"WEB_CONCURRENCY": value}
            with patch.dict(os.environ, env, clear=True):
                ensure_single_worker()  # nessuna eccezione

    def test_more_than_one_worker_is_refused_with_a_clear_message(self) -> None:
        with patch.dict(os.environ, {"WEB_CONCURRENCY": "2"}, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                ensure_single_worker()
        self.assertIn("un solo worker", str(ctx.exception))
        self.assertIn("WEB_CONCURRENCY", str(ctx.exception))

    def test_non_numeric_value_is_left_to_uvicorn(self) -> None:
        # Un valore non numerico fara' comunque fallire uvicorn con il suo
        # errore: la guardia non deve mascherarlo con un messaggio fuorviante.
        with patch.dict(os.environ, {"WEB_CONCURRENCY": "molti"}, clear=True):
            ensure_single_worker()


if __name__ == "__main__":
    unittest.main()
