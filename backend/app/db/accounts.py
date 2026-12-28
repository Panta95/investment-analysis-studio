from __future__ import annotations

import sqlite3
from typing import Any
from uuid import uuid4

from app.db.connection import get_connection
from app.db.timestamps import utc_now_iso
from app.services.errors import NotFoundError


def insert_account(user_id: str, account: dict[str, Any]) -> dict[str, Any]:
    account_id = str(uuid4())
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO accounts (
                id, user_id, name, description, currency, opening_balance,
                interest_rate, interest_frequency, interest_tax_rate,
                interest_start_date, fee_fixed, fee_pct, fee_min, fee_max,
                fractional_shares, parent_account_id, stamp_duty_period,
                stamp_duty_fixed, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                account_id,
                user_id,
                account.get("name"),
                account.get("description"),
                account.get("currency") or "EUR",
                float(account.get("opening_balance") or 0),
                account.get("interest_rate"),
                account.get("interest_frequency"),
                float(account.get("interest_tax_rate") or 26),
                account.get("interest_start_date"),
                float(account.get("fee_fixed") or 0),
                float(account.get("fee_pct") or 0),
                float(account.get("fee_min") or 0),
                account.get("fee_max"),
                # Chi non lo dice ammette le frazioni: e' il comportamento di prima.
                int(bool(account.get("fractional_shares", True))),
                account.get("parent_account_id"),
                account.get("stamp_duty_period") or "none",
                float(account.get("stamp_duty_fixed") or 0),
                now,
                now,
            ),
        )
    detail = get_account(account_id, user_id=user_id)
    if detail is None:  # pragma: no cover - defensive guard
        raise RuntimeError("Conto creato ma non riletto dal database.")
    return detail


_ACCOUNT_SELECT = """
    SELECT
        a.*,
        COALESCE(
            (SELECT SUM(m.amount) FROM account_movements m WHERE m.account_id = a.id),
            0
        ) AS movements_total,
        (SELECT COUNT(*) FROM account_movements m WHERE m.account_id = a.id)
            AS movement_count,
        (SELECT MAX(m.movement_date) FROM account_movements m WHERE m.account_id = a.id)
            AS last_movement_date,
        (SELECT COUNT(*) FROM portfolios p WHERE p.account_id = a.id)
            AS linked_portfolio_count
    FROM accounts a
"""


def list_accounts(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            {_ACCOUNT_SELECT}
            WHERE a.user_id = ?
            ORDER BY a.created_at, a.name
            """,
            (user_id,),
        ).fetchall()
    return [_account_row_to_payload(row) for row in rows]


def list_account_currencies(user_id: str) -> list[str]:
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT DISTINCT currency
            FROM accounts
            WHERE user_id = ? AND currency IS NOT NULL AND currency <> ''
            """,
            (user_id,),
        ).fetchall()
    return [str(row["currency"]) for row in rows]


def require_account(account_id: str, user_id: str) -> dict[str, Any]:
    """Come get_account, ma l'assenza e' un 404 invece di None."""
    found = get_account(account_id, user_id=user_id)
    if found is None:
        raise NotFoundError("Conto non trovato.")
    return found


def get_account(account_id: str, user_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            f"""
            {_ACCOUNT_SELECT}
            WHERE a.id = ? AND a.user_id = ?
            """,
            (account_id, user_id),
        ).fetchone()
    return _account_row_to_payload(row) if row else None


def update_account(
    account_id: str,
    updates: dict[str, Any],
    fields_set: set[str],
    user_id: str,
) -> dict[str, Any] | None:
    assignments: list[str] = []
    values: list[Any] = []
    for column in [
        "name",
        "description",
        "currency",
        "opening_balance",
        "interest_rate",
        "interest_frequency",
        "interest_tax_rate",
        "interest_start_date",
        "fee_fixed",
        "fee_pct",
        "fee_min",
        "fee_max",
        "fractional_shares",
        "stamp_duty_period",
        "stamp_duty_fixed",
    ]:
        if column in fields_set:
            assignments.append(f"{column} = ?")
            value = updates.get(column)
            if column == "fractional_shares":
                value = int(bool(value))
            values.append(value)

    with get_connection() as connection:
        exists = connection.execute(
            "SELECT id FROM accounts WHERE id = ? AND user_id = ?",
            (account_id, user_id),
        ).fetchone()
        if exists is None:
            return None
        if assignments:
            connection.execute(
                f"""
                UPDATE accounts
                SET {", ".join([*assignments, "updated_at = ?"])}
                WHERE id = ?
                """,
                [*values, utc_now_iso(), account_id],
            )
    return get_account(account_id, user_id=user_id)


