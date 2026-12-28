"""Prova che il gate fallisca anche se l'app assorbe l'errore di rete."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class OfflineRunnerTests(unittest.TestCase):
    def test_swallowed_http_socket_and_native_curl_fail_the_runner(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "leak_probe.py").write_text("""
import unittest, socket, requests
from curl_cffi import Curl
class Leak(unittest.TestCase):
    def test_swallowed(self):
        for operation in [lambda: requests.get("https://example.invalid/"), lambda: socket.getaddrinfo("example.invalid",443), lambda: Curl().perform()]:
            try:
                operation()
            except Exception:
                pass
""")
            result = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve().parents[1] / "run_tests.py"),
                    "leak_probe",
                ],
                env={**os.environ, "PYTHONPATH": directory},
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Tentativi di rete esterna: 3", result.stdout)
