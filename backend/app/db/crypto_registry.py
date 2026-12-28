"""SQL del registro delle operazioni cripto e del suo import (giro C5).

Accanto a db/crypto.py, che resta la sede dell'anagrafica, delle venue e dei
saldi. Le quantita' delle gambe sono testo decimale con segno; le funzioni che
scrivono accettano la connessione di una transazione aperta dal servizio, cosi'
un import intero e' una sola transazione.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from uuid import uuid4

from app.db.connection import get_connection, transaction
from app.db.timestamps import utc_now_iso

__all__ = ["transaction"]

#: Le colonne di un'operazione che il servizio scrive.
OPERATION_COLUMNS = (
    "kind",
    "subtype",
    "at",
    "eur_value",
    "eur_value_source",
    "valuation",
    "relevance",
    "relevance_note",
    "declared",
    "as_loss",
    "adjustment_cost",
    "tax_exclusion",
    "reason",
    "note",
    "source",
    "source_ref",
    "source_local_time",
    "confirmed_by",
    "import_batch_id",
    "import_digest",
)
_JSON_COLUMNS = ("tax_exclusion", "confirmed_by")
_BOOL_COLUMNS = ("declared", "as_loss")


def _operation_values(fields: dict[str, Any]) -> list[Any]:
    values = []
    for column in OPERATION_COLUMNS:
        value = fields.get(column)
        if column in _JSON_COLUMNS and value is not None:
            value = json.dumps(value, ensure_ascii=False)
        elif column in _BOOL_COLUMNS and value is not None:
            value = int(bool(value))
        values.append(value)
    return values


def _decode_operation(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    for column in _JSON_COLUMNS:
        payload[column] = json.loads(payload[column]) if payload[column] else None
    for column in _BOOL_COLUMNS:
        if payload[column] is not None:
            payload[column] = bool(payload[column])
    payload["legs"] = []
    return payload


def insert_operation(
    connection: sqlite3.Connection,
    user_id: str,
    fields: dict[str, Any],
    legs: list[dict[str, Any]],
    *,
    operation_id: str | None = None,
    stamp: str | None = None,
) -> str:
    operation_id = operation_id or str(uuid4())
    now = stamp or utc_now_iso()
    columns = ["id", "user_id", *OPERATION_COLUMNS, "created_at", "updated_at"]
    connection.execute(
        f"INSERT INTO crypto_operations ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)})",
        [operation_id, user_id, *_operation_values(fields), now, now],
    )
    _write_legs(connection, operation_id, legs)
    return operation_id


def update_operation(
    connection: sqlite3.Connection,
    user_id: str,
    operation_id: str,
    fields: dict[str, Any],
    legs: list[dict[str, Any]],
    *,
    stamp: str | None = None,
) -> bool:
    """Riscrive l'operazione e le sue gambe; id e data di creazione restano."""
    assignments = ", ".join(f"{column} = ?" for column in OPERATION_COLUMNS)
    cursor = connection.execute(
        f"UPDATE crypto_operations SET {assignments}, updated_at = ?"
        " WHERE id = ? AND user_id = ?",
        [*_operation_values(fields), stamp or utc_now_iso(), operation_id, user_id],
    )
    if not cursor.rowcount:
        return False
    connection.execute(
        "DELETE FROM crypto_operation_legs WHERE operation_id = ?", (operation_id,)
    )
    _write_legs(connection, operation_id, legs)
    return True


def set_import_digest(
    connection: sqlite3.Connection, operation_id: str, digest: str
) -> None:
    """L'ultima versione vista nel file, senza toccare updated_at."""
    connection.execute(
        "UPDATE crypto_operations SET import_digest = ? WHERE id = ?",
        (digest, operation_id),
    )


