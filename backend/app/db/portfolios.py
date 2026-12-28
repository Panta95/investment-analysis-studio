from __future__ import annotations

import json
import sqlite3
from typing import Any
from uuid import uuid4

from app.db.connection import get_connection
from app.db.timestamps import utc_now_iso
from app.services.errors import NotFoundError
from app.services.model_allocation import decorate_model, require_complete


def insert_portfolio(user_id: str, portfolio: dict[str, Any]) -> dict[str, Any]:
    portfolio_id = str(uuid4())
    now = utc_now_iso()

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO portfolios (
                id, user_id, name, description, kind, allocation_mode, rebalancing,
                account_id, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                portfolio_id,
                user_id,
                portfolio.get("name"),
                portfolio.get("description"),
                portfolio.get("kind") or "portfolio",
                portfolio.get("allocation_mode") or "shares",
                portfolio.get("rebalancing") or "daily",
                portfolio.get("account_id"),
                now,
                now,
            ),
        )
        connection.execute(
            "UPDATE portfolios SET construction_mode=?, categories_json=?, category_sort=?, position_sort=?, target_amount=? WHERE id=?",
            (
                portfolio.get("construction_mode", "instruments"),
                json.dumps(portfolio.get("categories", [])),
                portfolio.get("category_sort", "manual"),
                portfolio.get("position_sort", "manual"),
                portfolio.get("target_amount"),
                portfolio_id,
            ),
        )
        for position in portfolio.get("positions") or []:
            _insert_position(connection, portfolio_id, position, now)

    detail = get_portfolio(portfolio_id, user_id=user_id)
    if detail is None:  # pragma: no cover - defensive guard
        raise RuntimeError("Portafoglio creato ma non riletto dal database.")
    return detail


def list_portfolios(user_id: str, kind: str | None = None) -> list[dict[str, Any]]:
    kind_filter = "AND p.kind = ?" if kind else ""
    # I portafogli reali in ordine di creazione: e' l'ordine dei loro colori in
    # tutta la app, e non deve cambiare quando se ne modifica uno.
    order = (
        "p.created_at, p.id"
        if kind == "real"
        else "p.updated_at DESC, p.created_at DESC"
    )
    params: list[Any] = [user_id, *([kind] if kind else [])]
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT
                p.*,
                (
                    SELECT COUNT(*)
                    FROM portfolio_positions pos
                    WHERE pos.portfolio_id = p.id
                ) AS position_count,
                (
                    SELECT COUNT(*)
                    FROM portfolio_positions pos
                    WHERE pos.portfolio_id = p.id AND pos.enabled = 1
                ) AS enabled_position_count
            FROM portfolios p
            WHERE p.user_id = ? {kind_filter}
            ORDER BY {order}
            """,
            params,
        ).fetchall()

    return [_portfolio_row_to_payload(row) for row in rows]


def require_portfolio(portfolio_id: str, user_id: str) -> dict[str, Any]:
    """Come get_portfolio, ma l'assenza e' un 404 invece di None."""
    found = get_portfolio(portfolio_id, user_id=user_id)
    if found is None:
        raise NotFoundError("Portafoglio non trovato.")
    return found


def get_portfolio(portfolio_id: str, user_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT
                p.*,
                (
                    SELECT COUNT(*)
                    FROM portfolio_positions pos
                    WHERE pos.portfolio_id = p.id
                ) AS position_count,
                (
                    SELECT COUNT(*)
                    FROM portfolio_positions pos
                    WHERE pos.portfolio_id = p.id AND pos.enabled = 1
                ) AS enabled_position_count
            FROM portfolios p
            WHERE p.id = ? AND p.user_id = ?
            """,
            (portfolio_id, user_id),
        ).fetchone()
        if row is None:
            return None

        positions = _fetch_positions(connection, portfolio_id)

    payload = _portfolio_row_to_payload(row)
    payload["positions"] = positions
    return decorate_model(payload)


