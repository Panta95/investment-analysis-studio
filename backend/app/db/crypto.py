"""SQL della sezione Cripto: anagrafica condivisa, venue e saldi personali.

Le quantita' restano testo decimale fino al servizio, che le legge come Decimal.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from uuid import uuid4

from app.db.connection import get_connection, transaction
from app.db.timestamps import utc_now_iso

# ---------------------------------------------------------------- anagrafica

_ASSET_COLUMNS = {
    "symbol",
    "name",
    "kind",
    "coingecko_id",
    "fiat_currency",
    "price_provider",
    "price_symbol",
    "anchor",
    "emt_euro",
    "reference_coingecko_id",
    "check_reviewed_through",
    "contracts_checked_at",
    "swap_relevant_from",
    "underlying_asset_id",
}


def _asset(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    payload = dict(row)
    payload["emt_euro"] = bool(payload.get("emt_euro"))
    payload["has_logo"] = bool(payload.get("has_logo"))
    return payload


_ASSET_SELECT = """
    SELECT a.*, EXISTS(SELECT 1 FROM crypto_asset_logos l WHERE l.asset_id = a.id)
           AS has_logo
    FROM crypto_assets a
"""


def list_assets() -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            f"{_ASSET_SELECT} ORDER BY a.symbol COLLATE NOCASE, a.name"
        ).fetchall()
    return [asset for row in rows if (asset := _asset(row)) is not None]


def get_asset(asset_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            f"{_ASSET_SELECT} WHERE a.id = ?", (asset_id,)
        ).fetchone()
    return _asset(row)


def find_asset(
    *, coingecko_id: str | None = None, fiat_currency: str | None = None
) -> dict[str, Any] | None:
    with get_connection() as connection:
        if coingecko_id is not None:
            row = connection.execute(
                f"{_ASSET_SELECT} WHERE a.coingecko_id = ?", (coingecko_id,)
            ).fetchone()
        else:
            row = connection.execute(
                f"{_ASSET_SELECT} WHERE a.kind = 'fiat' AND a.fiat_currency = ?",
                (fiat_currency,),
            ).fetchone()
    return _asset(row)


def insert_asset(fields: dict[str, Any], added_by: str | None) -> dict[str, Any]:
    unknown = set(fields) - _ASSET_COLUMNS
    if unknown:
        raise ValueError(f"Colonne non ammesse: {sorted(unknown)}")
    asset_id = str(uuid4())
    now = utc_now_iso()
    columns = ["id", *fields, "added_by", "created_at", "updated_at"]
    values = [asset_id, *_sql_values(fields), added_by, now, now]
    with get_connection() as connection:
        connection.execute(
            f"INSERT INTO crypto_assets ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            values,
        )
    asset = get_asset(asset_id)
    if asset is None:  # pragma: no cover - difesa
        raise RuntimeError("Asset creato ma non riletto.")
    return asset


def update_asset(asset_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
    unknown = set(fields) - _ASSET_COLUMNS
    if unknown:
        raise ValueError(f"Colonne non ammesse: {sorted(unknown)}")
    if fields:
        assignments = ", ".join(f"{column} = ?" for column in fields)
        with get_connection() as connection:
            connection.execute(
                f"UPDATE crypto_assets SET {assignments}, updated_at = ? WHERE id = ?",
                [*_sql_values(fields), utc_now_iso(), asset_id],
            )
    return get_asset(asset_id)


def delete_asset(asset_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM crypto_assets WHERE id = ?", (asset_id,)
        )
    return cursor.rowcount > 0


def asset_in_use(asset_id: str) -> bool:
    """Un saldo, un'operazione o uno strato di qualcuno lo nomina, anche passato:
    l'anagrafica e' condivisa."""
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT 1 FROM crypto_balances WHERE asset_id = :asset
            UNION ALL SELECT 1 FROM crypto_operation_legs WHERE asset_id = :asset
            UNION ALL SELECT 1 FROM crypto_tax_opening_lots WHERE asset_id = :asset
            LIMIT 1
            """,
            {"asset": asset_id},
        ).fetchone()
    return row is not None


