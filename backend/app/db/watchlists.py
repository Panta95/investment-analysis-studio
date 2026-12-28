from __future__ import annotations

import json
import sqlite3
from typing import Any
from uuid import uuid4

from app.db.connection import get_connection
from app.db.timestamps import utc_now_iso


def upsert_watchlist(
    user_id: str, name: str, payload: dict[str, Any]
) -> dict[str, Any]:
    now = utc_now_iso()
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    with get_connection() as connection:
        existing = connection.execute(
            "SELECT id FROM watchlists WHERE user_id = ? AND name = ? COLLATE NOCASE",
            (user_id, name),
        ).fetchone()
        if existing is not None:
            watchlist_id = str(existing["id"])
            connection.execute(
                """
                UPDATE watchlists
                SET name = ?, payload_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (name, payload_json, now, watchlist_id),
            )
        else:
            watchlist_id = str(uuid4())
            connection.execute(
                """
                INSERT INTO watchlists (id, user_id, name, payload_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (watchlist_id, user_id, name, payload_json, now, now),
            )

        row = connection.execute(
            "SELECT * FROM watchlists WHERE id = ?",
            (watchlist_id,),
        ).fetchone()

    return _row_to_payload(row)


def list_watchlists(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM watchlists
            WHERE user_id = ?
            ORDER BY updated_at DESC, created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [_row_to_payload(row) for row in rows]


def delete_watchlist(user_id: str, watchlist_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM watchlists WHERE id = ? AND user_id = ?",
            (watchlist_id, user_id),
        )
    return cursor.rowcount > 0


def _row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    try:
        parsed = json.loads(str(payload.pop("payload_json") or "{}"))
    except json.JSONDecodeError:
        parsed = {}
    payload["payload"] = parsed if isinstance(parsed, dict) else {}
    return payload