def update_portfolio(
    portfolio_id: str,
    updates: dict[str, Any],
    fields_set: set[str],
    user_id: str,
) -> dict[str, Any] | None:
    now = utc_now_iso()
    assignments: list[str] = []
    values: list[Any] = []

    for column in [
        "name",
        "description",
        "kind",
        "allocation_mode",
        "rebalancing",
        "account_id",
        "benchmark_card_id",
        "benchmark_portfolio_id",
        "model_portfolio_id",
        "target_model_id",
        "pac_amount",
        "target_amount",
        "category_sort",
        "position_sort",
        "construction_mode",
    ]:
        if column in fields_set:
            assignments.append(f"{column} = ?")
            values.append(updates.get(column))

    if "categories" in fields_set:
        assignments.append("categories_json = ?")
        values.append(json.dumps(updates["categories"]))

    with get_connection() as connection:
        exists = connection.execute(
            "SELECT id FROM portfolios WHERE id = ? AND user_id = ?",
            (portfolio_id, user_id),
        ).fetchone()
        if exists is None:
            return None

        if assignments or "positions" in fields_set:
            connection.execute(
                f"""
                UPDATE portfolios
                SET {", ".join([*assignments, "updated_at = ?"])}
                WHERE id = ?
                """,
                [*values, now, portfolio_id],
            )

        if "positions" in fields_set and updates.get("positions") is not None:
            connection.execute(
                "DELETE FROM portfolio_positions WHERE portfolio_id = ?",
                (portfolio_id,),
            )
            for position in updates.get("positions") or []:
                _insert_position(connection, portfolio_id, position, now)

    return get_portfolio(portfolio_id, user_id=user_id)


def delete_portfolio(portfolio_id: str, user_id: str) -> bool:
    with get_connection() as connection:
        exists = connection.execute(
            "SELECT id FROM portfolios WHERE id = ? AND user_id = ?",
            (portfolio_id, user_id),
        ).fetchone()
        if exists is None:
            return False

        connection.execute(
            "DELETE FROM portfolio_positions WHERE portfolio_id = ?",
            (portfolio_id,),
        )
        # Chi lo usava come benchmark o come modello perde il confronto e il
        # riallineamento, non il portafoglio. Come per le schede, non ci si affida
        # alla sola chiave esterna: i database creati prima di essa non ce l'hanno.
        connection.execute(
            "UPDATE portfolios SET benchmark_portfolio_id = NULL "
            "WHERE benchmark_portfolio_id = ?",
            (portfolio_id,),
        )
        connection.execute(
            "UPDATE portfolios SET model_portfolio_id = NULL WHERE model_portfolio_id = ?",
            (portfolio_id,),
        )
        connection.execute("DELETE FROM portfolios WHERE id = ?", (portfolio_id,))

    return True


def enabled_positions(portfolio: dict[str, Any]) -> list[dict[str, Any]]:
    """Le sole posizioni accese del portafoglio.

    Un unico punto per la domanda "quali posizioni contano davvero", cosi'
    composizione, serie composita e riallineamento non possono rispondersi in
    modi diversi. Chi non ha il campo (payload costruiti a mano nei test, o
    posizioni materializzate dai portafogli reali) e' acceso.
    Nei modelli per categorie risolve i pesi globali, esclude i rami a peso
    zero e rifiuta allocazioni incomplete prima di qualunque calcolo.
    """
    require_complete(portfolio)
    decorate_model(portfolio)
    return [
        position
        for position in portfolio.get("positions") or []
        if position.get("enabled", True)
        and (
            portfolio.get("construction_mode") != "categories"
            or (position.get("weight_pct") or 0) > 0
        )
    ]


def get_selected_snapshot_rows(card_id: str) -> list[dict[str, Any]] | None:
    """Righe dello snapshot holdings attivo della scheda, o None se assente."""
    with get_connection() as connection:
        snapshot = connection.execute(
            """
            SELECT id, weight_sum, as_of
            FROM holding_snapshots
            WHERE card_id = ? AND is_selected = 1
            ORDER BY fetched_at DESC
            LIMIT 1
            """,
            (card_id,),
        ).fetchone()
        if snapshot is None:
            return None

        rows = connection.execute(
            """
            SELECT name, isin, symbol, country, sector, currency, security_type,
                   asset_class, weight_pct
            FROM holding_snapshot_rows
            WHERE snapshot_id = ?
            ORDER BY COALESCE(position, 999999), id
            """,
            (str(snapshot["id"]),),
        ).fetchall()

    return [dict(row) for row in rows]


def get_selected_snapshot_dates(card_id: str) -> dict[str, Any] | None:
    """Data di riferimento e di download dello snapshot holdings attivo."""
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT as_of, fetched_at
            FROM holding_snapshots
            WHERE card_id = ? AND is_selected = 1
            ORDER BY fetched_at DESC
            LIMIT 1
            """,
            (card_id,),
        ).fetchone()
    return dict(row) if row else None


def get_selected_snapshot_status(card_id: str) -> str | None:
    """Stato dello snapshot holdings attivo ('ok', 'partial', 'needs_review')."""
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT status
            FROM holding_snapshots
            WHERE card_id = ? AND is_selected = 1
            ORDER BY fetched_at DESC
            LIMIT 1
            """,
            (card_id,),
        ).fetchone()

    return str(row["status"]) if row else None