def delete_account(account_id: str, user_id: str) -> bool:
    with get_connection() as connection:
        exists = connection.execute(
            "SELECT id FROM accounts WHERE id = ? AND user_id = ?",
            (account_id, user_id),
        ).fetchone()
        if exists is None:
            return False
        connection.execute(
            "DELETE FROM account_movements WHERE account_id = ?", (account_id,)
        )
        connection.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    return True


def section_for(account_id: str, currency: str) -> dict[str, Any] | None:
    """Dove si regola un importo in 'currency' sul conto 'account_id'.

    Il conto stesso, se è in quella valuta; altrimenti la sua sezione in quella
    valuta; None se non ne ha.
    """
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT id, name, currency FROM accounts
            WHERE (id = ? AND currency = ?)
               OR (parent_account_id = ? AND currency = ?)
            ORDER BY parent_account_id IS NOT NULL
            LIMIT 1
            """,
            (account_id, currency, account_id, currency),
        ).fetchone()
    return dict(row) if row else None


def section_ids(account_id: str) -> list[str]:
    """Le sezioni in valuta di un conto, nell'ordine della valuta."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id FROM accounts WHERE parent_account_id = ? ORDER BY currency",
            (account_id,),
        ).fetchall()
    return [str(row["id"]) for row in rows]


def count_transaction_movements(account_id: str) -> int:
    """I movimenti del conto che vengono da operazioni di portafoglio."""
    with get_connection() as connection:
        row = connection.execute(
            "SELECT COUNT(*) FROM account_movements"
            " WHERE account_id = ? AND transaction_id IS NOT NULL",
            (account_id,),
        ).fetchone()
    return int(row[0])


def count_linked_portfolios(account_id: str) -> int:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS total FROM portfolios WHERE account_id = ?",
            (account_id,),
        ).fetchone()
    return int(row["total"] if row else 0)


def insert_movement(account_id: str, movement: dict[str, Any]) -> dict[str, Any]:
    movement_id = str(uuid4())
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO account_movements (
                id, account_id, movement_date, amount, tax, category, description,
                transaction_id, transfer_group, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                movement_id,
                account_id,
                movement.get("movement_date"),
                float(movement.get("amount") or 0),
                float(movement.get("tax") or 0),
                movement.get("category"),
                movement.get("description"),
                movement.get("transaction_id"),
                movement.get("transfer_group"),
                now,
                now,
            ),
        )
    detail = get_movement(movement_id)
    if detail is None:  # pragma: no cover - defensive guard
        raise RuntimeError("Movimento creato ma non riletto dal database.")
    return detail


_MOVEMENT_COLUMNS = """
        m.*,
        (SELECT wallet_id FROM tax_settlements WHERE id=m.tax_settlement_id) AS tax_wallet_id,
        (SELECT w.name FROM tax_settlements s JOIN tax_wallets w ON w.id = s.wallet_id
            WHERE s.id = m.tax_settlement_id) AS tax_wallet_name,
        (SELECT o.account_id FROM account_movements o
            WHERE o.transfer_group = m.transfer_group AND o.id <> m.id LIMIT 1)
            AS transfer_account_id,
        (SELECT oa.name FROM account_movements o JOIN accounts oa ON oa.id = o.account_id
            WHERE o.transfer_group = m.transfer_group AND o.id <> m.id LIMIT 1)
            AS transfer_account_name,
        t.portfolio_id AS portfolio_id,
        p.name AS portfolio_name"""

