from __future__ import annotations

from typing import Any
from uuid import uuid4

from app.db.connection import get_connection
from app.db.timestamps import utc_now_iso


def insert_group(user_id: str, name: str, description: str | None) -> str:
    group_id = str(uuid4())
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO portfolio_groups (id, user_id, name, description, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (group_id, user_id, name, description, now, now),
        )
    return group_id


def list_groups(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT
                g.*,
                (
                    SELECT COUNT(*)
                    FROM portfolio_group_members m
                    WHERE m.group_id = g.id
                ) AS member_count
            FROM portfolio_groups g
            WHERE g.user_id = ?
            ORDER BY g.updated_at DESC, g.created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_group(group_id: str, user_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM portfolio_groups WHERE id = ? AND user_id = ?",
            (group_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def get_group_member_ids(group_id: str) -> list[str]:
    """Membri nell'ordine di creazione dei portafogli, per una vista stabile."""
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT m.portfolio_id
            FROM portfolio_group_members m
            JOIN portfolios p ON p.id = m.portfolio_id
            WHERE m.group_id = ?
            ORDER BY p.created_at
            """,
            (group_id,),
        ).fetchall()
    return [str(row["portfolio_id"]) for row in rows]


def update_group(
    group_id: str,
    user_id: str,
    name: str | None,
    description: str | None,
) -> bool:
    fields: list[str] = []
    params: list[Any] = []
    if name is not None:
        fields.append("name = ?")
        params.append(name)
    if description is not None:
        fields.append("description = ?")
        params.append(description)
    if not fields:
        return get_group(group_id, user_id) is not None
    fields.append("updated_at = ?")
    params.extend([utc_now_iso(), group_id, user_id])
    with get_connection() as connection:
        cursor = connection.execute(
            f"UPDATE portfolio_groups SET {', '.join(fields)} WHERE id = ? AND user_id = ?",
            params,
        )
    return cursor.rowcount > 0


def set_group_members(group_id: str, portfolio_ids: list[str]) -> None:
    """Sostituisce l'intero insieme di membri; aggiorna updated_at del gruppo."""
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM portfolio_group_members WHERE group_id = ?", (group_id,)
        )
        connection.executemany(
            "INSERT INTO portfolio_group_members (group_id, portfolio_id) VALUES (?, ?)",
            [(group_id, portfolio_id) for portfolio_id in portfolio_ids],
        )
        connection.execute(
            "UPDATE portfolio_groups SET updated_at = ? WHERE id = ?",
            (utc_now_iso(), group_id),
        )


def delete_group(group_id: str, user_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM portfolio_groups WHERE id = ? AND user_id = ?",
            (group_id, user_id),
        )
    return cursor.rowcount > 0
