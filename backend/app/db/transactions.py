from __future__ import annotations

import sqlite3
from typing import Any
from uuid import uuid4

from app.db.connection import get_connection
from app.db.timestamps import utc_now_iso

_TRANSACTION_SELECT = """
    SELECT
        t.*,
        c.name AS card_name,
        c.isin,
        c.morningstar_security_id,
        c.canonical_symbol,
        -- Serve a valorizzare le posizioni, non a descriverle: senza, i prezzi
        -- scaricati da Yahoo per una scheda che un canonical_symbol non ce l'ha
        -- (le obbligazioni) non si ritrovavano piu'. Vedi resolve_latest_price.
        c.yahoo_symbol,
        c.price_provider,
        -- Un rendimento fisso sposta i prezzi sulla serie calcolata (fixed_yield).
        c.fixed_yield,
        -- Il listino serve a ricostruire il ticker Yahoo con il suo suffisso
        -- ('VWCE' + Borsa Italiana = 'VWCE.MI'): senza, chi legge cerca sotto
        -- una chiave diversa da quella sotto cui si e' scritto. Vedi
        -- price_routing.
        c.exchange,
        c.primary_identifier,
        c.primary_identifier_type,
        c.instrument_type,
            c.holdings_download_policy,
        c.maturity_date,
        c.redemption_price,
        c.min_lot,
        -- Se il prezzo quotato comprende gia' il rateo: decide se il rateo si
        -- somma alla cassa o si scorpora dal carico (vedi _prepare_transaction_data).
        c.quotation_mode,
        -- Se e' indicizzato: rateo e cedole attese diventano stime per difetto,
        -- e la posizione lo dichiara.
        c.bond_structure,
        c.currency
    FROM portfolio_transactions t
    JOIN instrument_cards c ON c.id = t.card_id
"""


def insert_transaction(
    portfolio_id: str, transaction: dict[str, Any]
) -> dict[str, Any]:
    transaction_id = str(uuid4())
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO portfolio_transactions (
                id, portfolio_id, card_id, type, trade_date, quantity, price,
                amount, split_ratio, accrued_interest, fees, fees_currency,
                tax, tax_currency, fx_rate, amount_eur, note, tax_source,
                settlement_currency, settlement_amount, taxable_share,
                generated_loss, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                transaction_id,
                portfolio_id,
                transaction.get("card_id"),
                transaction.get("type"),
                transaction.get("trade_date"),
                transaction.get("quantity"),
                transaction.get("price"),
                transaction.get("amount"),
                transaction.get("split_ratio"),
                float(transaction.get("accrued_interest") or 0),
                float(transaction.get("fees") or 0),
                transaction.get("fees_currency") or "EUR",
                float(transaction.get("tax") or 0),
                transaction.get("tax_currency") or "EUR",
                float(transaction.get("fx_rate") or 1),
                float(transaction.get("amount_eur") or 0),
                transaction.get("note"),
                transaction.get("tax_source", "unknown"),
                transaction.get("settlement_currency") or "EUR",
                transaction.get("settlement_amount"),
                transaction.get("taxable_share"),
                transaction.get("generated_loss"),
                now,
                now,
            ),
        )
    detail = get_transaction(transaction_id)
    if detail is None:  # pragma: no cover - defensive guard
        raise RuntimeError("Operazione creata ma non riletta dal database.")
    return detail


def get_earliest_trade_date(user_id: str) -> str | None:
    """Data della prima operazione dell'utente: da li' in poi serve lo storico
    dei cambi per ricostruire il valore dei portafogli."""
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT MIN(t.trade_date) AS first_date
            FROM portfolio_transactions t
            JOIN portfolios p ON p.id = t.portfolio_id
            WHERE p.user_id = ?
            """,
            (user_id,),
        ).fetchone()
    return str(row["first_date"]) if row and row["first_date"] else None


def list_transactions(portfolio_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            {_TRANSACTION_SELECT}
            WHERE t.portfolio_id = ?
            ORDER BY t.trade_date, t.created_at, t.id
            """,
            (portfolio_id,),
        ).fetchall()
    return [_row_to_payload(row) for row in rows]


