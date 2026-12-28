"""Snapshot dei soli campi recuperabili dei modelli e delle posizioni complete."""

from app.db.connection import get_connection
from app.db.history import require_transaction, timestamp, utc_now

MODEL_FIELDS = (
    "name",
    "description",
    "allocation_mode",
    "rebalancing",
    "construction_mode",
    "categories_json",
    "category_sort",
    "position_sort",
    "target_amount",
)
MODEL_COLUMNS = ("id", "created_at", "updated_at", *MODEL_FIELDS)
POSITION_COLUMNS = (
    "id",
    "portfolio_id",
    "card_id",
    "shares",
    "weight_pct",
    "enabled",
    "created_at",
    "category_id",
    "relative_weight_pct",
    "absolute_weight_pct",
    "sort_order",
)


def model_snapshot(portfolio_id: str) -> dict | None:
    with get_connection() as connection:
        row = connection.execute(
            f"SELECT {', '.join(MODEL_COLUMNS)} FROM portfolios WHERE id = ?",
            (portfolio_id,),
        ).fetchone()
        if row is None:
            return None
        positions = connection.execute(
            f"SELECT {', '.join(POSITION_COLUMNS)} FROM portfolio_positions "
            "WHERE portfolio_id = ? ORDER BY id",
            (portfolio_id,),
        ).fetchall()
        return {"model": dict(row), "positions": [dict(row) for row in positions]}


def position_identity_available(position_id: str, portfolio_id: str) -> bool:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT portfolio_id FROM portfolio_positions WHERE id = ?", (position_id,)
        ).fetchone()
        return row is None or row["portfolio_id"] == portfolio_id


def restore_model(portfolio_id: str, snapshot: dict) -> None:
    """Non ricrea il contenitore e non modifica i portafogli che lo referenziano."""
    snapshot = normalize_model_snapshot(snapshot)
    with get_connection() as connection:
        require_transaction(connection)
        row = snapshot["model"]
        connection.execute(
            f"UPDATE portfolios SET {', '.join(f'{column} = ?' for column in MODEL_FIELDS)}, "
            "updated_at = ? WHERE id = ?",
            [
                *[row[column] for column in MODEL_FIELDS],
                timestamp(utc_now()),
                portfolio_id,
            ],
        )
        connection.execute(
            "DELETE FROM portfolio_positions WHERE portfolio_id = ?", (portfolio_id,)
        )
        for row in snapshot["positions"]:
            connection.execute(
                f"INSERT INTO portfolio_positions ({', '.join(POSITION_COLUMNS)}) "
                f"VALUES ({', '.join('?' for _ in POSITION_COLUMNS)})",
                [row[column] for column in POSITION_COLUMNS],
            )


def normalize_model_snapshot(snapshot: dict) -> dict:
    """Read old history images with the same defaults as migrations 33 and 44."""
    model = {
        "construction_mode": "instruments",
        "categories_json": "[]",
        "category_sort": "manual",
        "position_sort": "manual",
        "target_amount": None,
        **snapshot["model"],
    }
    positions = snapshot["positions"]
    with get_connection() as connection:
        names = {
            row["id"]: row["name"] or ""
            for row in connection.execute("SELECT id, name FROM instrument_cards")
        }
    legacy_order = {
        p["id"]: i
        for i, p in enumerate(
            sorted(
                positions,
                key=lambda p: (p["created_at"], names.get(p["card_id"], ""), p["id"]),
            )
        )
    }
    return {
        "model": model,
        "positions": [
            {
                "category_id": None,
                "relative_weight_pct": None,
                "absolute_weight_pct": None,
                "sort_order": legacy_order[p["id"]],
                **p,
            }
            for p in positions
        ],
    }
