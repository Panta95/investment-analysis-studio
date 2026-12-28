from __future__ import annotations

import json
import sqlite3
from typing import Any
from uuid import uuid4

from app.db.connection import get_connection, transaction
from app.db.timestamps import utc_now_iso
from app.services.acquisition_lock import card_lock
from app.services.errors import ConflictError, NotFoundError

# Convenzioni degli eseguiti e identità della serie: un refresh del provider
# passa dalla stessa protezione di una modifica manuale. Le correzioni con
# migrazione dello storico richiederanno un percorso esplicito e verificabile.
_ECONOMIC_IDENTITY_FIELDS = {
    "price_provider",
    "instrument_type",
    "currency",
    "quotation_mode",
    "primary_identifier",
    "primary_identifier_type",
    "isin",
    "canonical_symbol",
    "yahoo_symbol",
    "morningstar_security_id",
    "morningstar_performance_id",
    "morningstar_fund_id",
    "morningstar_universe",
    "morningstar_item_range",
    "exchange",
    "listing_market",
    "provider_source",
    "total_return",
}


def card_columns(connection: sqlite3.Connection, alias: str = "") -> str:
    """Le colonne della scheda senza raw_sources_json, pronte per una SELECT.

    Il JSON grezzo dei provider pesa centinaia di KB per scheda: le liste e le
    scansioni di tutte le schede non lo usano e non devono leggerlo. Le colonne
    si chiedono al database, cosi' una migrazione non va ricordata anche qui.
    """
    prefix = f"{alias}." if alias else ""
    return ", ".join(
        f"{prefix}{row[1]}"
        for row in connection.execute("PRAGMA table_info(instrument_cards)")
        if row[1] != "raw_sources_json"
    )


def economic_identity(card: dict[str, Any]) -> dict[str, Any]:
    """La stessa identita' protetta dagli eseguiti, per le dipendenze undo/redo."""
    return {
        field: card.get(field)
        for field in sorted(_ECONOMIC_IDENTITY_FIELDS)
        if field != "price_provider" or card.get(field) is not None
    }


CARD_COLUMNS = [
    "holdings_download_policy",
    "price_provider",
    "primary_identifier",
    "primary_identifier_type",
    "instrument_type",
    "canonical_symbol",
    "yahoo_symbol",
    "isin",
    "morningstar_security_id",
    "morningstar_performance_id",
    "morningstar_fund_id",
    "morningstar_master_portfolio_id",
    "morningstar_universe",
    "name",
    "issuer",
    "domicile",
    "currency",
    "exchange",
    "quote_type",
    "asset_class",
    "expense_ratio",
    "distribution_policy",
    "total_return",
    "description",
    "sector",
    "country",
    "maturity_date",
    "coupon_rate",
    "coupon_frequency",
    "issuer_type",
    "redemption_price",
    "issue_date",
    "issue_price",
    "fixed_yield",
    "min_lot",
    "day_count_convention",
    "quotation_mode",
    "bond_structure",
    "underlying",
    "certificate_type",
    "certificate_class",
    "capital_barrier_pct",
    "nominal_value",
    "strike",
    "autocallable",
    "first_trading_date",
    "last_trading_date",
    "listing_market",
    "provider_source",
    "morningstar_item_range",
    "status",
    "default_category",
]


