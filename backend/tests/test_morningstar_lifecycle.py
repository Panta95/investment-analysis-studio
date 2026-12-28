"""Il primo import deve lasciare a Uvicorn il controllo dell'arresto."""

import subprocess
import sys
import unittest


class MorningstarLifecycleTests(unittest.TestCase):
    def test_first_import_preserves_the_process_sigterm_handler(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                """
import signal
from app.services import morningstar
handler = lambda signum, frame: None
signal.signal(signal.SIGTERM, handler)
morningstar.preload_mstarpy()
assert morningstar._MSTARPY_MODULE is not None, morningstar._MSTARPY_IMPORT_ERROR
assert signal.getsignal(signal.SIGTERM) is handler
morningstar.preload_mstarpy()
assert signal.getsignal(signal.SIGTERM) is handler
""",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