#: Da dove viene un movimento. Nel database e' implicito nelle colonne di
#: collegamento; l'elenco lo filtra e il CSV lo scrive.
_ORIGIN_WHERE = {
    "transaction": "m.transaction_id IS NOT NULL",
    "tax": "m.tax_settlement_id IS NOT NULL",
    "transfer": "m.transfer_group IS NOT NULL",
    "manual": (
        "m.transaction_id IS NULL AND m.tax_settlement_id IS NULL "
        "AND m.transfer_group IS NULL"
    ),
}
_MOVEMENT_JOINS = """
    FROM account_movements m
    LEFT JOIN portfolio_transactions t ON t.id = m.transaction_id
    LEFT JOIN portfolios p ON p.id = t.portfolio_id
"""
_MOVEMENT_SELECT = f"SELECT{_MOVEMENT_COLUMNS}{_MOVEMENT_JOINS}"


def _movement_order(alias: str = "m", *, descending: bool = False) -> str:
    """L'ordine dei movimenti, unico per elenco e saldo progressivo.

    Nello stesso giorno le entrate vengono prima delle uscite: un acquisto pagato
    con una vendita dello stesso giorno non deve mandare il saldo in rosso per il
    solo ordine di inserimento. created_at e id rendono l'ordine stabile.
    """
    d = "DESC" if descending else "ASC"
    return (
        f"{alias}.movement_date {d}, ({alias}.amount < 0) {d}, "
        f"{alias}.created_at {d}, {alias}.id {d}"
    )


# Saldo dopo ogni movimento, calcolato su TUTTI i movimenti del conto: filtri e
# pagine si applicano dopo, cosi' il saldo di una riga non dipende da cosa si vede.
_RUNNING_BALANCE = f"""
    running AS (
        SELECT
            m.id,
            m.movement_date,
            m.amount,
            m.created_at,
            ROUND(
                a.opening_balance
                + SUM(m.amount) OVER (
                    ORDER BY {_movement_order()} ROWS UNBOUNDED PRECEDING
                ),
                2
            ) AS balance_after
        FROM account_movements m
        JOIN accounts a ON a.id = m.account_id
        WHERE m.account_id = ?
    )
"""