def _write_legs(
    connection: sqlite3.Connection, operation_id: str, legs: list[dict[str, Any]]
) -> None:
    connection.executemany(
        """
        INSERT INTO crypto_operation_legs (
            operation_id, position, venue_id, network, asset_id, quantity, role,
            cost_eur
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                operation_id,
                position,
                leg["venue_id"],
                leg.get("network"),
                leg["asset_id"],
                leg["quantity"],
                leg["role"],
                leg.get("cost_eur"),
            )
            for position, leg in enumerate(legs)
        ],
    )


def delete_operation(
    connection: sqlite3.Connection, user_id: str, operation_id: str
) -> bool:
    cursor = connection.execute(
        "DELETE FROM crypto_operations WHERE id = ? AND user_id = ?",
        (operation_id, user_id),
    )
    return cursor.rowcount > 0


def list_operations(
    user_id: str, *, operation_ids: list[str] | None = None
) -> list[dict[str, Any]]:
    """Le operazioni dell'utente con le gambe, dalla piu' vecchia."""
    with get_connection() as connection:
        if operation_ids is None:
            rows = connection.execute(
                "SELECT * FROM crypto_operations WHERE user_id = ?"
                " ORDER BY at, created_at, id",
                (user_id,),
            ).fetchall()
        else:
            if not operation_ids:
                return []
            marks = ", ".join("?" for _ in operation_ids)
            rows = connection.execute(
                f"SELECT * FROM crypto_operations WHERE user_id = ? AND id IN ({marks})"
                " ORDER BY at, created_at, id",
                (user_id, *operation_ids),
            ).fetchall()
        operations = {str(row["id"]): _decode_operation(row) for row in rows}
        if operations and operation_ids is not None:
            marks = ", ".join("?" for _ in operations)
            leg_rows = connection.execute(
                f"SELECT * FROM crypto_operation_legs WHERE operation_id IN ({marks})"
                " ORDER BY operation_id, position",
                list(operations),
            ).fetchall()
        elif operations:
            leg_rows = connection.execute(
                """
                SELECT l.* FROM crypto_operation_legs l
                JOIN crypto_operations o ON o.id = l.operation_id
                WHERE o.user_id = ?
                ORDER BY l.operation_id, l.position
                """,
                (user_id,),
            ).fetchall()
        else:
            leg_rows = []
        if leg_rows:
            for leg in leg_rows:
                operation = operations.get(str(leg["operation_id"]))
                if operation is not None:
                    operation["legs"].append(dict(leg))
    return list(operations.values())


def get_operation(user_id: str, operation_id: str) -> dict[str, Any] | None:
    found = list_operations(user_id, operation_ids=[operation_id])
    return found[0] if found else None


def operation_count(user_id: str) -> int:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT COUNT(*) FROM crypto_operations WHERE user_id = ?", (user_id,)
        ).fetchone()
    return int(row[0])


def registry_legs(user_id: str) -> list[dict[str, Any]]:
    """Ogni gamba con l'istante della sua operazione: i saldi del registro."""
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT o.at, l.venue_id, l.network, l.asset_id, l.quantity
            FROM crypto_operation_legs l
            JOIN crypto_operations o ON o.id = l.operation_id
            WHERE o.user_id = ?
            ORDER BY o.at
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def venue_has_legs(venue_id: str) -> bool:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT 1 FROM crypto_operation_legs WHERE venue_id = ? LIMIT 1",
            (venue_id,),
        ).fetchone()
    return row is not None


