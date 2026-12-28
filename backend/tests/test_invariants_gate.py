import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch


class InvariantsGateTests(unittest.TestCase):
    def test_strict_mode_rejects_a_skipped_check(self):
        path = Path(__file__).resolve().parents[2] / "tools/checks/invariants.py"
        spec = importlib.util.spec_from_file_location("invariants_probe", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with (
            patch.object(module, "call"),
            patch.object(module, "Context"),
            patch.object(
                module,
                "run",
                return_value=iter([("SALTATO", "empty", "fixture incompleta")]),
            ),
            patch("sys.argv", ["invariants.py", "--strict"]),
        ):
            self.assertEqual(module.main(), 1)
