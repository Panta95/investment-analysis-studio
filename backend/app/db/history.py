"""Registro interno: tutte le scritture partecipano alla transazione del chiamante.

Gli snapshot provengono dai servizi, mai dal browser. Questo modulo non applica
snapshot ai dati finanziari: il ripristino appartiene ai gestori di dominio.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

MAX_ACTIONS = 100
RETENTION_DAYS = 30
RECEIPT_HOURS = 24
PAYLOAD_VERSION = 1


@dataclass(frozen=True)
class ActionDraft:
    kind: Literal[
        "transaction",
        "movement",
        "transfer",
        "model",
        "import",
        "listing_replacement",
        "tax",
    ]
    operation: Literal["insert", "update", "delete"]
    label: str
    before: Any
    after: Any
    dependencies: dict
    resources: dict


def utc_now() -> datetime:
    return datetime.now(UTC)


def timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("La cronologia richiede timestamp con fuso orario.")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def encode(value: Any) -> str:
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def require_transaction(connection: sqlite3.Connection) -> None:
    if not connection.in_transaction:
        raise RuntimeError("La cronologia deve essere scritta dentro transaction().")


def revision(connection: sqlite3.Connection, user_id: str) -> int:
    row = connection.execute(
        "SELECT revision FROM user_history_state WHERE user_id = ?", (user_id,)
    ).fetchone()
    return int(row["revision"]) if row else 0


def bump_revision(connection: sqlite3.Connection, user_id: str, now: datetime) -> int:
    require_transaction(connection)
    connection.execute(
        """INSERT INTO user_history_state (user_id, revision, updated_at)
           VALUES (?, 1, ?)
           ON CONFLICT(user_id) DO UPDATE SET
               revision = revision + 1, updated_at = excluded.updated_at""",
        (user_id, timestamp(now)),
    )
    return revision(connection, user_id)


def list_actions(connection: sqlite3.Connection, user_id: str) -> list[dict]:
    """Immagini interne, in ordine di commit. Non serializzare verso le API."""
    return [
        dict(row)
        for row in connection.execute(
            "SELECT * FROM history_actions WHERE user_id = ? ORDER BY sequence",
            (user_id,),
        ).fetchall()
    ]


def get_action(
    connection: sqlite3.Connection, user_id: str, action_id: str
) -> dict | None:
    row = connection.execute(
        "SELECT * FROM history_actions WHERE user_id = ? AND id = ?",
        (user_id, action_id),
    ).fetchone()
    return dict(row) if row else None


def set_applied(
    connection: sqlite3.Connection,
    user_id: str,
    action_id: str,
    applied: bool,
    now: datetime,
) -> None:
    """Solo dopo il ripristino completo del gestore, nella stessa transazione."""
    require_transaction(connection)
    cursor = connection.execute(
        "UPDATE history_actions SET applied = ? WHERE user_id = ? AND id = ?",
        (int(applied), user_id, action_id),
    )
    if cursor.rowcount != 1:
        raise RuntimeError("Azione scomparsa durante la transazione.")
    bump_revision(connection, user_id, now)


def invalidate_redo(
    connection: sqlite3.Connection, user_id: str, now: datetime
) -> None:
    """Scrittura fuori copertura: invalida redo e cambia revisione anche se vuoto."""
    require_transaction(connection)
    connection.execute(
        "DELETE FROM history_actions WHERE user_id = ? AND applied = 0", (user_id,)
    )
    bump_revision(connection, user_id, now)


def append_action(
    connection: sqlite3.Connection, user_id: str, draft: ActionDraft, now: datetime
) -> str:
    require_transaction(connection)
    # Serializzare prima di toccare il ramo redo; NaN/Infinity sono errori.
    payloads = tuple(
        encode(value)
        for value in (draft.before, draft.after, draft.dependencies, draft.resources)
    )
    action_id = str(uuid4())
    connection.execute(
        """INSERT INTO history_actions (
               id, user_id, kind, operation, label, created_at, payload_version,
               before_json, after_json, dependencies_json, resources_json
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            action_id,
            user_id,
            draft.kind,
            draft.operation,
            draft.label,
            timestamp(now),
            PAYLOAD_VERSION,
            *payloads,
        ),
    )
    invalidate_redo(connection, user_id, now)
    cleanup_user(connection, user_id, now)
    return action_id


def clear_actions(connection: sqlite3.Connection, user_id: str, now: datetime) -> bool:
    """Non elimina ricevute e non azzera mai il contatore di revisione."""
    require_transaction(connection)
    changed = (
        connection.execute(
            "DELETE FROM history_actions WHERE user_id = ?", (user_id,)
        ).rowcount
        > 0
    )
    if changed:
        bump_revision(connection, user_id, now)
    return changed


def expired_actions(rows: list[dict], now: datetime) -> set[int]:
    """Le sequenze che la pulizia toglierebbe: scadute, oltre il limite, o redo
    rimasti senza il loro passo precedente."""
    cutoff = timestamp(now - timedelta(days=RETENTION_DAYS))
    remove = {row["sequence"] for row in rows if row["created_at"] <= cutoff} | {
        row["sequence"] for row in rows[:-MAX_ACTIONS]
    }
    # La scadenza di un passo redo rende inutilizzabile tutto il suo seguito,
    # anche se quei passi sono ancora nei limiti di tempo e numero.
    broken_redo = [
        row["sequence"]
        for row in rows
        if not row["applied"] and row["sequence"] in remove
    ]
    if broken_redo:
        remove.update(
            row["sequence"]
            for row in rows
            if not row["applied"] and row["sequence"] >= min(broken_redo)
        )
    return remove


def cleanup_user(connection: sqlite3.Connection, user_id: str, now: datetime) -> bool:
    require_transaction(connection)
    remove = expired_actions(list_actions(connection, user_id), now)
    if remove:
        connection.executemany(
            "DELETE FROM history_actions WHERE user_id = ? AND sequence = ?",
            [(user_id, sequence) for sequence in remove],
        )
        bump_revision(connection, user_id, now)
    connection.execute(
        "DELETE FROM mutation_receipts WHERE user_id = ? AND expires_at <= ?",
        (user_id, timestamp(now)),
    )
    return bool(remove)


def cleanup_all(connection: sqlite3.Connection) -> None:
    require_transaction(connection)
    now = utc_now()
    users = connection.execute(
        "SELECT DISTINCT user_id FROM history_actions"
    ).fetchall()
    for row in users:
        cleanup_user(connection, row["user_id"], now)
    connection.execute(
        "DELETE FROM mutation_receipts WHERE expires_at <= ?", (timestamp(now),)
    )


def get_receipt(
    connection: sqlite3.Connection, user_id: str, key: str, now: datetime
) -> dict | None:
    row = connection.execute(
        """SELECT * FROM mutation_receipts
           WHERE user_id = ? AND idempotency_key = ? AND expires_at > ?""",
        (user_id, key, timestamp(now)),
    ).fetchone()
    return dict(row) if row else None


def insert_receipt(
    connection: sqlite3.Connection,
    user_id: str,
    key: str,
    fingerprint: str,
    status_code: int,
    response: Any,
    now: datetime,
) -> None:
    require_transaction(connection)
    connection.execute(
        """INSERT INTO mutation_receipts (
               user_id, idempotency_key, fingerprint, status_code, response_json, expires_at
           ) VALUES (?, ?, ?, ?, ?, ?)""",
        (
            user_id,
            key,
            fingerprint,
            status_code,
            encode(response),
            timestamp(now + timedelta(hours=RECEIPT_HOURS)),
        ),
    )