def references(user_id: str) -> dict[tuple[str, str], str]:
    """(origine, riferimento) -> operazione: le righe gia' importate."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, source, source_ref FROM crypto_operations"
            " WHERE user_id = ? AND source_ref IS NOT NULL",
            (user_id,),
        ).fetchall()
    return {(str(row[1]), str(row[2])): str(row[0]) for row in rows}


# ---------------------------------------------------------------- importazioni

_BATCH_JSON = ("source", "payload", "choices", "summary", "undo")


def _batch(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    payload = dict(row)
    for column in _BATCH_JSON:
        payload[column] = json.loads(payload[column]) if payload[column] else None
    return payload


def insert_batch(
    user_id: str,
    *,
    filename: str | None,
    generator: str | None,
    source: Any,
    payload: Any,
) -> dict[str, Any]:
    batch_id = str(uuid4())
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO crypto_import_batches (
                id, user_id, status, filename, generator, source, payload, choices,
                created_at, updated_at
            ) VALUES (?, ?, 'draft', ?, ?, ?, ?, '{}', ?, ?)
            """,
            (
                batch_id,
                user_id,
                filename,
                generator,
                json.dumps(source, ensure_ascii=False),
                json.dumps(payload, ensure_ascii=False),
                now,
                now,
            ),
        )
    batch = get_batch(user_id, batch_id)
    if batch is None:  # pragma: no cover - difesa
        raise RuntimeError("Importazione creata ma non riletta.")
    return batch


def get_batch(user_id: str, batch_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM crypto_import_batches WHERE id = ? AND user_id = ?",
            (batch_id, user_id),
        ).fetchone()
    return _batch(row)


def list_batches(user_id: str) -> list[dict[str, Any]]:
    """Le importazioni, dalla piu' recente, senza il contenuto del file."""
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT b.id, b.user_id, b.status, b.filename, b.generator, b.source,
                   NULL AS payload, NULL AS choices, b.summary, NULL AS undo,
                   b.created_at, b.updated_at, b.committed_at, b.undone_at,
                   (SELECT COUNT(*) FROM crypto_operations o
                    WHERE o.import_batch_id = b.id) AS operations
            FROM crypto_import_batches b
            WHERE b.user_id = ?
            ORDER BY b.created_at DESC
            """,
            (user_id,),
        ).fetchall()
    batches = []
    for row in rows:
        batch = _batch(row)
        if batch is not None:
            batches.append(batch)
    return batches


def save_choices(user_id: str, batch_id: str, choices: dict[str, Any]) -> None:
    with get_connection() as connection:
        connection.execute(
            "UPDATE crypto_import_batches SET choices = ?, updated_at = ?"
            " WHERE id = ? AND user_id = ? AND status = 'draft'",
            (json.dumps(choices, ensure_ascii=False), utc_now_iso(), batch_id, user_id),
        )


def mark_committed(
    connection: sqlite3.Connection,
    batch_id: str,
    *,
    summary: dict[str, Any],
    undo: dict[str, Any],
    stamp: str,
) -> None:
    """Registrata: il contenuto del file non serve piu' e si toglie."""
    connection.execute(
        """
        UPDATE crypto_import_batches SET status = 'committed', payload = NULL,
            summary = ?, undo = ?, committed_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            json.dumps(summary, ensure_ascii=False),
            json.dumps(undo, ensure_ascii=False),
            stamp,
            stamp,
            batch_id,
        ),
    )


def save_summary(batch_id: str, summary: dict[str, Any]) -> None:
    """Il riepilogo dopo la conferma, quando vi si aggiunge cio' che e' venuto dopo."""
    with transaction() as connection:
        connection.execute(
            "UPDATE crypto_import_batches SET summary = ? WHERE id = ?",
            (json.dumps(summary, ensure_ascii=False), batch_id),
        )


def mark_undone(connection: sqlite3.Connection, batch_id: str) -> None:
    now = utc_now_iso()
    connection.execute(
        "UPDATE crypto_import_batches SET status = 'undone', undo = NULL,"
        " undone_at = ?, updated_at = ? WHERE id = ?",
        (now, now, batch_id),
    )


def delete_batch(user_id: str, batch_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM crypto_import_batches"
            " WHERE id = ? AND user_id = ? AND status = 'draft'",
            (batch_id, user_id),
        )
    return cursor.rowcount > 0


# ---------------------------------------------------------------- fisco


def get_tax_settings(user_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM crypto_tax_settings WHERE user_id = ?", (user_id,)
        ).fetchone()
    return dict(row) if row else None


def save_tax_settings(
    connection: sqlite3.Connection,
    user_id: str,
    *,
    tax_start: str | None,
    tax_start_local: str | None,
    import_batch_id: str | None,
) -> None:
    connection.execute(
        """
        INSERT INTO crypto_tax_settings (
            user_id, tax_start, tax_start_local, import_batch_id, updated_at
        ) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET tax_start = excluded.tax_start,
            tax_start_local = excluded.tax_start_local,
            import_batch_id = excluded.import_batch_id,
            updated_at = excluded.updated_at
        """,
        (user_id, tax_start, tax_start_local, import_batch_id, utc_now_iso()),
    )


def delete_tax_settings(connection: sqlite3.Connection, user_id: str) -> None:
    connection.execute("DELETE FROM crypto_tax_settings WHERE user_id = ?", (user_id,))


def list_opening_lots(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM crypto_tax_opening_lots WHERE user_id = ? ORDER BY position",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def replace_opening_lots(
    connection: sqlite3.Connection,
    user_id: str,
    lots: list[dict[str, Any]],
    import_batch_id: str | None,
) -> None:
    connection.execute(
        "DELETE FROM crypto_tax_opening_lots WHERE user_id = ?", (user_id,)
    )
    connection.executemany(
        """
        INSERT INTO crypto_tax_opening_lots (
            user_id, position, asset_id, quantity, cost_eur, acquired_at,
            source_ref, note, import_batch_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                user_id,
                position,
                lot["asset_id"],
                lot["quantity"],
                lot["cost_eur"],
                lot["acquired_at"],
                lot.get("source_ref"),
                lot.get("note"),
                import_batch_id,
            )
            for position, lot in enumerate(lots)
        ],
    )


