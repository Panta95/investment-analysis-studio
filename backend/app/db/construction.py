"""Additive storage. Immutable source editions, mappings and run snapshots."""

import json
from uuid import uuid4

from app.db.connection import get_connection, transaction
from app.db.timestamps import utc_now_iso
from app.services.errors import ConflictError, NotFoundError


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def edition(identifier):
    with get_connection() as c:
        row = c.execute(
            "SELECT * FROM cma_editions WHERE id=?", (identifier,)
        ).fetchone()
    if row is None:
        raise NotFoundError("Edizione CMA non trovata.")
    return {
        "id": row["id"],
        "fingerprint": row["fingerprint"],
        "filename": row["filename"],
        "created_at": row["created_at"],
        **json.loads(row["data_json"]),
    }


def catalog():
    with get_connection() as c:
        ids = [
            r[0]
            for r in c.execute("SELECT id FROM cma_editions ORDER BY created_at DESC")
        ]
    return [
        {k: v for k, v in edition(i).items() if k not in {"assets", "correlation"}}
        for i in ids
    ]


def save_edition(payload, raw, fingerprint, file_hash, filename):
    with transaction() as c:
        old = c.execute(
            "SELECT id FROM cma_editions WHERE fingerprint=?", (fingerprint,)
        ).fetchone()
        if old:
            return edition(old[0])
        identifier = str(uuid4())
        c.execute(
            "INSERT INTO cma_editions VALUES (?,?,?,?,?,?,?)",
            (
                identifier,
                fingerprint,
                file_hash,
                filename,
                raw,
                encode(payload),
                utc_now_iso(),
            ),
        )
        return edition(identifier)


def mappings(user_id, edition_id):
    with get_connection() as c:
        rows = c.execute(
            "SELECT * FROM construction_mappings WHERE user_id=? AND edition_id=? ORDER BY revision DESC,created_at DESC",
            (user_id, edition_id),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "revision": r["revision"],
            "created_at": r["created_at"],
            **json.loads(r["payload_json"]),
        }
        for r in rows
    ]


def mapping(user_id, identifier):
    with get_connection() as c:
        r = c.execute(
            "SELECT * FROM construction_mappings WHERE id=? AND user_id=?",
            (identifier, user_id),
        ).fetchone()
    if r is None:
        raise NotFoundError("Associazione CMA non trovata.")
    return {**json.loads(r["payload_json"]), "id": r["id"], "revision": r["revision"]}


def save_mapping(user_id, payload):
    with transaction() as c:
        revision = c.execute(
            "SELECT coalesce(max(revision),0) FROM construction_mappings WHERE user_id=? AND edition_id=? AND card_id=?",
            (user_id, payload["edition_id"], payload["card_id"]),
        ).fetchone()[0]
        if revision != payload.pop("expected_revision"):
            raise ConflictError(
                "Associazione modificata: rileggi la versione corrente.",
                code="mapping_revision",
            )
        identifier = str(uuid4())
        c.execute(
            "INSERT INTO construction_mappings VALUES (?,?,?,?,?,?,?)",
            (
                identifier,
                user_id,
                payload["edition_id"],
                payload["card_id"],
                revision + 1,
                encode(payload),
                utc_now_iso(),
            ),
        )
        return mapping(user_id, identifier)


def project(user_id, identifier):
    with get_connection() as c:
        r = c.execute(
            "SELECT * FROM construction_projects WHERE id=? AND user_id=?",
            (identifier, user_id),
        ).fetchone()
    if r is None:
        raise NotFoundError("Progetto non trovato.")
    return {
        "id": r["id"],
        "name": r["name"],
        "revision": r["revision"],
        "updated_at": r["updated_at"],
        "configuration": json.loads(r["configuration_json"]),
    }


def projects(user_id):
    """Projects for the title menu: edition and counts, without the configuration."""
    with get_connection() as c:
        rows = c.execute(
            "SELECT id,name,revision,updated_at,configuration_json FROM construction_projects WHERE user_id=? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    result = []
    for r in rows:
        config = json.loads(r["configuration_json"])
        result.append(
            {
                "id": r["id"],
                "name": r["name"],
                "revision": r["revision"],
                "updated_at": r["updated_at"],
                "edition_id": config.get("edition_id"),
                "allocations": len(config.get("allocations") or []),
                "scenarios": len(config.get("scenarios") or []),
            }
        )
    return result


def save_project(user_id, payload, identifier=None):
    with transaction() as c:
        config = payload.configuration.model_dump(mode="json")
        if identifier:
            old = project(user_id, identifier)
            if old["revision"] != payload.expected_revision:
                raise ConflictError(
                    "Progetto modificato in un’altra scheda. La bozza è conservata.",
                    code="construction_revision",
                )
            if old["name"] != payload.name or old["configuration"] != config:
                c.execute(
                    "UPDATE construction_projects SET name=?,configuration_json=?,revision=revision+1,updated_at=? WHERE id=? AND user_id=?",
                    (payload.name, encode(config), utc_now_iso(), identifier, user_id),
                )
        else:
            identifier = str(uuid4())
            c.execute(
                "INSERT INTO construction_projects VALUES (?,?,?,?,?,?,?)",
                (
                    identifier,
                    user_id,
                    payload.name,
                    1,
                    encode(config),
                    utc_now_iso(),
                    utc_now_iso(),
                ),
            )
        return project(user_id, identifier)


def delete_project(user_id, identifier, revision):
    with transaction() as c:
        if project(user_id, identifier)["revision"] != revision:
            raise ConflictError(
                "Progetto modificato: ricarica prima di eliminarlo.",
                code="construction_revision",
            )
        c.execute(
            "DELETE FROM construction_projects WHERE id=? AND user_id=?",
            (identifier, user_id),
        )


def run(user_id, identifier):
    with get_connection() as c:
        r = c.execute(
            "SELECT * FROM construction_runs WHERE id=? AND user_id=?",
            (identifier, user_id),
        ).fetchone()
    if r is None:
        raise NotFoundError("Simulazione non trovata.")
    return {
        **{
            k: r[k]
            for k in (
                "id",
                "project_id",
                "status",
                "progress",
                "error",
                "created_at",
                "updated_at",
            )
        },
        "snapshot": json.loads(r["snapshot_json"]),
        "result": json.loads(r["result_json"]) if r["result_json"] else None,
    }


def runs(user_id):
    with get_connection() as c:
        return [
            dict(r)
            for r in c.execute(
                "SELECT id,project_id,status,progress,created_at,updated_at FROM construction_runs WHERE user_id=? ORDER BY created_at DESC",
                (user_id,),
            )
        ]


def update_run(identifier, status, progress, result=None, error=None):
    with transaction() as c:
        c.execute(
            "UPDATE construction_runs SET status=?,progress=?,result_json=?,error=?,updated_at=? WHERE id=?",
            (
                status,
                progress,
                encode(result) if result is not None else None,
                error,
                utc_now_iso(),
                identifier,
            ),
        )
