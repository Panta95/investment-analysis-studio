"""Il catalogo delle API in docs/technical/api-catalogo.md segue il codice.

Una rotta nuova, tolta o cambiata (parametri, corpo, area del token) fa fallire
questo test finche' non si rigenera il file con tools/docs/api_catalog.py.
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools/docs/api_catalog.py"


def _load():
    spec = importlib.util.spec_from_file_location("api_catalog_probe", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class ApiCatalogTests(unittest.TestCase):
    def test_the_catalog_is_up_to_date(self) -> None:
        catalog = _load()
        current = catalog.OUTPUT.read_text(encoding="utf-8")
        self.assertEqual(
            current,
            catalog.build(),
            "docs/technical/api-catalogo.md non e' aggiornato: eseguire "
            "backend/.venv/bin/python tools/docs/api_catalog.py",
        )

    def test_every_operation_is_listed_once(self) -> None:
        catalog = _load()
        text = catalog.build()
        from app.services import api_token_areas

        for method, path in api_token_areas.operations():
            self.assertEqual(text.count(f"`{method} {path}`"), 1, f"{method} {path}")

    def test_types_are_short(self) -> None:
        render = _load().render_type
        self.assertEqual(
            render({"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]}),
            "date?",
        )
        self.assertEqual(
            render({"type": "array", "items": {"$ref": "#/components/schemas/Leg"}}),
            "[Leg]",
        )
        self.assertEqual(render({"enum": list("abcdefghij")}), "a|b|c|d|e|f|g|h|…")


if __name__ == "__main__":
    unittest.main()