def list_tax_years(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM crypto_tax_years WHERE user_id = ? ORDER BY year",
            (user_id,),
        ).fetchall()
    years = []
    for row in rows:
        payload = dict(row)
        payload["data"] = json.loads(payload["data"])
        years.append(payload)
    return years


def save_tax_year(
    connection: sqlite3.Connection,
    user_id: str,
    year: int,
    *,
    status: str,
    origin: str,
    data: dict[str, Any],
    import_batch_id: str | None,
) -> None:
    connection.execute(
        """
        INSERT INTO crypto_tax_years (
            user_id, year, status, origin, data, import_batch_id, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, year) DO UPDATE SET status = excluded.status,
            origin = excluded.origin, data = excluded.data,
            import_batch_id = excluded.import_batch_id,
            updated_at = excluded.updated_at
        """,
        (
            user_id,
            year,
            status,
            origin,
            json.dumps(data, ensure_ascii=False),
            import_batch_id,
            utc_now_iso(),
        ),
    )


def delete_tax_year(connection: sqlite3.Connection, user_id: str, year: int) -> None:
    connection.execute(
        "DELETE FROM crypto_tax_years WHERE user_id = ? AND year = ?", (user_id, year)
    )


# ---------------------------------------------------------------- spiegazioni


def list_explanations(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM crypto_balance_explanations WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def save_explanation(
    user_id: str,
    *,
    venue_id: str,
    network: str | None,
    asset_id: str,
    difference: str,
    note: str,
) -> None:
    with transaction() as connection:
        connection.execute(
            "DELETE FROM crypto_balance_explanations WHERE venue_id = ?"
            " AND COALESCE(network, '') = COALESCE(?, '') AND asset_id = ?",
            (venue_id, network, asset_id),
        )
        connection.execute(
            """
            INSERT INTO crypto_balance_explanations (
                user_id, venue_id, network, asset_id, difference, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, venue_id, network, asset_id, difference, note, utc_now_iso()),
        )


def delete_explanation(
    user_id: str, *, venue_id: str, network: str | None, asset_id: str
) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM crypto_balance_explanations WHERE user_id = ?"
            " AND venue_id = ? AND COALESCE(network, '') = COALESCE(?, '')"
            " AND asset_id = ?",
            (user_id, venue_id, network, asset_id),
        )
    return cursor.rowcount > 0
