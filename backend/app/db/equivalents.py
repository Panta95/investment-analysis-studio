"""SQL dei gruppi di strumenti equivalenti."""

from __future__ import annotations

import sqlite3


def group_rows(connection: sqlite3.Connection, user_id: str) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM equivalent_groups WHERE user_id = ? ORDER BY name, id",
        (user_id,),
    ).fetchall()


def group_row(
    connection: sqlite3.Connection, user_id: str, group_id: str
) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM equivalent_groups WHERE id = ? AND user_id = ?",
        (group_id, user_id),
    ).fetchone()


def member_rows(connection: sqlite3.Connection, user_id: str) -> list[sqlite3.Row]:
    """I membri di tutti i gruppi dell'utente, con i dati della scheda, in ordine."""
    return connection.execute(
        """
        SELECT m.group_id, m.card_id, c.name, c.isin, c.instrument_type, c.currency
        FROM equivalent_group_members m
        JOIN instrument_cards c ON c.id = m.card_id
        WHERE m.user_id = ?
        ORDER BY m.group_id, m.position, m.card_id
        """,
        (user_id,),
    ).fetchall()


def name_taken(
    connection: sqlite3.Connection, user_id: str, name: str, group_id: str | None
) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM equivalent_groups WHERE user_id = ? AND name = ?"
            " AND id IS NOT ?",
            (user_id, name, group_id),
        ).fetchone()
        is not None
    )


def insert_group(
    connection: sqlite3.Connection, group_id: str, user_id: str, name: str, now: str
) -> None:
    connection.execute(
        "INSERT INTO equivalent_groups (id, user_id, name, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (group_id, user_id, name, now, now),
    )


def update_group(
    connection: sqlite3.Connection, group_id: str, name: str, now: str
) -> None:
    connection.execute(
        "UPDATE equivalent_groups SET name = ?, revision = revision + 1,"
        " updated_at = ? WHERE id = ?",
        (name, now, group_id),
    )


def replace_members(
    connection: sqlite3.Connection, group_id: str, user_id: str, card_ids: list[str]
) -> None:
    connection.execute(
        "DELETE FROM equivalent_group_members WHERE group_id = ?", (group_id,)
    )
    connection.executemany(
        "INSERT INTO equivalent_group_members (group_id, user_id, card_id, position)"
        " VALUES (?, ?, ?, ?)",
        [(group_id, user_id, card_id, i) for i, card_id in enumerate(card_ids)],
    )


def delete_group(connection: sqlite3.Connection, group_id: str) -> None:
    connection.execute("DELETE FROM equivalent_groups WHERE id = ?", (group_id,))


def target_rows(connection: sqlite3.Connection, user_id: str) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT id, name, categories_json, leveraged_json FROM target_models"
        " WHERE user_id = ? ORDER BY name, id",
        (user_id,),
    ).fetchall()


def targets_citing_group(
    connection: sqlite3.Connection, group_id: str
) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT m.id, m.name FROM target_model_groups g"
        " JOIN target_models m ON m.id = g.model_id"
        " WHERE g.group_id = ? ORDER BY m.name, m.id",
        (group_id,),
    ).fetchall()


def portfolio_categories(
    connection: sqlite3.Connection, portfolio_id: str
) -> dict[str, str]:
    return {
        str(row["group_id"]): str(row["category_id"])
        for row in connection.execute(
            "SELECT group_id, category_id FROM portfolio_equivalent_categories"
            " WHERE portfolio_id = ?",
            (portfolio_id,),
        )
    }


def replace_portfolio_categories(
    connection: sqlite3.Connection, portfolio_id: str, assignments: dict[str, str]
) -> None:
    connection.execute(
        "DELETE FROM portfolio_equivalent_categories WHERE portfolio_id = ?",
        (portfolio_id,),
    )
    connection.executemany(
        "INSERT INTO portfolio_equivalent_categories"
        " (portfolio_id, group_id, category_id) VALUES (?, ?, ?)",
        [(portfolio_id, group_id, cat) for group_id, cat in assignments.items()],
    )