def list_movements(
    account_id: str,
    date_from: str | None = None,
    date_to: str | None = None,
    category: str | None = None,
    limit: int = 100,
    offset: int = 0,
    query: str | None = None,
    origin: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    where = ["m.account_id = ?"]
    params: list[Any] = [account_id]
    if origin:
        where.append(_ORIGIN_WHERE[origin])
    if date_from:
        where.append("m.movement_date >= ?")
        params.append(date_from)
    if date_to:
        where.append("m.movement_date <= ?")
        params.append(date_to)
    if category:
        where.append("m.category = ?")
        params.append(category)
    needle = (query or "").strip().casefold()
    if needle:
        where.append("instr(ledger_casefold(COALESCE(m.description, '')), ?) > 0")
        params.append(needle)
    where_sql = " AND ".join(where)

    with get_connection() as connection:
        # Unicode-aware literal substring search, shared by count and pagination.
        if needle:
            connection.create_function(
                "ledger_casefold", 1, str.casefold, deterministic=True
            )
        total_row = connection.execute(
            f"SELECT COUNT(*) AS total FROM account_movements m WHERE {where_sql}",
            params,
        ).fetchone()
        rows = connection.execute(
            f"""
            WITH {_RUNNING_BALANCE}
            SELECT{_MOVEMENT_COLUMNS}, r.balance_after
            {_MOVEMENT_JOINS}
            JOIN running r ON r.id = m.id
            WHERE {where_sql}
            ORDER BY {_movement_order(descending=True)}
            LIMIT ? OFFSET ?
            """,
            [account_id, *params, limit, offset],
        ).fetchall()
    total = int(total_row["total"] if total_row else 0)
    return [_movement_row_to_payload(row) for row in rows], total


def balance_points(
    account_id: str, date_from: str | None = None
) -> list[dict[str, Any]]:
    """Il saldo a fine giornata in ogni giorno con movimenti, dal primo all'ultimo.

    Con date_from il primo punto e' il saldo di partenza di quel giorno (quello
    della sera prima), cosi' la linea comincia dove comincia il periodo.
    """
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            WITH {_RUNNING_BALANCE},
            ranked AS (
                SELECT r.movement_date, r.balance_after,
                    ROW_NUMBER() OVER (
                        PARTITION BY r.movement_date ORDER BY {_movement_order("r", descending=True)}
                    ) AS n
                FROM running r
            )
            SELECT movement_date, balance_after FROM ranked WHERE n = 1
            ORDER BY movement_date
            """,
            (account_id,),
        ).fetchall()
        opening = connection.execute(
            "SELECT opening_balance FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
    points = [
        {"date": str(row["movement_date"]), "balance": float(row["balance_after"])}
        for row in rows
    ]
    if not date_from:
        return points
    before = [point for point in points if point["date"] < date_from]
    start = before[-1]["balance"] if before else float(opening["opening_balance"] or 0)
    return [
        {"date": date_from, "balance": start},
        *(point for point in points if point["date"] >= date_from),
    ]


def first_negative_balance(account_id: str) -> dict[str, Any] | None:
    """Il primo movimento dopo il quale il saldo del conto e' sotto zero.

    Data e saldo di quel momento, o None se il saldo non e' mai negativo. Serve a
    trovare dove manca un movimento: il buco sta in quel giorno o prima.
    """
    with get_connection() as connection:
        row = connection.execute(
            f"""
            WITH {_RUNNING_BALANCE}
            SELECT r.movement_date, r.balance_after
            FROM running r
            WHERE r.balance_after < 0
            ORDER BY {_movement_order("r")}
            LIMIT 1
            """,
            (account_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "movement_date": str(row["movement_date"]),
        "balance": float(row["balance_after"]),
    }


def get_movement(
    movement_id: str, account_id: str | None = None
) -> dict[str, Any] | None:
    where = "m.id = ?"
    params: list[Any] = [movement_id]
    if account_id is not None:
        where += " AND m.account_id = ?"
        params.append(account_id)
    with get_connection() as connection:
        row = connection.execute(
            f"{_MOVEMENT_SELECT} WHERE {where}",
            params,
        ).fetchone()
    return _movement_row_to_payload(row) if row else None


def get_movement_by_transaction(transaction_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            f"{_MOVEMENT_SELECT} WHERE m.transaction_id = ?",
            (transaction_id,),
        ).fetchone()
    return _movement_row_to_payload(row) if row else None


def update_movement(
    movement_id: str,
    updates: dict[str, Any],
    fields_set: set[str],
) -> dict[str, Any] | None:
    assignments: list[str] = []
    values: list[Any] = []
    for column in [
        "account_id",
        "movement_date",
        "amount",
        "tax",
        "category",
        "description",
    ]:
        if column in fields_set:
            assignments.append(f"{column} = ?")
            values.append(updates.get(column))

    with get_connection() as connection:
        exists = connection.execute(
            "SELECT id FROM account_movements WHERE id = ?",
            (movement_id,),
        ).fetchone()
        if exists is None:
            return None
        if assignments:
            connection.execute(
                f"""
                UPDATE account_movements
                SET {", ".join([*assignments, "updated_at = ?"])}
                WHERE id = ?
                """,
                [*values, utc_now_iso(), movement_id],
            )
    return get_movement(movement_id)


def delete_movement(movement_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM account_movements WHERE id = ?", (movement_id,)
        )
    return cursor.rowcount > 0


def _account_row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    movements_total = float(payload.pop("movements_total") or 0)
    payload["balance"] = round(
        float(payload.get("opening_balance") or 0) + movements_total, 2
    )
    payload["movement_count"] = int(payload.get("movement_count") or 0)
    payload["linked_portfolio_count"] = int(payload.get("linked_portfolio_count") or 0)
    return payload


def _movement_row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    # Il lordo non si memorizza: si deriva. 'amount' e' il netto accreditato, ed e' quello
    # che fa il saldo; il lordo esiste solo per farti vedere quanto ti hanno trattenuto.
    payload["gross"] = round(
        float(payload.get("amount") or 0) + float(payload.get("tax") or 0), 2
    )
    return payload


# ---------------------------------------------------------------- interessi


def list_movements_for_interest(account_id: str) -> list[tuple[str, float]]:
    """Data e importo di TUTTI i movimenti del conto, in ordine.

    Servono tutti, non solo quelli del periodo da calcolare: 'opening_balance' e' il
    saldo al giorno zero, non a inizio periodo, quindi la giacenza a una data si
    ricostruisce solo ripartendo dall'inizio. Si leggono due colonne e non l'intera
    riga, che e' quanto basta a tenere il costo trascurabile su un conto personale.
    """
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT movement_date, amount
            FROM account_movements
            WHERE account_id = ?
            ORDER BY movement_date, created_at
            """,
            (account_id,),
        ).fetchall()
    return [(str(row["movement_date"]), float(row["amount"])) for row in rows]