def list_transactions_for_card(card_id: str, user_id: str) -> list[dict[str, Any]]:
    """Tutte le operazioni su una scheda, in qualunque portafoglio dell'utente.

    Gemella di list_transactions, che taglia per portafoglio: qui il taglio e' per
    scheda, e il join su portfolios serve a non far uscire le operazioni di un
    altro utente su una scheda che e' invece condivisa fra tutti.
    """
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            {_TRANSACTION_SELECT}
            JOIN portfolios p ON p.id = t.portfolio_id
            WHERE t.card_id = ? AND p.user_id = ?
            ORDER BY t.trade_date, t.created_at, t.id
            """,
            (card_id, user_id),
        ).fetchall()
    return [_row_to_payload(row) for row in rows]


def get_transaction(
    transaction_id: str,
    portfolio_id: str | None = None,
) -> dict[str, Any] | None:
    where = "t.id = ?"
    params: list[Any] = [transaction_id]
    if portfolio_id is not None:
        where += " AND t.portfolio_id = ?"
        params.append(portfolio_id)
    with get_connection() as connection:
        row = connection.execute(
            f"{_TRANSACTION_SELECT} WHERE {where}",
            params,
        ).fetchone()
    return _row_to_payload(row) if row else None


def update_transaction(
    transaction_id: str,
    updates: dict[str, Any],
) -> dict[str, Any] | None:
    columns = [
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
    ]
    assignments = [f"{column} = ?" for column in columns]
    values = [
        (updates.get(column) or "EUR")
        if column == "settlement_currency"
        else updates.get(column)
        for column in columns
    ]
    with get_connection() as connection:
        cursor = connection.execute(
            f"""
            UPDATE portfolio_transactions
            SET {", ".join(assignments)}, updated_at = ?
            WHERE id = ?
            """,
            [*values, utc_now_iso(), transaction_id],
        )
        if cursor.rowcount == 0:
            return None
    return get_transaction(transaction_id)


def delete_transaction(transaction_id: str) -> bool:
    # Il movimento di conto derivato viene rimosso dalla FK ON DELETE CASCADE.
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM portfolio_transactions WHERE id = ?", (transaction_id,)
        )
    return cursor.rowcount > 0


def count_transactions_for_card(card_id: str) -> int:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS total FROM portfolio_transactions WHERE card_id = ?",
            (card_id,),
        ).fetchone()
    return int(row["total"] if row else 0)


def insert_coupon_dismissal(portfolio_id: str, card_id: str, coupon_date: str) -> None:
    with get_connection() as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO coupon_dismissals (
                id, portfolio_id, card_id, coupon_date, created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (str(uuid4()), portfolio_id, card_id, coupon_date, utc_now_iso()),
        )


def list_coupon_dismissals(portfolio_id: str) -> set[tuple[str, str]]:
    """Coppie (card_id, coupon_date) gia' rifiutate per il portafoglio."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT card_id, coupon_date FROM coupon_dismissals WHERE portfolio_id = ?",
            (portfolio_id,),
        ).fetchall()
    return {(str(row["card_id"]), str(row["coupon_date"])) for row in rows}


def replace_positions(portfolio_id: str, positions: list[tuple[str, float]]) -> None:
    """Materializza le quantita' correnti (derivate dalle operazioni) in
    portfolio_positions, cosi' composizione e analisi riusano i flussi esistenti."""
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM portfolio_positions WHERE portfolio_id = ?",
            (portfolio_id,),
        )
        connection.executemany(
            """
            INSERT INTO portfolio_positions (
                id, portfolio_id, card_id, shares, weight_pct, created_at
            )
            VALUES (?, ?, ?, ?, NULL, ?)
            """,
            [
                (str(uuid4()), portfolio_id, card_id, shares, now)
                for card_id, shares in positions
            ],
        )


def _row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)