def save_logo(asset_id: str, content_type: str, data: bytes) -> None:
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO crypto_asset_logos (asset_id, content_type, data, fetched_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET content_type = excluded.content_type,
                data = excluded.data, fetched_at = excluded.fetched_at
            """,
            (asset_id, content_type, data, utc_now_iso()),
        )


def get_logo(asset_id: str) -> tuple[str, bytes] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT content_type, data FROM crypto_asset_logos WHERE asset_id = ?",
            (asset_id,),
        ).fetchone()
    return (str(row[0]), bytes(row[1])) if row else None


# ---------------------------------------------------------------- venue

_VENUE_COLUMNS = {
    "name",
    "kind",
    "custody",
    "exchange",
    "stamp_duty_paid",
    "note",
    "archived",
    "tax_container",
}


def _venue(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    payload = dict(row)
    payload["archived"] = bool(payload.get("archived"))
    payload["stamp_duty_paid"] = bool(payload.get("stamp_duty_paid"))
    return payload


def _with_history(
    connection: sqlite3.Connection, venues: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Ogni venue con i suoi cambi di contenitore, dal piu' vecchio."""
    ids = [venue["id"] for venue in venues]
    history: dict[str, list[dict[str, Any]]] = {vid: [] for vid in ids}
    if ids:
        marks = ",".join("?" * len(ids))
        for row in connection.execute(
            "SELECT venue_id, from_year, container FROM crypto_venue_containers"
            f" WHERE venue_id IN ({marks}) ORDER BY from_year",
            ids,
        ):
            history[row["venue_id"]].append(
                {"from_year": int(row["from_year"]), "container": row["container"]}
            )
    for venue in venues:
        venue["container_history"] = history.get(venue["id"], [])
    return venues


def list_venues(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM crypto_venues WHERE user_id = ?"
            " ORDER BY archived, name COLLATE NOCASE, created_at",
            (user_id,),
        ).fetchall()
        venues = [venue for row in rows if (venue := _venue(row)) is not None]
        return _with_history(connection, venues)


def get_venue(user_id: str, venue_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM crypto_venues WHERE id = ? AND user_id = ?",
            (venue_id, user_id),
        ).fetchone()
        venue = _venue(row)
        return _with_history(connection, [venue])[0] if venue else None


def set_container_change(venue_id: str, from_year: int, container: str | None) -> None:
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO crypto_venue_containers (venue_id, from_year, container, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(venue_id, from_year) DO UPDATE SET container = excluded.container
            """,
            (venue_id, from_year, container, utc_now_iso()),
        )


def delete_container_change(venue_id: str, from_year: int) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM crypto_venue_containers WHERE venue_id = ? AND from_year = ?",
            (venue_id, from_year),
        )
    return cursor.rowcount > 0


def insert_venue(user_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    unknown = set(fields) - _VENUE_COLUMNS
    if unknown:
        raise ValueError(f"Colonne non ammesse: {sorted(unknown)}")
    venue_id = str(uuid4())
    now = utc_now_iso()
    columns = ["id", "user_id", *fields, "created_at", "updated_at"]
    values = [venue_id, user_id, *_sql_values(fields), now, now]
    with get_connection() as connection:
        connection.execute(
            f"INSERT INTO crypto_venues ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            values,
        )
    venue = get_venue(user_id, venue_id)
    if venue is None:  # pragma: no cover - difesa
        raise RuntimeError("Venue creata ma non riletta.")
    return venue


def update_venue(
    user_id: str, venue_id: str, fields: dict[str, Any]
) -> dict[str, Any] | None:
    unknown = set(fields) - _VENUE_COLUMNS
    if unknown:
        raise ValueError(f"Colonne non ammesse: {sorted(unknown)}")
    if fields:
        assignments = ", ".join(f"{column} = ?" for column in fields)
        with get_connection() as connection:
            connection.execute(
                f"UPDATE crypto_venues SET {assignments}, updated_at = ?"
                " WHERE id = ? AND user_id = ?",
                [*_sql_values(fields), utc_now_iso(), venue_id, user_id],
            )
    return get_venue(user_id, venue_id)


def delete_venue(user_id: str, venue_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM crypto_venues WHERE id = ? AND user_id = ?",
            (venue_id, user_id),
        )
    return cursor.rowcount > 0


# ---------------------------------------------------------------- saldi


def latest_balances(user_id: str) -> list[dict[str, Any]]:
    """L'ultima fotografia di ogni (venue, indirizzo, rete, asset, comparto).

    Una quantita' a zero resta nel risultato: dice che quel saldo c'era e non
    c'e' piu', e il servizio la toglie dalla vista. Le righe di un token non
    riconosciuto hanno `raw_key` (il contratto) al posto di `asset_id`.
    """
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT b.* FROM crypto_balances b
            WHERE b.user_id = ? AND b.snapshot_day = (
                SELECT MAX(x.snapshot_day) FROM crypto_balances x
                WHERE x.venue_id = b.venue_id
                  AND COALESCE(x.address_id, '') = COALESCE(b.address_id, '')
                  AND COALESCE(x.network, '') = COALESCE(b.network, '')
                  AND COALESCE(x.asset_id, x.raw_key) = COALESCE(b.asset_id, b.raw_key)
                  AND x.compartment = b.compartment
            )
            ORDER BY b.venue_id, b.address_id, b.network, b.asset_id, b.compartment
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def balance_history(user_id: str) -> list[dict[str, Any]]:
    """Tutte le fotografie riconosciute dell'utente, dalla piu' vecchia.

    Servono all'andamento: ogni giorno vale l'ultima fotografia di ogni saldo.
    Le righe dei token non riconosciuti (solo `raw_key`) non hanno valore e
    restano fuori.
    """
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT venue_id, address_id, network, asset_id, compartment, quantity,
                   snapshot_day, observed_at
            FROM crypto_balances
            WHERE user_id = ? AND asset_id IS NOT NULL
            ORDER BY snapshot_day
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def write_balances(
    user_id: str,
    venue_id: str,
    rows: list[dict[str, Any]],
    *,
    source: str,
    snapshot_day: str,
    observed_at: str,
    address_id: str | None = None,
    network: str | None = None,
    block: str | None = None,
) -> None:
    """Scrive la fotografia di un giorno: sostituisce quella dello stesso giorno.

    `rows` sono (asset_id o raw_key, compartment, quantity) gia' validati; chi
    chiama passa anche gli zeri dei saldi spariti. Indirizzo e rete dicono di
    quale lettura e' la fotografia; le venue manuali non li hanno.
    """
    with transaction() as connection:
        for row in rows:
            asset_id, raw_key = row.get("asset_id"), row.get("raw_key")
            connection.execute(
                """
                DELETE FROM crypto_balances
                WHERE venue_id = ? AND COALESCE(address_id, '') = COALESCE(?, '')
                  AND COALESCE(network, '') = COALESCE(?, '')
                  AND COALESCE(asset_id, raw_key) = ? AND compartment = ?
                  AND snapshot_day = ?
                """,
                (
                    venue_id,
                    address_id,
                    network,
                    asset_id or raw_key,
                    row["compartment"],
                    snapshot_day,
                ),
            )
            connection.execute(
                """
                INSERT INTO crypto_balances (
                    user_id, venue_id, address_id, network, asset_id, raw_key,
                    compartment, quantity, source, snapshot_day, observed_at, block
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    venue_id,
                    address_id,
                    network,
                    asset_id,
                    None if asset_id else raw_key,
                    row["compartment"],
                    row["quantity"],
                    source,
                    snapshot_day,
                    observed_at,
                    block,
                ),
            )


# ---------------------------------------------------------------- indirizzi

_ADDRESS_COLUMNS = {"family", "value", "account_type", "networks", "label"}


def _address(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    payload = dict(row)
    networks = payload.get("networks")
    payload["networks"] = networks.split(",") if networks else []
    return payload


def list_addresses(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM crypto_addresses WHERE user_id = ? ORDER BY created_at, id",
            (user_id,),
        ).fetchall()
    return [address for row in rows if (address := _address(row)) is not None]


def get_address(user_id: str, address_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM crypto_addresses WHERE id = ? AND user_id = ?",
            (address_id, user_id),
        ).fetchone()
    return _address(row)


def insert_address(
    user_id: str, venue_id: str, fields: dict[str, Any]
) -> dict[str, Any]:
    unknown = set(fields) - _ADDRESS_COLUMNS
    if unknown:
        raise ValueError(f"Colonne non ammesse: {sorted(unknown)}")
    address_id = str(uuid4())
    now = utc_now_iso()
    values = _address_values(fields)
    columns = ["id", "user_id", "venue_id", *values, "created_at", "updated_at"]
    with get_connection() as connection:
        connection.execute(
            f"INSERT INTO crypto_addresses ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            [address_id, user_id, venue_id, *values.values(), now, now],
        )
    address = get_address(user_id, address_id)
    if address is None:  # pragma: no cover - difesa
        raise RuntimeError("Indirizzo creato ma non riletto.")
    return address


def update_address(
    user_id: str, address_id: str, fields: dict[str, Any]
) -> dict[str, Any] | None:
    unknown = set(fields) - _ADDRESS_COLUMNS
    if unknown:
        raise ValueError(f"Colonne non ammesse: {sorted(unknown)}")
    values = _address_values(fields)
    if values:
        assignments = ", ".join(f"{column} = ?" for column in values)
        with get_connection() as connection:
            connection.execute(
                f"UPDATE crypto_addresses SET {assignments}, updated_at = ?"
                " WHERE id = ? AND user_id = ?",
                [*values.values(), utc_now_iso(), address_id, user_id],
            )
    return get_address(user_id, address_id)


def delete_address(user_id: str, address_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM crypto_addresses WHERE id = ? AND user_id = ?",
            (address_id, user_id),
        )
    return cursor.rowcount > 0


def _address_values(fields: dict[str, Any]) -> dict[str, Any]:
    values = dict(fields)
    if isinstance(values.get("networks"), list | tuple):
        values["networks"] = ",".join(values["networks"])
    return values


# ---------------------------------------------------------------- letture


def save_read(
    address_id: str,
    network: str,
    *,
    ok: bool,
    provider: str | None,
    block: str | None = None,
    error_code: str | None = None,
    message: str | None = None,
    detail: Any = None,
) -> None:
    """L'esito dell'ultima lettura; quella riuscita prima resta in `ok_at`."""
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO crypto_reads (
                address_id, network, status, provider, block, attempted_at, ok_at,
                error_code, message, detail
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(address_id, network) DO UPDATE SET
                status = excluded.status,
                provider = excluded.provider,
                block = COALESCE(excluded.block, crypto_reads.block),
                attempted_at = excluded.attempted_at,
                ok_at = COALESCE(excluded.ok_at, crypto_reads.ok_at),
                error_code = excluded.error_code,
                message = excluded.message,
                detail = COALESCE(excluded.detail, crypto_reads.detail)
            """,
            (
                address_id,
                network,
                "ok" if ok else "error",
                provider,
                block,
                now,
                now if ok else None,
                error_code,
                message,
                json.dumps(detail) if detail is not None else None,
            ),
        )


def list_reads(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT r.* FROM crypto_reads r
            JOIN crypto_addresses a ON a.id = r.address_id
            WHERE a.user_id = ?
            ORDER BY a.created_at, r.network
            """,
            (user_id,),
        ).fetchall()
    reads = []
    for row in rows:
        payload = dict(row)
        payload["detail"] = json.loads(payload["detail"]) if payload["detail"] else None
        reads.append(payload)
    return reads


def forget_reads(address_id: str, networks: list[str]) -> None:
    """Le reti tolte da un indirizzo: via esiti e saldi, non sono piu' lette."""
    if not networks:
        return
    marks = ", ".join("?" for _ in networks)
    with transaction() as connection:
        connection.execute(
            f"DELETE FROM crypto_reads WHERE address_id = ? AND network IN ({marks})",
            (address_id, *networks),
        )
        connection.execute(
            f"DELETE FROM crypto_balances WHERE address_id = ? AND network IN ({marks})",
            (address_id, *networks),
        )


# ---------------------------------------------------------------- contratti


def contracts_on(network: str) -> dict[str, dict[str, Any]]:
    """I contratti in anagrafica su una rete: contratto -> asset e decimali."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM crypto_asset_contracts WHERE network = ?", (network,)
        ).fetchall()
    return {str(row["contract"]): dict(row) for row in rows}


def list_contracts(asset_id: str | None = None) -> list[dict[str, Any]]:
    with get_connection() as connection:
        if asset_id is None:
            rows = connection.execute(
                "SELECT * FROM crypto_asset_contracts ORDER BY network, contract"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM crypto_asset_contracts WHERE asset_id = ?"
                " ORDER BY network",
                (asset_id,),
            ).fetchall()
    return [dict(row) for row in rows]


def save_contracts(asset_id: str, rows: list[dict[str, Any]], *, source: str) -> int:
    """Aggiunge i contratti dell'asset; uno gia' di un altro asset non si tocca."""
    added = 0
    now = utc_now_iso()
    with transaction() as connection:
        for row in rows:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO crypto_asset_contracts
                    (network, contract, asset_id, decimals, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    row["network"],
                    row["contract"],
                    asset_id,
                    row["decimals"],
                    source,
                    now,
                ),
            )
            added += cursor.rowcount
            if cursor.rowcount:
                _adopt_raw_balances(
                    connection, row["network"], row["contract"], asset_id
                )
        connection.execute(
            "UPDATE crypto_assets SET contracts_checked_at = ? WHERE id = ?",
            (now, asset_id),
        )
    return added


def _adopt_raw_balances(
    connection: sqlite3.Connection, network: str, contract: str, asset_id: str
) -> None:
    """Le fotografie di un token appena riconosciuto passano al suo asset.

    Il saldo letto non cambia, cambia chi lo riconosce: senza, il token
    resterebbe fuori dal valore fino alla prossima verifica. Se lo stesso giorno
    c'e' gia' una riga dell'asset (due contratti dello stesso asset sulla
    stessa rete) la riga grezza resta, e la prossima lettura li somma.
    """
    connection.execute(
        """
        UPDATE OR IGNORE crypto_balances SET asset_id = ?, raw_key = NULL
        WHERE network = ? AND raw_key = ? AND asset_id IS NULL
        """,
        (asset_id, network, contract),
    )


# ---------------------------------------------------------------- token


def upsert_token(
    network: str,
    contract: str,
    *,
    symbol: str | None,
    name: str | None,
    decimals: int | None,
) -> None:
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO crypto_tokens (network, contract, symbol, name, decimals, seen_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(network, contract) DO UPDATE SET
                symbol = COALESCE(excluded.symbol, crypto_tokens.symbol),
                name = COALESCE(excluded.name, crypto_tokens.name),
                decimals = COALESCE(excluded.decimals, crypto_tokens.decimals),
                seen_at = excluded.seen_at
            """,
            (network, contract, symbol, name, decimals, utc_now_iso()),
        )


def get_tokens(network: str) -> dict[str, dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM crypto_tokens WHERE network = ?", (network,)
        ).fetchall()
    return {str(row["contract"]): dict(row) for row in rows}


def get_token(network: str, contract: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM crypto_tokens WHERE network = ? AND contract = ?",
            (network, contract),
        ).fetchone()
    return dict(row) if row else None


def set_token_lookup(network: str, contract: str, coingecko_id: str | None) -> None:
    """Cosa ha detto CoinGecko del contratto: un id, o '' se non lo conosce."""
    with get_connection() as connection:
        connection.execute(
            "UPDATE crypto_tokens SET coingecko_id = ?, looked_up_at = ?"
            " WHERE network = ? AND contract = ?",
            (coingecko_id or "", utc_now_iso(), network, contract),
        )


def ignored_tokens(user_id: str) -> set[tuple[str, str]]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT network, contract FROM crypto_ignored_tokens WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    return {(str(row[0]), str(row[1])) for row in rows}


def set_ignored(user_id: str, network: str, contract: str, ignored: bool) -> None:
    with get_connection() as connection:
        if ignored:
            connection.execute(
                "INSERT OR IGNORE INTO crypto_ignored_tokens"
                " (user_id, network, contract, ignored_at) VALUES (?, ?, ?, ?)",
                (user_id, network, contract, utc_now_iso()),
            )
        else:
            connection.execute(
                "DELETE FROM crypto_ignored_tokens"
                " WHERE user_id = ? AND network = ? AND contract = ?",
                (user_id, network, contract),
            )


# ---------------------------------------------------------------- credenziali


def _credential(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    payload = dict(row)
    payload["read_only"] = bool(payload["read_only"])
    for key in ("permissions", "ips", "detail"):
        payload[key] = json.loads(payload[key]) if payload.get(key) else None
    return payload


def get_credential(user_id: str, venue_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM crypto_credentials WHERE venue_id = ? AND user_id = ?",
            (venue_id, user_id),
        ).fetchone()
    return _credential(row)


def list_credentials(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM crypto_credentials WHERE user_id = ? ORDER BY created_at",
            (user_id,),
        ).fetchall()
    return [item for row in rows if (item := _credential(row)) is not None]


def save_credential(
    user_id: str,
    venue_id: str,
    *,
    exchange: str,
    secret_box: str,
    key_hint: str,
    read_only: bool,
    permissions: list[str],
    ips: list[str],
    expires_at: str | None,
    key_label: str | None,
) -> None:
    """Una chiave nuova per la venue: sostituisce la precedente e il suo esito."""
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO crypto_credentials (
                venue_id, user_id, exchange, secret_box, key_hint, read_only,
                permissions, ips, expires_at, key_label, checked_at,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(venue_id) DO UPDATE SET
                secret_box = excluded.secret_box,
                key_hint = excluded.key_hint,
                read_only = excluded.read_only,
                permissions = excluded.permissions,
                ips = excluded.ips,
                expires_at = excluded.expires_at,
                key_label = excluded.key_label,
                checked_at = excluded.checked_at,
                status = NULL, error_code = NULL, message = NULL,
                updated_at = excluded.updated_at
            """,
            (
                venue_id,
                user_id,
                exchange,
                secret_box,
                key_hint,
                int(read_only),
                json.dumps(permissions),
                json.dumps(ips),
                expires_at,
                key_label,
                now,
                now,
                now,
            ),
        )


def save_exchange_read(
    venue_id: str,
    *,
    ok: bool,
    error_code: str | None = None,
    message: str | None = None,
    detail: Any = None,
) -> None:
    """L'esito dell'ultima lettura dei saldi; la riuscita prima resta in ok_at."""
    now = utc_now_iso()
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE crypto_credentials SET
                status = ?, attempted_at = ?, ok_at = COALESCE(?, ok_at),
                error_code = ?, message = ?, detail = COALESCE(?, detail)
            WHERE venue_id = ?
            """,
            (
                "ok" if ok else "error",
                now,
                now if ok else None,
                error_code,
                message,
                json.dumps(detail) if detail is not None else None,
                venue_id,
            ),
        )


# ---------------------------------------------------------------- alias


def list_aliases() -> dict[tuple[str, str], str]:
    """(fonte, ticker) -> asset."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT source, ticker, asset_id FROM crypto_asset_aliases"
        ).fetchall()
    return {(str(row[0]), str(row[1])): str(row[2]) for row in rows}


def save_alias(source: str, ticker: str, asset_id: str, added_by: str | None) -> None:
    """Il ticker dell'exchange e' l'asset; i saldi gia' letti passano all'asset."""
    with transaction() as connection:
        connection.execute(
            """
            INSERT INTO crypto_asset_aliases (source, ticker, asset_id, added_by, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source, ticker) DO UPDATE SET
                asset_id = excluded.asset_id, added_by = excluded.added_by
            """,
            (source, ticker, asset_id, added_by, utc_now_iso()),
        )
        connection.execute(
            """
            UPDATE OR IGNORE crypto_balances SET asset_id = ?, raw_key = NULL
            WHERE asset_id IS NULL AND raw_key = ? AND address_id IS NULL
              AND venue_id IN (
                  SELECT venue_id FROM crypto_credentials WHERE exchange = ?
              )
            """,
            (asset_id, ticker, source),
        )


# ---------------------------------------------------------------- automazioni


def crypto_users() -> list[dict[str, Any]]:
    """Chi ha le cripto accese, con quante venue si leggono da sole."""
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT u.id, u.username, COALESCE(u.display_name, u.username) AS name,
                (SELECT COUNT(*) FROM crypto_venues v
                 WHERE v.user_id = u.id AND v.archived = 0 AND (
                     EXISTS(SELECT 1 FROM crypto_addresses a WHERE a.venue_id = v.id)
                     OR EXISTS(SELECT 1 FROM crypto_credentials c WHERE c.venue_id = v.id)
                 )) AS readable
            FROM users u
            WHERE u.crypto_enabled = 1 AND u.is_active = 1
            ORDER BY u.username COLLATE NOCASE
            """
        ).fetchall()
    return [dict(row) for row in rows]


def _sql_values(fields: dict[str, Any]) -> list[Any]:
    return [
        int(value) if isinstance(value, bool) else value for value in fields.values()
    ]