def get_selected_snapshot_age(card_id: str) -> dict[str, Any] | None:
    """Data e provenienza dello snapshot holdings attivo, senza le sue righe.

    Le righe di uno snapshot sono millecinquecento: per sapere solo *quanto e'
    vecchio* -- che e' cio' che serve a decidere se richiederlo e a dirlo in un
    avviso -- leggerle tutte sarebbe sproporzionato.
    """
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT as_of, fetched_at, source_type
            FROM holding_snapshots
            WHERE card_id = ? AND is_selected = 1
            ORDER BY fetched_at DESC
            LIMIT 1
            """,
            (card_id,),
        ).fetchone()

    return dict(row) if row else None


def get_selected_snapshot_exposures(card_id: str) -> dict[str, Any] | None:
    """Aggregati Morningstar dello snapshot attivo, se presenti.

    Restano nel raw metadata dello snapshot per non duplicare lo stesso payload
    in colonne o tabelle separate; qui vengono esposti come dato strutturato ai
    calcoli di portafoglio.
    """
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT raw_metadata_json
            FROM holding_snapshots
            WHERE card_id = ? AND is_selected = 1
            ORDER BY fetched_at DESC
            LIMIT 1
            """,
            (card_id,),
        ).fetchone()
    if row is None:
        return None
    try:
        metadata = json.loads(str(row["raw_metadata_json"] or "{}"))
    except json.JSONDecodeError:
        return None
    exposures = metadata.get("exposures") if isinstance(metadata, dict) else None
    return exposures if isinstance(exposures, dict) else None


def _fetch_positions(
    connection: sqlite3.Connection,
    portfolio_id: str,
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT
            pos.id,
            pos.card_id,
            pos.shares,
            pos.weight_pct,
            pos.enabled,
            pos.category_id,
            pos.relative_weight_pct,
            pos.absolute_weight_pct,
            pos.sort_order,
            c.name AS card_name,
            c.isin,
            c.morningstar_security_id,
            c.canonical_symbol,
            c.yahoo_symbol,
            c.price_provider,
            c.fixed_yield,
            -- Il listino serve a ricostruire il ticker Yahoo con il suo
            -- suffisso ('VWCE' + Borsa Italiana = 'VWCE.MI'): senza, chi legge
            -- cerca sotto una chiave diversa da quella sotto cui si e' scritto.
            -- Vedi price_routing.
            c.exchange,
            c.primary_identifier,
            c.primary_identifier_type,
            c.instrument_type,
            c.holdings_download_policy,
            c.sector,
            c.country,
            c.maturity_date,
            c.redemption_price,
            c.currency,
            c.status AS card_status,
            (
                SELECT s.id
                FROM holding_snapshots s
                WHERE s.card_id = c.id AND s.is_selected = 1
                ORDER BY s.fetched_at DESC
                LIMIT 1
            ) AS selected_snapshot_id
        FROM portfolio_positions pos
        JOIN instrument_cards c ON c.id = pos.card_id
        WHERE pos.portfolio_id = ?
        -- A parita' di istante decide il nome, non l'id: le posizioni create
        -- insieme (un portafoglio nato con tre righe, un import) condividono
        -- created_at, e l'id e' un UUID -- cioe' un ordine casuale, diverso a
        -- ogni database. Si vedeva nell'avanzamento dell'aggiornamento, che
        -- elenca le voci in quest'ordine.
        ORDER BY pos.sort_order, pos.created_at, c.name, pos.id
        """,
        (portfolio_id,),
    ).fetchall()
    positions = []
    for row in rows:
        position = dict(row)
        # SQLite non ha booleani: la colonna e' 0/1 e va tradotta qui, cosi' i
        # servizi a monte lavorano con un bool e non con un intero.
        position["enabled"] = bool(position.get("enabled", 1))
        positions.append(position)
    return positions


def _insert_position(
    connection: sqlite3.Connection,
    portfolio_id: str,
    position: dict[str, Any],
    now: str,
) -> str:
    position_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO portfolio_positions (
            id, portfolio_id, card_id, shares, weight_pct, enabled, created_at, category_id, relative_weight_pct, absolute_weight_pct, sort_order
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            position_id,
            portfolio_id,
            position.get("card_id"),
            position.get("shares"),
            position.get("weight_pct"),
            0 if position.get("enabled") is False else 1,
            now,
            position.get("category_id"),
            position.get("relative_weight_pct"),
            position.get("absolute_weight_pct"),
            position.get("sort_order", 0),
        ),
    )
    return position_id


def _portfolio_row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    payload["categories"] = json.loads(payload.pop("categories_json", "[]"))
    payload["position_count"] = int(payload.get("position_count") or 0)
    payload["enabled_position_count"] = int(payload.get("enabled_position_count") or 0)
    return payload