def insert_instrument_card(
    card: dict[str, Any],
    links: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    card_id = str(uuid4())
    now = utc_now_iso()
    card = {
        **card,
        "instrument_type": card.get("instrument_type") or "etf",
        "holdings_download_policy": card.get("holdings_download_policy") or "enabled",
    }
    # Un certificato nasce nella sua categoria, se chi lo crea non ne sceglie un'altra.
    if card["instrument_type"] == "certificate" and not card.get("default_category"):
        card["default_category"] = "certificates"
    notes_json = _dump_json({"text": card.get("notes")} if card.get("notes") else {})
    raw_sources_json = _dump_json(card.get("raw_sources") or {})

    with get_connection() as connection:
        connection.execute(
            f"""
            INSERT INTO instrument_cards (
                id,
                created_at,
                updated_at,
                {", ".join(CARD_COLUMNS)},
                notes_json,
                raw_sources_json
            )
            VALUES (
                ?, ?, ?,
                {", ".join("?" for _ in CARD_COLUMNS)},
                ?, ?
            )
            """,
            (
                card_id,
                now,
                now,
                *[card.get(column) for column in CARD_COLUMNS],
                notes_json,
                raw_sources_json,
            ),
        )

        for link in links or []:
            _insert_link(connection, card_id, link, now)

    detail = get_instrument_card(card_id)
    if detail is None:  # pragma: no cover - defensive guard
        raise RuntimeError("Scheda strumento creata ma non riletta dal database.")
    return detail


def list_instrument_cards(
    query: str | None = None,
    issuer: str | None = None,
    status: str | None = None,
    instrument_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where, params = _list_filters(
        query=query,
        issuer=issuer,
        status=status,
        instrument_type=instrument_type,
    )
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""

    with get_connection() as connection:
        total_row = connection.execute(
            f"SELECT COUNT(*) AS total FROM instrument_cards c {where_sql}",
            params,
        ).fetchone()
        rows = connection.execute(
            f"""
            SELECT
                {card_columns(connection, "c")},
                (SELECT COUNT(*) FROM instrument_links l WHERE l.card_id = c.id) AS link_count,
                (
                    SELECT COUNT(*)
                    FROM holding_snapshots s
                    WHERE s.card_id = c.id
                ) AS snapshot_count,
                (
                    SELECT s.id
                    FROM holding_snapshots s
                    WHERE s.card_id = c.id AND s.is_selected = 1
                    ORDER BY s.fetched_at DESC
                    LIMIT 1
                ) AS selected_snapshot_id
            FROM instrument_cards c
            {where_sql}
            ORDER BY c.updated_at DESC, c.created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

    total = int(total_row["total"] if total_row else 0)
    return [_card_row_to_payload(row) for row in rows], total


def find_instrument_card_candidates(
    *,
    isin: str | None = None,
    morningstar_security_id: str | None = None,
    yahoo_symbol: str | None = None,
) -> list[dict[str, Any]]:
    """Schede che possono collidere con una nuova creazione.

    Nessun vincolo SQL viene aggiunto: eventuali duplicati storici devono
    restare leggibili. Il servizio usa queste righe sotto una transazione di
    scrittura, così controllo e inserimento sono atomici anche fra richieste
    concorrenti.
    """
    clauses: list[str] = []
    params: list[str] = []
    for column, value in (
        ("isin", isin),
        ("morningstar_security_id", morningstar_security_id),
        ("yahoo_symbol", yahoo_symbol),
    ):
        cleaned = str(value or "").strip()
        if not cleaned:
            continue
        clauses.append(f"UPPER(TRIM({column})) = UPPER(TRIM(?))")
        params.append(cleaned)
    if not clauses:
        return []

    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT c.*
            FROM instrument_cards c
            WHERE {" OR ".join(clauses)}
            ORDER BY c.created_at ASC, c.id ASC
            """,
            params,
        ).fetchall()
    return [_card_row_to_payload(row) for row in rows]


def require_instrument_card(card_id: str) -> dict[str, Any]:
    """Come get_instrument_card, ma l'assenza e' un 404 invece di None."""
    found = get_instrument_card(card_id)
    if found is None:
        raise NotFoundError("Scheda strumento non trovata.")
    return found


def get_instrument_card(card_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT
                c.*,
                (SELECT COUNT(*) FROM instrument_links l WHERE l.card_id = c.id) AS link_count,
                (
                    SELECT COUNT(*)
                    FROM holding_snapshots s
                    WHERE s.card_id = c.id
                ) AS snapshot_count,
                (
                    SELECT s.id
                    FROM holding_snapshots s
                    WHERE s.card_id = c.id AND s.is_selected = 1
                    ORDER BY s.fetched_at DESC
                    LIMIT 1
                ) AS selected_snapshot_id
            FROM instrument_cards c
            WHERE c.id = ?
            """,
            (card_id,),
        ).fetchone()
        if row is None:
            return None

        links = connection.execute(
            """
            SELECT *
            FROM instrument_links
            WHERE card_id = ?
            ORDER BY is_preferred DESC, created_at DESC
            """,
            (card_id,),
        ).fetchall()
        holdings_sources = connection.execute(
            """
            SELECT *
            FROM instrument_holdings_sources
            WHERE card_id = ?
            ORDER BY created_at DESC
            """,
            (card_id,),
        ).fetchall()
        snapshots = connection.execute(
            """
            SELECT
                s.*,
                (
                    SELECT COUNT(*)
                    FROM holding_snapshot_rows r
                    WHERE r.snapshot_id = s.id
                ) AS actual_rows_count
            FROM holding_snapshots s
            WHERE s.card_id = ?
            ORDER BY s.is_selected DESC, s.fetched_at DESC
            """,
            (card_id,),
        ).fetchall()

    payload = _card_row_to_payload(row)
    payload["links"] = [_link_row_to_payload(item) for item in links]
    payload["holdings_sources"] = [
        _holdings_source_row_to_payload(item) for item in holdings_sources
    ]
    payload["holding_snapshots"] = [
        _snapshot_row_to_payload(item) for item in snapshots
    ]
    payload["selected_snapshot"] = next(
        (item for item in payload["holding_snapshots"] if item.get("is_selected")),
        None,
    )
    return payload


def update_instrument_card(
    card_id: str,
    updates: dict[str, Any],
    fields_set: set[str],
    *,
    updated_by: str | None = None,
) -> dict[str, Any] | None:
    if "holdings_download_policy" in fields_set:
        # Only the policy needs serialization with downloads. Other writes keep
        # their existing transaction/lock order (including listing replacement).
        with card_lock(card_id):
            return _update_instrument_card(
                card_id, updates, fields_set, updated_by=updated_by
            )
    return _update_instrument_card(card_id, updates, fields_set, updated_by=updated_by)


def _update_instrument_card(
    card_id: str,
    updates: dict[str, Any],
    fields_set: set[str],
    *,
    updated_by: str | None = None,
) -> dict[str, Any] | None:
    now = utc_now_iso()
    assignments: list[str] = []
    values: list[Any] = []

    for column in CARD_COLUMNS:
        if column in fields_set:
            assignments.append(f"{column} = ?")
            values.append(updates.get(column))

    if "notes" in fields_set:
        assignments.append("notes_json = ?")
        values.append(
            _dump_json({"text": updates.get("notes")} if updates.get("notes") else {})
        )

    if "raw_sources" in fields_set:
        assignments.append("raw_sources_json = ?")
        values.append(_dump_json(updates.get("raw_sources") or {}))

    with transaction() as connection:
        current = connection.execute(
            "SELECT * FROM instrument_cards WHERE id = ?",
            (card_id,),
        ).fetchone()
        if current is None:
            return None

        changed = sorted(
            field
            for field in fields_set & _ECONOMIC_IDENTITY_FIELDS
            if updates.get(field) != current[field]
        )
        if (
            changed
            and connection.execute(
                "SELECT 1 FROM portfolio_transactions WHERE card_id = ? LIMIT 1",
                (card_id,),
            ).fetchone()
        ):
            raise ConflictError(
                "La scheda ha operazioni registrate: non è possibile modificare "
                "con una modifica ordinaria la valuta, il tipo, le convenzioni "
                "economiche o il listing. Campi in conflitto: " + ", ".join(changed),
                code="card_has_transactions",
                context={"card_id": card_id, "fields": changed},
            )

        # Solo le colonne cambiate, senza payload grezzi del provider o note
        # private. Il registro e l'UPDATE condividono commit e rollback.
        audit_before = {}
        audit_after = {}
        for field in fields_set & set(CARD_COLUMNS):
            if current[field] != updates.get(field):
                audit_before[field] = current[field]
                audit_after[field] = updates.get(field)
        if "notes" in fields_set:
            previous_note = json.loads(current["notes_json"] or "{}").get("text")
            next_note = updates.get("notes") or None
            if previous_note != next_note:
                audit_before["notes"] = previous_note
                audit_after["notes"] = next_note
        if audit_before:
            connection.execute(
                "INSERT INTO card_change_log (card_id, actor_id, changed_at, before_json, after_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    card_id,
                    updated_by,
                    now,
                    _dump_json(audit_before),
                    _dump_json(audit_after),
                ),
            )

        if assignments:
            connection.execute(
                f"""
                UPDATE instrument_cards
                SET {", ".join(assignments)}, updated_at = ?
                WHERE id = ?
                """,
                [*values, now, card_id],
            )
        elif "links" in fields_set:
            connection.execute(
                "UPDATE instrument_cards SET updated_at = ? WHERE id = ?",
                (now, card_id),
            )

        if "links" in fields_set and updates.get("links") is not None:
            connection.execute(
                "DELETE FROM instrument_links WHERE card_id = ?", (card_id,)
            )
            for link in updates.get("links") or []:
                _insert_link(connection, card_id, link, now)

    return get_instrument_card(card_id)


def delete_instrument_card(card_id: str) -> bool:
    # Link, fonti, snapshot (con le loro righe) e posizioni di portafoglio
    # vengono rimossi dalle foreign key ON DELETE CASCADE.
    with get_connection() as connection:
        # Chi usava questa scheda come benchmark perde il confronto, non il
        # portafoglio. Lo schema lo prevede gia' (ON DELETE SET NULL), ma i
        # database creati prima di quel vincolo non ce l'hanno: qui vale per tutti.
        connection.execute(
            "UPDATE portfolios SET benchmark_card_id = NULL WHERE benchmark_card_id = ?",
            (card_id,),
        )
        cursor = connection.execute(
            "DELETE FROM instrument_cards WHERE id = ?", (card_id,)
        )
    return cursor.rowcount > 0


def insert_holding_snapshot(
    card_id: str,
    snapshot: dict[str, Any],
    rows: list[dict[str, Any]],
    set_as_selected: bool = False,
) -> dict[str, Any] | None:
    snapshot_id = str(uuid4())
    fetched_at = snapshot.get("fetched_at") or utc_now_iso()

    with get_connection() as connection:
        exists = connection.execute(
            "SELECT id FROM instrument_cards WHERE id = ?",
            (card_id,),
        ).fetchone()
        if exists is None:
            return None

        if set_as_selected:
            connection.execute(
                """
                UPDATE holding_snapshots
                SET is_selected = 0
                WHERE card_id = ?
                """,
                (card_id,),
            )

        connection.execute(
            """
            INSERT INTO holding_snapshots (
                id,
                card_id,
                content_hash,
                source_type,
                provider,
                source_url,
                source_label,
                as_of,
                fetched_at,
                rows_count,
                weight_sum,
                currency,
                status,
                is_selected,
                diagnostics_json,
                raw_metadata_json,
                notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_id,
                card_id,
                snapshot.get("content_hash"),
                snapshot.get("source_type"),
                snapshot.get("provider"),
                snapshot.get("source_url"),
                snapshot.get("source_label"),
                snapshot.get("as_of"),
                fetched_at,
                int(snapshot.get("rows_count") or len(rows)),
                snapshot.get("weight_sum"),
                snapshot.get("currency"),
                snapshot.get("status") or "needs_review",
                1 if set_as_selected else 0,
                _dump_json(snapshot.get("diagnostics") or {}),
                _dump_json(snapshot.get("raw_metadata") or {}),
                snapshot.get("notes"),
            ),
        )

        # Una composizione ha migliaia di righe: un solo executemany invece di
        # migliaia di execute.
        connection.executemany(
            _INSERT_SNAPSHOT_ROW,
            [
                _snapshot_row_values(snapshot_id, row, index)
                for index, row in enumerate(rows, start=1)
            ],
        )

        _insert_holdings_source(connection, card_id, snapshot, snapshot_id, fetched_at)
        connection.execute(
            "UPDATE instrument_cards SET updated_at = ? WHERE id = ?",
            (fetched_at, card_id),
        )

    return get_holding_snapshot(card_id, snapshot_id)


def list_holding_snapshots(card_id: str) -> list[dict[str, Any]] | None:
    with get_connection() as connection:
        exists = connection.execute(
            "SELECT id FROM instrument_cards WHERE id = ?",
            (card_id,),
        ).fetchone()
        if exists is None:
            return None

        rows = connection.execute(
            """
            SELECT
                s.*,
                (
                    SELECT COUNT(*)
                    FROM holding_snapshot_rows r
                    WHERE r.snapshot_id = s.id
                ) AS actual_rows_count
            FROM holding_snapshots s
            WHERE s.card_id = ?
            ORDER BY s.is_selected DESC, s.fetched_at DESC
            """,
            (card_id,),
        ).fetchall()

    return [_snapshot_row_to_payload(row) for row in rows]


def get_holding_snapshot(card_id: str, snapshot_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        snapshot_row = connection.execute(
            """
            SELECT
                s.*,
                (
                    SELECT COUNT(*)
                    FROM holding_snapshot_rows r
                    WHERE r.snapshot_id = s.id
                ) AS actual_rows_count
            FROM holding_snapshots s
            WHERE s.id = ? AND s.card_id = ?
            """,
            (snapshot_id, card_id),
        ).fetchone()
        if snapshot_row is None:
            return None

        row_records = connection.execute(
            """
            SELECT *
            FROM holding_snapshot_rows
            WHERE snapshot_id = ?
            ORDER BY COALESCE(position, 999999), id
            """,
            (snapshot_id,),
        ).fetchall()

    payload = _snapshot_row_to_payload(snapshot_row)
    payload["rows"] = [_snapshot_detail_row_to_payload(row) for row in row_records]
    return payload


def find_snapshot_by_content_hash(card_id: str, content_hash: str) -> str | None:
    """L'id di uno snapshot con la stessa identica composizione, se c'e' gia'.

    Serve a non salvare due volte lo stesso sottostante: un ETF aggiornato due volte
    nello stesso giorno restituisce le stesse 1.500 righe, e conservarle in doppia copia
    occupa spazio senza rispondere a nessuna domanda in piu'.
    """
    if not content_hash:
        return None
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT id
            FROM holding_snapshots
            WHERE card_id = ? AND content_hash = ?
            ORDER BY fetched_at DESC
            LIMIT 1
            """,
            (card_id, content_hash),
        ).fetchone()
    return str(row["id"]) if row else None


def select_holding_snapshot(card_id: str, snapshot_id: str) -> dict[str, Any] | None:
    now = utc_now_iso()
    with get_connection() as connection:
        exists = connection.execute(
            """
            SELECT id
            FROM holding_snapshots
            WHERE id = ? AND card_id = ?
            """,
            (snapshot_id, card_id),
        ).fetchone()
        if exists is None:
            return None

        connection.execute(
            """
            UPDATE holding_snapshots
            SET is_selected = 0
            WHERE card_id = ?
            """,
            (card_id,),
        )
        connection.execute(
            """
            UPDATE holding_snapshots
            SET is_selected = 1
            WHERE id = ? AND card_id = ?
            """,
            (snapshot_id, card_id),
        )
        connection.execute(
            "UPDATE instrument_cards SET updated_at = ? WHERE id = ?",
            (now, card_id),
        )

    return get_holding_snapshot(card_id, snapshot_id)


def list_card_currencies() -> list[str]:
    """Le divise per cui serve un tasso di cambio.

    Le schede attive, piu' quelle **ancora possedute** anche se archiviate. Archiviare
    una scheda in dollari che si detiene ancora spegneva l'aggiornamento del tasso
    USD/EUR, e senza il tasso quella posizione perde il controvalore: archiviare, che
    dovrebbe essere un gesto innocuo, cancellava un pezzo di patrimonio.
    """
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT DISTINCT currency
            FROM instrument_cards
            WHERE currency IS NOT NULL AND currency <> ''
              AND (
                status <> 'archived'
                OR id IN (SELECT DISTINCT card_id FROM portfolio_transactions)
              )
            """
        ).fetchall()
    return [str(row["currency"]) for row in rows]


def get_security_id_for_isin(isin: str) -> str | None:
    """Il securityID Morningstar della scheda che rappresenta questo ISIN.

    Un ISIN puo' avere piu' schede (lo stesso ETF su listing e valute diverse):
    in quel caso l'ISIN da solo non basta a scegliere, e si prende la scheda piu'
    recente in modo deterministico. Chi vuole essere preciso indica direttamente
    il securityID, che e' quello che fa ora il frontend.
    """
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT morningstar_security_id
            FROM instrument_cards
            WHERE UPPER(TRIM(isin)) = UPPER(TRIM(?))
              AND morningstar_security_id IS NOT NULL
              AND TRIM(morningstar_security_id) <> ''
            ORDER BY status <> 'archived' DESC, updated_at DESC, id
            LIMIT 1
            """,
            (isin,),
        ).fetchone()

    return str(row["morningstar_security_id"]) if row else None


_ASSET_ALLOCATION_FIELDS = ("equity", "bond", "cash", "other", "not_classified")


def upsert_asset_allocation(card_id: str, allocation: dict[str, Any]) -> None:
    """Salva la ripartizione per classe di attivo dichiarata per la scheda."""
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO instrument_asset_allocation (
                card_id, as_of, source, equity, bond, cash, other,
                not_classified, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(card_id) DO UPDATE SET
                as_of = excluded.as_of,
                source = excluded.source,
                equity = excluded.equity,
                bond = excluded.bond,
                cash = excluded.cash,
                other = excluded.other,
                not_classified = excluded.not_classified,
                fetched_at = excluded.fetched_at
            """,
            (
                card_id,
                allocation.get("as_of"),
                str(allocation.get("source") or "morningstar"),
                *(allocation.get(field) for field in _ASSET_ALLOCATION_FIELDS),
                utc_now_iso(),
            ),
        )


def get_asset_allocation(card_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT card_id, as_of, source, equity, bond, cash, other,
                   not_classified, fetched_at
            FROM instrument_asset_allocation
            WHERE card_id = ?
            """,
            (card_id,),
        ).fetchone()

    return dict(row) if row else None


EXPOSURE_OVERRIDE_FIELDS = ("equity", "bond", "cash", "gold", "commodity", "other")


def upsert_exposure_override(
    card_id: str,
    shares: dict[str, float],
    notes: str | None,
    updated_by: str | None,
) -> None:
    """Salva la ripartizione scritta a mano: vince su quella del fornitore."""
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO instrument_exposure_overrides (
                card_id, equity, bond, cash, gold, commodity, other,
                notes, updated_by, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(card_id) DO UPDATE SET
                equity = excluded.equity,
                bond = excluded.bond,
                cash = excluded.cash,
                gold = excluded.gold,
                commodity = excluded.commodity,
                other = excluded.other,
                notes = excluded.notes,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (
                card_id,
                *(float(shares.get(field) or 0) for field in EXPOSURE_OVERRIDE_FIELDS),
                notes,
                updated_by,
                utc_now_iso(),
            ),
        )


def get_exposure_override(card_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT card_id, equity, bond, cash, gold, commodity, other,
                   notes, updated_by, updated_at
            FROM instrument_exposure_overrides
            WHERE card_id = ?
            """,
            (card_id,),
        ).fetchone()

    return dict(row) if row else None


def delete_exposure_override(card_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM instrument_exposure_overrides WHERE card_id = ?",
            (card_id,),
        )
    return cursor.rowcount > 0


def _insert_link(
    connection: sqlite3.Connection,
    card_id: str,
    link: dict[str, Any],
    now: str,
) -> str:
    link_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO instrument_links (
            id,
            card_id,
            link_type,
            label,
            url,
            format,
            issuer,
            is_preferred,
            last_checked_at,
            last_status,
            notes,
            created_at,
            updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            link_id,
            card_id,
            link.get("link_type") or "manual",
            link.get("label"),
            link.get("url"),
            link.get("format") or "unknown",
            link.get("issuer"),
            1 if link.get("is_preferred") else 0,
            link.get("last_checked_at"),
            link.get("last_status"),
            link.get("notes"),
            now,
            now,
        ),
    )
    return link_id


