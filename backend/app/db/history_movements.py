"""Immagini e ripristino dei movimenti manuali e delle coppie di giroconto."""

from app.db.connection import get_connection
from app.db.history import require_transaction, timestamp, utc_now
from app.db.history_transactions import MOVEMENT_COLUMNS


def movement_snapshot(movement_id: str) -> list[dict] | None:
    with get_connection() as connection:
        row = connection.execute(
            f"SELECT {', '.join(MOVEMENT_COLUMNS)} FROM account_movements WHERE id = ?",
            (movement_id,),
        ).fetchone()
        return [dict(row)] if row else None


def transfer_snapshot(transfer_group: str) -> list[dict] | None:
    with get_connection() as connection:
        rows = connection.execute(
            f"SELECT {', '.join(MOVEMENT_COLUMNS)} FROM account_movements "
            "WHERE transfer_group = ? ORDER BY id",
            (transfer_group,),
        ).fetchall()
        return [dict(row) for row in rows] or None


def restore_movements(expected: list[dict] | None, target: list[dict] | None) -> None:
    """Solo dopo i controlli del gestore, nella transazione del comando."""
    with get_connection() as connection:
        require_transaction(connection)
        for row in expected or []:
            connection.execute(
                "DELETE FROM account_movements WHERE id = ?", (row["id"],)
            )
        for movement in target or []:
            row = {**movement, "updated_at": timestamp(utc_now())}
            connection.execute(
                f"INSERT INTO account_movements ({', '.join(MOVEMENT_COLUMNS)}) "
                f"VALUES ({', '.join('?' for _ in MOVEMENT_COLUMNS)})",
                [row[column] for column in MOVEMENT_COLUMNS],
            )