def insert_interest_dismissal(account_id: str, period_end: str) -> None:
    with get_connection() as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO account_interest_dismissals (
                id, account_id, period_end, created_at
            )
            VALUES (?, ?, ?, ?)
            """,
            (str(uuid4()), account_id, period_end, utc_now_iso()),
        )


def list_interest_dismissals(account_id: str) -> set[str]:
    """Le chiusure di periodo che l'utente ha scelto di non registrare."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT period_end FROM account_interest_dismissals WHERE account_id = ?",
            (account_id,),
        ).fetchall()
    return {str(row["period_end"]) for row in rows}


# ---------------------------------------------------------------- aggregazioni


def _cashflow_where(
    user_id: str,
    date_from: str,
    date_to: str,
    account_id: str | None,
) -> tuple[str, list[Any]]:
    where = ["a.user_id = ?", "m.movement_date >= ?", "m.movement_date <= ?"]
    params: list[Any] = [user_id, date_from, date_to]
    if account_id:
        where.append("m.account_id = ?")
        params.append(account_id)
    return " AND ".join(where), params


def aggregate_by_category(
    user_id: str,
    date_from: str,
    date_to: str,
    account_id: str | None = None,
) -> list[dict[str, Any]]:
    """Entrate e uscite per categoria, tenute separate per valuta.

    Il raggruppamento per valuta non e' un dettaglio: la conversione in euro non si puo'
    fare in SQL (i tassi stanno nella cache e li legge services/fx.py), quindi sommare
    qui dentro conti in valuta diversa significherebbe sommare dollari a euro come se
    fossero la stessa unita'. Si raggruppa anche per valuta e la somma la fa Python,
    dopo aver convertito.
    """
    where_sql, params = _cashflow_where(user_id, date_from, date_to, account_id)
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT
                m.category AS category,
                a.currency AS currency,
                SUM(CASE WHEN m.amount > 0 THEN m.amount ELSE 0 END) AS income,
                SUM(CASE WHEN m.amount < 0 THEN -m.amount ELSE 0 END) AS expense,
                COUNT(*) AS movements
            FROM account_movements m
            JOIN accounts a ON a.id = m.account_id
            WHERE {where_sql}
            GROUP BY m.category, a.currency
            """,
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def aggregate_by_month(
    user_id: str,
    date_from: str,
    date_to: str,
    account_id: str | None = None,
) -> list[dict[str, Any]]:
    """Entrate e uscite mese per mese, per valuta (vedi aggregate_by_category)."""
    where_sql, params = _cashflow_where(user_id, date_from, date_to, account_id)
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT
                substr(m.movement_date, 1, 7) AS month,
                m.category AS category,
                a.currency AS currency,
                SUM(CASE WHEN m.amount > 0 THEN m.amount ELSE 0 END) AS income,
                SUM(CASE WHEN m.amount < 0 THEN -m.amount ELSE 0 END) AS expense
            FROM account_movements m
            JOIN accounts a ON a.id = m.account_id
            WHERE {where_sql}
            GROUP BY month, m.category, a.currency
            ORDER BY month
            """,
            params,
        ).fetchall()
    return [dict(row) for row in rows]
