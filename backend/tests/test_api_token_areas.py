"""La classificazione delle operazioni per i token dell'assistente e' completa.

Ogni operazione /api dell'OpenAPI ha un'area e un tipo, oppure sta in «mai»:
una rotta nuova fa fallire questo test finche' non la si classifica. Alcune
regole si controllano sulle dipendenze delle rotte, per non sbagliare a mano.
"""

from __future__ import annotations

import unittest

from fastapi.routing import APIRoute

from app.main import app
from app.services import api_token_areas as areas

_METHODS = ("get", "post", "put", "patch", "delete")

#: DELETE che non cancellano dati registrati: tolgono una bozza di import.
_DELETES_THAT_ONLY_DISCARD_DRAFTS = {
    ("DELETE", "/api/imports/{batch_id}"),
    ("DELETE", "/api/import-rows/{row_id}"),
    ("DELETE", "/api/portfolios/{portfolio_id}/imports"),
    ("DELETE", "/api/crypto/imports/{batch_id}"),
}


def _openapi_operations() -> set[tuple[str, str]]:
    return {
        (method.upper(), path)
        for path, item in app.openapi()["paths"].items()
        if path.startswith("/api")
        for method in item
        if method in _METHODS
    }


def _dependencies(dependant, names: set[str]) -> set[str]:
    for sub in dependant.dependencies:
        if sub.call is not None:
            names.add(getattr(sub.call, "__name__", ""))
        _dependencies(sub, names)
    return names


def _route_dependencies() -> dict[tuple[str, str], set[str]]:
    result: dict[tuple[str, str], set[str]] = {}
    for route in app.router.routes:
        contexts = getattr(route, "effective_route_contexts", None)
        if contexts is None:
            continue
        for context in contexts():
            original = context.original_route
            if not isinstance(original, APIRoute):
                continue
            names = _dependencies(original.dependant, set())
            for method in original.methods - {"HEAD", "OPTIONS"}:
                result[(method, context.path_format)] = names
    return result


class ClosedListTests(unittest.TestCase):
    def test_every_api_operation_is_classified_exactly_once(self) -> None:
        exposed = _openapi_operations()
        classified = set(areas.operations())
        self.assertEqual(
            sorted(exposed - classified),
            [],
            "Operazioni da classificare in app/services/api_token_areas.py",
        )
        self.assertEqual(
            sorted(classified - exposed), [], "Operazioni classificate che non esistono"
        )

    def test_the_route_dependencies_agree_with_the_table(self) -> None:
        dependencies = _route_dependencies()
        self.assertTrue(dependencies, "Nessuna rotta letta dall'app")
        for key, operation in areas.operations().items():
            names = dependencies.get(key, set())
            method, path = key
            with self.subTest(operation=f"{method} {path}"):
                if "require_browser_session" in names:
                    self.assertIsNone(operation.area)
                if operation.area is None:
                    continue
                if "require_can_delete" in names:
                    self.assertEqual(operation.kind, "delete")
                if method == "DELETE" and key not in _DELETES_THAT_ONLY_DISCARD_DRAFTS:
                    self.assertEqual(operation.kind, "delete")
                if method == "GET":
                    self.assertEqual(operation.kind, "read")

    def test_the_plan_prefixes_land_in_their_area(self) -> None:
        never = {"auth", "users", "profiles", "admin", "presence", "morningstar"}
        for (method, path), operation in areas.operations().items():
            segment = path.split("/")[2]
            with self.subTest(operation=f"{method} {path}"):
                if operation.area == "diagnostica":
                    # Solo le letture della diagnostica, e nient'altro di admin.
                    self.assertEqual(method, "GET")
                    self.assertEqual(operation.kind, "read")
                    self.assertTrue(path.startswith("/api/admin/diagnostics/"))
                elif segment in never:
                    self.assertIsNone(operation.area)
                if segment == "crypto" and operation.area is not None:
                    self.assertEqual(operation.area, "cripto")
                if segment == "tax-wallets":
                    self.assertEqual(operation.area, "fisco")


class MatchTests(unittest.TestCase):
    def test_a_request_matches_its_operation(self) -> None:
        [operation] = areas.match("GET", "/api/accounts/abc/movements")
        self.assertEqual((operation.area, operation.kind), ("patrimonio", "read"))
        [operation] = areas.match("POST", "/api/analysis/compare")
        self.assertEqual((operation.area, operation.kind), ("analisi", "read"))
        [operation] = areas.match("POST", "/api/portfolios/p1/imports")
        self.assertEqual(operation.area, "import")

    def test_a_literal_segment_also_returns_the_parameter_route(self) -> None:
        matched = areas.match("GET", "/api/cards/overview")
        self.assertEqual(
            {operation.path for operation in matched},
            {"/api/cards/overview", "/api/cards/{card_id}"},
        )

    def test_segments_are_not_text_prefixes(self) -> None:
        self.assertEqual(areas.match("GET", "/api/cryptox"), [])
        self.assertEqual(areas.match("GET", "/api/accounts/a/b/c/d"), [])
        self.assertEqual(areas.match("PATCH", "/api/accounts"), [])


if __name__ == "__main__":
    unittest.main()
