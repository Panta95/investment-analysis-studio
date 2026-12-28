"""Il catalogo delle rotte /api, generato dall'OpenAPI dell'app.

Scrive docs/technical/api-catalogo.md: per ogni operazione metodo, percorso,
area e tipo per il token dell'assistente (services/api_token_areas.py),
descrizione, parametri, campi del corpo e modello della risposta. La guida
scritta a mano e' docs/technical/api.md.

    backend/.venv/bin/python tools/docs/api_catalog.py          # riscrive il file
    backend/.venv/bin/python tools/docs/api_catalog.py --check  # 1 se non e' aggiornato

test_api_catalog fallisce se il file non corrisponde al codice.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "docs/technical/api-catalogo.md"
METHODS = ("get", "post", "put", "patch", "delete")
KIND_LABELS = {"read": "lettura", "write": "scrittura", "delete": "cancellazione"}
MAX_ENUM = 8

HEADER = """# Catalogo delle API

<!-- Generato da tools/docs/api_catalog.py: non modificare a mano. -->

Tutte le operazioni sotto `/api`, raggruppate per area del token dell'assistente. Per
come si usano (autenticazione, errori, revisioni, flussi passo passo) leggere prima la
[guida alle API](api.md). Il file si rigenera con
`backend/.venv/bin/python tools/docs/api_catalog.py`; `test_api_catalog` fallisce se non
è aggiornato.

