import json
import re
import unittest
from pathlib import Path

from app.main import app
from app.version import APP_VERSION

ROOT = Path(__file__).resolve().parents[2]


class VersionTests(unittest.TestCase):
    """Una sola versione: backend, API e frontend non devono divergere."""

    def test_semantic_version_shared_by_api_and_frontend(self):
        self.assertRegex(APP_VERSION, r"^\d+\.\d+\.\d+$")
        self.assertEqual(app.version, APP_VERSION)
        package = json.loads((ROOT / "frontend/package.json").read_text())
        lock = json.loads((ROOT / "frontend/package-lock.json").read_text())
        self.assertEqual(package["version"], APP_VERSION)
        self.assertEqual(lock["version"], APP_VERSION)
        self.assertEqual(lock["packages"][""]["version"], APP_VERSION)

    def test_changelog_describes_the_current_version(self):
        changelog = (ROOT / "CHANGELOG.md").read_text()
        versions = re.findall(r"^## (\d+\.\d+\.\d+)", changelog, re.MULTILINE)
        self.assertEqual(versions[0], APP_VERSION)
