"""Persistenza delle bozze; i riferimenti alle operazioni sopravvivono a undo/delete."""

import json

from app.db.connection import get_connection
from app.services.errors import NotFoundError


def get_batch(user_id: str, batch_id: str) -> dict:
    with get_connection() as c:
        row = c.execute(
            "SELECT * FROM import_batches WHERE id=? AND user_id=?", (batch_id, user_id)
        ).fetchone()
        if row is None:
            raise NotFoundError("Importazione non trovata.")
        return dict(row)


def get_rows(batch_id: str) -> list[dict]:
    with get_connection() as c:
        return [
            decode(row)
            for row in c.execute(
                "SELECT * FROM import_rows WHERE batch_id=? ORDER BY ordinal, id",
                (batch_id,),
            )
        ]


def decode(row) -> dict:
    value = dict(row)
    for key in ("source", "overrides", "origins"):
        value[key] = json.loads(value.pop(key + "_json"))
    return value


def get_row(user_id: str, row_id: str) -> dict:
    with get_connection() as c:
        row = c.execute(
            "SELECT r.* FROM import_rows r JOIN import_batches b ON b.id=r.batch_id WHERE r.id=? AND b.user_id=?",
            (row_id, user_id),
        ).fetchone()
        if row is None:
            raise NotFoundError("Riga non trovata.")
        return decode(row)


def get_aliases(connection, user_id: str, broker: str) -> dict[str, str]:
    """Denominazione normalizzata del broker -> scheda scelta dall'utente."""
    return {
        row["instrument_key"]: row["card_id"]
        for row in connection.execute(
            "SELECT instrument_key, card_id FROM broker_instrument_aliases"
            " WHERE user_id=? AND broker=?",
            (user_id, broker),
        )
    }


def set_alias(connection, user_id, broker, key, name, card_id, now) -> None:
    connection.execute(
        "INSERT INTO broker_instrument_aliases"
        " (user_id, broker, instrument_key, name, card_id, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (user_id, broker, instrument_key)"
        " DO UPDATE SET name=excluded.name, card_id=excluded.card_id,"
        " updated_at=excluded.updated_at",
        (user_id, broker, key, name, card_id, now),
    )
