"""Snapshot e ripristino interni con colonne ammesse esplicitamente."""

from app.db.connection import get_connection
from app.db.history import require_transaction, timestamp, utc_now

TRANSACTION_COLUMNS = (
    "id",
    "portfolio_id",
    "card_id",
    "type",
    "trade_date",
    "quantity",
    "price",
    "amount",
    "split_ratio",
    "accrued_interest",
    "fees",
    "fees_currency",
    "tax",
    "tax_source",
    "tax_currency",
    "fx_rate",
    "amount_eur",
    "settlement_currency",
    "settlement_amount",
    "taxable_share",
    "generated_loss",
    "note",
    "created_at",
    "updated_at",
)
#: I valori delle colonne nate dopo che un'istantanea è stata salvata: le
#: operazioni di prima si regolavano tutte in euro.
TRANSACTION_DEFAULTS = {
    "tax_source": "legacy",
    "settlement_currency": "EUR",
    "settlement_amount": None,
    "taxable_share": None,
    "generated_loss": None,
}
MOVEMENT_COLUMNS = (
    "id",
    "account_id",
    "movement_date",
    "amount",
    "tax",
    "category",
    "description",
    "transaction_id",
    "transfer_group",
    "created_at",
    "updated_at",
)


def transaction_snapshot(transaction_id: str) -> dict | None:
    with get_connection() as connection:
        row = connection.execute(
            f"SELECT {', '.join(TRANSACTION_COLUMNS)} FROM portfolio_transactions WHERE id = ?",
            (transaction_id,),
        ).fetchone()
        if row is None:
            return None
        movements = connection.execute(
            f"SELECT {', '.join(MOVEMENT_COLUMNS)} FROM account_movements "
            "WHERE transaction_id = ? ORDER BY id",
            (transaction_id,),
        ).fetchall()
        return {"transaction": dict(row), "movements": [dict(row) for row in movements]}


def movement_identity_available(movement_id: str, transaction_id: str) -> bool:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT transaction_id FROM account_movements WHERE id = ?",
            (movement_id,),
        ).fetchone()
        return row is None or row["transaction_id"] == transaction_id


def restore_transaction(transaction_id: str, snapshot: dict | None) -> None:
    """Il chiamante ha gia' verificato immagini, proprieta' e dipendenze."""
    with get_connection() as connection:
        require_transaction(connection)
        connection.execute(
            "DELETE FROM portfolio_transactions WHERE id = ?", (transaction_id,)
        )
        if snapshot is None:
            return
        now = timestamp(utc_now())
        row = {**TRANSACTION_DEFAULTS, **snapshot["transaction"], "updated_at": now}
        connection.execute(
            f"INSERT INTO portfolio_transactions ({', '.join(TRANSACTION_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in TRANSACTION_COLUMNS)})",
            [row[column] for column in TRANSACTION_COLUMNS],
        )
        for movement in snapshot["movements"]:
            row = {**movement, "updated_at": now}
            connection.execute(
                f"INSERT INTO account_movements ({', '.join(MOVEMENT_COLUMNS)}) "
                f"VALUES ({', '.join('?' for _ in MOVEMENT_COLUMNS)})",
                [row[column] for column in MOVEMENT_COLUMNS],
            )