def _insert_holdings_source(
    connection: sqlite3.Connection,
    card_id: str,
    snapshot: dict[str, Any],
    snapshot_id: str,
    created_at: str,
) -> str:
    source_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO instrument_holdings_sources (
            id,
            card_id,
            source_type,
            provider,
            download_url,
            as_of,
            rows,
            weight_sum,
            normalized_columns_json,
            diagnostics_json,
            snapshot_key,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            source_id,
            card_id,
            snapshot.get("source_type"),
            snapshot.get("provider"),
            snapshot.get("source_url"),
            snapshot.get("as_of"),
            snapshot.get("rows_count"),
            snapshot.get("weight_sum"),
            _dump_json(snapshot.get("normalized_columns") or []),
            _dump_json(snapshot.get("diagnostics") or {}),
            snapshot_id,
            created_at,
        ),
    )
    return source_id


_INSERT_SNAPSHOT_ROW = """
    INSERT INTO holding_snapshot_rows (
        id,
        snapshot_id,
        position,
        symbol,
        name,
        isin,
        cusip,
        sedol,
        country,
        sector,
        currency,
        security_type,
        asset_class,
        weight_pct,
        shares,
        market_value,
        raw_json
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def _snapshot_row_values(
    snapshot_id: str,
    row: dict[str, Any],
    fallback_position: int,
) -> tuple[Any, ...]:
    return (
        str(uuid4()),
        snapshot_id,
        row.get("position") or fallback_position,
        row.get("symbol"),
        row.get("name"),
        row.get("isin"),
        row.get("cusip"),
        row.get("sedol"),
        row.get("country"),
        row.get("sector"),
        row.get("currency"),
        row.get("security_type"),
        row.get("asset_class"),
        row.get("weight_pct"),
        row.get("shares"),
        row.get("market_value"),
        _dump_json(row.get("raw") or {}),
    )


def _list_filters(
    query: str | None,
    issuer: str | None,
    status: str | None,
    instrument_type: str | None = None,
) -> tuple[list[str], list[Any]]:
    where: list[str] = []
    params: list[Any] = []

    if query:
        token = f"%{query.strip()}%"
        where.append(
            """
            (
                c.name LIKE ?
                OR c.isin LIKE ?
                OR c.canonical_symbol LIKE ?
                OR c.yahoo_symbol LIKE ?
                OR c.issuer LIKE ?
            )
            """
        )
        params.extend([token, token, token, token, token])

    if issuer:
        where.append("c.issuer LIKE ?")
        params.append(f"%{issuer.strip()}%")

    if status:
        where.append("c.status = ?")
        params.append(status)

    if instrument_type:
        where.append("c.instrument_type = ?")
        params.append(instrument_type)

    return where, params


def _card_row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    notes = _load_json(str(payload.pop("notes_json") or "{}"))
    payload["notes"] = notes.get("text") if isinstance(notes, dict) else None
    if "raw_sources_json" in payload:
        raw_sources = _load_json(str(payload.pop("raw_sources_json") or "{}"))
        payload["raw_sources"] = raw_sources if isinstance(raw_sources, dict) else {}
    payload["link_count"] = int(payload.get("link_count") or 0)
    payload["snapshot_count"] = int(payload.get("snapshot_count") or 0)
    payload["instrument_type"] = payload.get("instrument_type") or "etf"
    # SQLite i booleani li conserva come 0/1: senza questa riconversione un
    # 'autocallable' falso tornerebbe come 0, che in JSON e' un numero.
    for flag in ("total_return", "autocallable"):
        value = payload.get(flag)
        payload[flag] = None if value is None else bool(value)
    return payload


def _link_row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    payload["is_preferred"] = bool(payload.get("is_preferred"))
    payload.pop("created_at", None)
    payload.pop("updated_at", None)
    return payload


def _holdings_source_row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    payload["normalized_columns"] = _load_json(
        str(payload.pop("normalized_columns_json") or "[]")
    )
    payload["diagnostics"] = _load_json(str(payload.pop("diagnostics_json") or "{}"))
    return payload


def _snapshot_row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    actual_rows_count = payload.pop("actual_rows_count", None)
    if actual_rows_count is not None:
        payload["rows_count"] = int(actual_rows_count)
    payload["is_selected"] = bool(payload.get("is_selected"))
    payload["diagnostics"] = _load_json(str(payload.pop("diagnostics_json") or "{}"))
    payload["raw_metadata"] = _load_json(str(payload.pop("raw_metadata_json") or "{}"))
    exposures = (
        payload["raw_metadata"].get("exposures")
        if isinstance(payload["raw_metadata"], dict)
        else None
    )
    payload["exposures"] = exposures if isinstance(exposures, dict) else None
    return payload


def _snapshot_detail_row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    payload["raw"] = _load_json(str(payload.pop("raw_json") or "{}"))
    return payload


def _dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _load_json(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return {}
