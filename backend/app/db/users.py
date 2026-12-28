from __future__ import annotations

import sqlite3
from typing import Any
from uuid import uuid4

from app.db.connection import get_connection
from app.db.timestamps import utc_now_iso


def count_users() -> int:
    with get_connection() as connection:
        row = connection.execute("SELECT COUNT(*) AS total FROM users").fetchone()
    return int(row["total"])


def insert_user(
    *,
    username: str,
    password_hash: str,
    role: str,
    display_name: str | None = None,
    can_delete: bool = False,
    crypto_enabled: bool = False,
    managed_by: str | None = None,
) -> dict[str, Any]:
    user_id = str(uuid4())
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO users (
                id, username, display_name, password_hash, role,
                can_delete, crypto_enabled, is_active, managed_by,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (
                user_id,
                username,
                display_name,
                password_hash,
                role,
                1 if can_delete else 0,
                1 if crypto_enabled else 0,
                managed_by,
                now,
                now,
            ),
        )
    user = get_user_by_id(user_id)
    if user is None:  # pragma: no cover - defensive guard
        raise RuntimeError("Utente creato ma non riletto dal database.")
    return user


def get_user_by_id(user_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return _row_to_payload(row)


def get_user_by_username(username: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
            (username,),
        ).fetchone()
    return _row_to_payload(row)


def list_users() -> list[dict[str, Any]]:
    """Gli utenti che accedono: i profili gestiti hanno un elenco loro."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM users WHERE managed_by IS NULL ORDER BY created_at, username"
        ).fetchall()
    return [payload for row in rows if (payload := _row_to_payload(row)) is not None]


def list_managed_profiles(manager_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM users WHERE managed_by = ?
            ORDER BY COALESCE(display_name, username) COLLATE NOCASE, id
            """,
            (manager_id,),
        ).fetchall()
    return [payload for row in rows if (payload := _row_to_payload(row)) is not None]


def update_user(user_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    allowed = {
        "display_name",
        "password_hash",
        "can_delete",
        "crypto_enabled",
        "api_tokens_enabled",
        "is_active",
    }
    assignments: list[str] = []
    values: list[Any] = []
    for column, value in updates.items():
        if column not in allowed:
            raise ValueError(f"Colonna non aggiornabile: {column}")
        assignments.append(f"{column} = ?")
        values.append(int(value) if isinstance(value, bool) else value)

    if not assignments:
        return get_user_by_id(user_id)

    with get_connection() as connection:
        cursor = connection.execute(
            f"UPDATE users SET {', '.join(assignments)}, updated_at = ? WHERE id = ?",
            [*values, utc_now_iso(), user_id],
        )
        if cursor.rowcount == 0:
            return None
    return get_user_by_id(user_id)


def mark_version_seen(user_id: str, version: str) -> dict[str, Any] | None:
    """Registra le novita' viste: non e' una modifica del profilo, updated_at resta."""
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE users SET last_seen_version = ? WHERE id = ?", (version, user_id)
        )
        if cursor.rowcount == 0:
            return None
    return get_user_by_id(user_id)


def delete_user(user_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return cursor.rowcount > 0


def _row_to_payload(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    payload = dict(row)
    for flag in _FLAGS:
        payload[flag] = bool(payload.get(flag))
    return payload


#: Le colonne 0/1 di users, esposte come booleani.
_FLAGS = ("can_delete", "crypto_enabled", "api_tokens_enabled", "is_active")
