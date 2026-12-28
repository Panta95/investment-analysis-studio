from __future__ import annotations

from typing import Any
from uuid import uuid4

from app.db.connection import get_connection, transaction
from app.db.timestamps import utc_now_iso


def get_state(user_id: str, state_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM portfolio_states WHERE id = ? AND user_id = ?",
            (state_id, user_id),
        ).fetchone()
        if row is None:
            return None
        rows = connection.execute(
            "SELECT card_id, quantity, category_id FROM portfolio_state_rows WHERE state_id = ? ORDER BY rowid",
            (state_id,),
        ).fetchall()
    return {**dict(row), "rows": [dict(r) for r in rows]}


def list_state_ids(user_id: str) -> list[str]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id FROM portfolio_states WHERE user_id = ? ORDER BY as_of DESC, created_at DESC",
            (user_id,),
        ).fetchall()
    return [str(row["id"]) for row in rows]


def save_state(
    user_id: str,
    values: dict[str, Any],
    state_id: str | None = None,
    expected_revision: int | None = None,
) -> str | None:
    """Scrive lo stato e le sue righe insieme. None se la revisione non torna."""
    now = utc_now_iso()
    with transaction() as connection:
        if state_id is None:
            state_id = str(uuid4())
            connection.execute(
                "INSERT INTO portfolio_states (id, user_id, as_of, note, cash, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (
                    state_id,
                    user_id,
                    values["as_of"],
                    values["note"],
                    values["cash"],
                    now,
                    now,
                ),
            )
        else:
            updated = connection.execute(
                "UPDATE portfolio_states SET as_of=?, note=?, cash=?, revision=revision+1, updated_at=? WHERE id=? AND user_id=? AND revision=?",
                (
                    values["as_of"],
                    values["note"],
                    values["cash"],
                    now,
                    state_id,
                    user_id,
                    expected_revision,
                ),
            )
            if updated.rowcount == 0:
                return None
            connection.execute(
                "DELETE FROM portfolio_state_rows WHERE state_id = ?", (state_id,)
            )
        connection.executemany(
            "INSERT INTO portfolio_state_rows (state_id, card_id, quantity, category_id) VALUES (?,?,?,?)",
            [
                (state_id, row["card_id"], row["quantity"], row.get("category_id"))
                for row in values["rows"]
            ],
        )
    return state_id


def delete_state(user_id: str, state_id: str, expected_revision: int) -> bool:
    with transaction() as connection:
        deleted = connection.execute(
            "DELETE FROM portfolio_states WHERE id = ? AND user_id = ? AND revision = ?",
            (state_id, user_id, expected_revision),
        )
    return deleted.rowcount > 0