Per ogni operazione: tipo per il token (lettura, scrittura, cancellazione), descrizione
quando la rotta ne ha una, parametri di query, intestazioni, campi del corpo (`*` =
obbligatorio, `?` = può essere `null`) e modello della risposta. I modelli annidati
sono indicati per nome: la loro forma completa è nei componenti dell'OpenAPI
(`GET /openapi.json`) o in `backend/app/schemas/`.
"""


def _load_app():
    """L'app FastAPI, senza toccare un archivio vero se DATA_DIR non e' impostata."""
    os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="api-catalog-"))
    backend = str(ROOT / "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from app.main import app
    from app.services import api_token_areas

    return app, api_token_areas


def _ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def render_type(schema: dict[str, Any]) -> str:
    """Il tipo di un campo in poche lettere: `date?`, `buy|sell`, `[Leg]`."""
    if not schema:
        return "any"
    if "$ref" in schema:
        return _ref_name(schema["$ref"])
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [item for item in schema[key] if item.get("type") != "null"]
            nullable = len(options) < len(schema[key])
            text = "|".join(dict.fromkeys(render_type(item) for item in options))
            return f"{text}?" if nullable else text
    if "allOf" in schema and len(schema["allOf"]) == 1:
        return render_type(schema["allOf"][0])
    if "enum" in schema:
        values = [str(value) for value in schema["enum"]]
        if len(values) > MAX_ENUM:
            return "|".join(values[:MAX_ENUM]) + "|…"
        return "|".join(values)
    if "const" in schema:
        return str(schema["const"])
    kind = schema.get("type")
    if kind == "array":
        return f"[{render_type(schema.get('items', {}))}]"
    if kind == "object":
        extra = schema.get("additionalProperties")
        if isinstance(extra, dict) and extra:
            return f"{{str: {render_type(extra)}}}"
        return "object"
    if kind == "string" and schema.get("format") in {"date", "date-time", "uuid"}:
        return schema["format"]
    return str(kind or "any")


def _fields(schema: dict[str, Any], components: dict[str, Any]) -> tuple[str, str]:
    """Nome del modello del corpo e i suoi campi di primo livello."""
    if "$ref" not in schema:
        return render_type(schema), ""
    name = _ref_name(schema["$ref"])
    model = components.get(name, {})
    required = set(model.get("required", []))
    parts = [
        f"`{field}`{'*' if field in required else ''} {render_type(spec)}"
        for field, spec in model.get("properties", {}).items()
    ]
    return name, ", ".join(parts)


def _first_paragraph(text: str) -> str:
    paragraph = text.strip().split("\n\n", 1)[0]
    return " ".join(line.strip() for line in paragraph.splitlines())


def _response(operation: dict[str, Any]) -> str:
    for status in ("200", "201"):
        content = operation.get("responses", {}).get(status, {}).get("content", {})
        for media, body in content.items():
            schema = body.get("schema") or {}
            if media != "application/json":
                return media
            if schema:
                return render_type(schema)
    return ""


def _entry(
    method: str, path: str, operation: dict, kind: str | None, components
) -> list[str]:
    head = f"- **`{method} {path}`**"
    if kind:
        head += f" · {KIND_LABELS[kind]}"
    description = _first_paragraph(operation.get("description", ""))
    head += f". {description}" if description else f" ({operation.get('summary', '')})."
    lines = [head]
    query = [
        f"`{param['name']}`{'*' if param.get('required') else ''} "
        f"{render_type(param.get('schema', {}))}"
        for param in operation.get("parameters", [])
        if param.get("in") == "query"
    ]
    headers = [
        f"`{param['name']}`{'*' if param.get('required') else ''}"
        for param in operation.get("parameters", [])
        if param.get("in") == "header"
    ]
    if query:
        lines.append(f"  - Query: {', '.join(query)}")
    if headers:
        lines.append(f"  - Intestazioni: {', '.join(headers)}")
    body = operation.get("requestBody", {}).get("content", {})
    for media, spec in body.items():
        if media == "application/json":
            name, fields = _fields(spec.get("schema", {}), components)
            lines.append(f"  - Corpo `{name}`" + (f": {fields}" if fields else ""))
        else:
            schema = spec.get("schema", {})
            name, fields = _fields(schema, components)
            lines.append(f"  - Corpo `{media}`" + (f": {fields}" if fields else ""))
    response = _response(operation)
    if response and response != "any":
        lines.append(f"  - Risposta: `{response}`")
    return lines


def build() -> str:
    app, api_token_areas = _load_app()
    spec = app.openapi()
    components = spec.get("components", {}).get("schemas", {})
    table = api_token_areas.operations()
    by_area: dict[str | None, dict[str, list[tuple[str, str, dict, str | None]]]] = {}
    for path, item in sorted(spec["paths"].items()):
        if not path.startswith("/api"):
            continue
        for method in METHODS:
            if method not in item:
                continue
            key = (method.upper(), path)
            operation = table.get(key)
            area = operation.area if operation else None
            kind = operation.kind if operation else None
            group = path.split("/")[2]
            by_area.setdefault(area, {}).setdefault(group, []).append(
                (method.upper(), path, item[method], kind)
            )

    out = [HEADER]
    for area in api_token_areas.AREAS:
        groups = by_area.get(area, {})
        count = sum(len(items) for items in groups.values())
        out.append(
            f"## {api_token_areas.AREA_LABELS[area]} (`{area}`, {count} operazioni)\n"
        )
        for group, items in sorted(groups.items()):
            out.append(f"### `/api/{group}`\n")
            for method, path, operation, kind in items:
                out.extend(_entry(method, path, operation, kind, components))
            out.append("")
    closed = by_area.get(None, {})
    count = sum(len(items) for items in closed.values())
    out.append(f"## Mai con un token ({count} operazioni)\n")
    out.append(
        "Solo dal browser: autenticazione e sessioni, token e stato dell'accesso, utenti e "
        "profili, amministrazione, diagnostica, chiavi degli exchange.\n"
    )
    for group, items in sorted(closed.items()):
        joined = ", ".join(f"`{method} {path}`" for method, path, _, _ in items)
        out.append(f"- `/api/{group}`: {joined}")
    out.append("")
    return "\n".join(out).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="solo controllo")
    args = parser.parse_args()
    text = build()
    if args.check:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
        if current != text:
            print(f"{OUTPUT.relative_to(ROOT)} non è aggiornato: rigeneralo.")
            return 1
        return 0
    OUTPUT.write_text(text, encoding="utf-8")
    print(f"Scritto {OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
