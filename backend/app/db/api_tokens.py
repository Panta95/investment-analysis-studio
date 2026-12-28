"""Token personali per l'assistente (migrazioni 57, 61 e 69): impronte, aree, apertura, registro."""

from __future__ import annotations

from typing import Any

from app.db.connection import get_connection, transaction
from app.db.timestamps import utc_now_iso

#: Quante righe del registro si mostrano al massimo.
ACTIVITY_LIMIT = 100

_TOKEN_FLAGS = ("can_delete", "admin_rights", "mask_identifiers")


def insert_token(
    *,
    token_id: str,
    user_id: str,
    subject_user_id: str,
    name: str,
    token_hash: str,
    expires_at: str,
    areas: dict[str, str],
    can_delete: bool,
    admin_rights: bool,
    mask_identifiers: bool = True,
) -> None:
    with transaction() as connection:
        connection.execute(
            """
            INSERT INTO api_tokens (id, user_id, subject_user_id, name, token_hash,
                                    created_at, expires_at, can_delete, admin_rights,
                                    mask_identifiers)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                token_id,
                user_id,
                subject_user_id,
                name,
                token_hash,
                utc_now_iso(),
                expires_at,
                int(can_delete),
                int(admin_rights),
                int(mask_identifiers),
            ),
        )
        connection.executemany(
            "INSERT INTO api_token_areas (token_id, area, access) VALUES (?, ?, ?)",
            [(token_id, area, access) for area, access in areas.items()],
        )


def _areas(connection, token_ids: list[str]) -> dict[str, dict[str, str]]:
    if not token_ids:
        return {}
    marks = ",".join("?" * len(token_ids))
    rows = connection.execute(
        f"SELECT token_id, area, access FROM api_token_areas WHERE token_id IN ({marks})",
        token_ids,
    ).fetchall()
    result: dict[str, dict[str, str]] = {}
    for row in rows:
        result.setdefault(str(row["token_id"]), {})[str(row["area"])] = str(
            row["access"]
        )
    return result


def token_by_hash(token_hash: str) -> dict[str, Any] | None:
    """Il token con il suo autore, anche scaduto o revocato: decide il servizio."""
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT t.id AS token_id, t.name AS token_name,
                   t.expires_at AS token_expires_at,
                   t.revoked_at AS token_revoked_at,
                   t.last_used_at AS token_last_used_at,
                   t.open_until AS token_open_until,
                   COALESCE(t.subject_user_id, t.user_id) AS token_subject_user_id,
                   t.can_delete AS token_can_delete,
                   t.admin_rights AS token_admin_rights,
                   t.mask_identifiers AS token_mask_identifiers,
                   u.*
            FROM api_tokens t
            JOIN users u ON u.id = t.user_id
            WHERE t.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None:
            return None
        payload = dict(row)
        payload["token_areas"] = _areas(connection, [str(row["token_id"])]).get(
            str(row["token_id"]), {}
        )
    for flag in ("can_delete", "crypto_enabled", "api_tokens_enabled", "is_active"):
        payload[flag] = bool(payload.get(flag))
    for flag in _TOKEN_FLAGS:
        payload[f"token_{flag}"] = bool(payload.get(f"token_{flag}"))
    return payload


def list_tokens(user_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT t.id, t.name, t.created_at, t.expires_at, t.last_used_at,
                   t.revoked_at, t.open_until, t.can_delete, t.admin_rights, t.mask_identifiers,
                   COALESCE(t.subject_user_id, t.user_id) AS subject_user_id,
                   s.display_name AS subject_display_name,
                   s.username AS subject_username
            FROM api_tokens t
            LEFT JOIN users s ON s.id = COALESCE(t.subject_user_id, t.user_id)
            WHERE t.user_id = ?
            ORDER BY t.created_at DESC
            """,
            (user_id,),
        ).fetchall()
        tokens = [dict(row) for row in rows]
        areas = _areas(connection, [str(row["id"]) for row in tokens])
    for token in tokens:
        token["areas"] = areas.get(str(token["id"]), {})
        for flag in _TOKEN_FLAGS:
            token[flag] = bool(token[flag])
    return tokens


def list_activity(
    user_id: str, since: str, limit: int = ACTIVITY_LIMIT
) -> list[dict[str, Any]]:
    """Il registro dei token dell'utente da 'since', dalla riga piu' recente."""
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT a.token_id, t.name AS token_name, a.at, a.kind, a.area,
                   a.method, a.path, a.status, a.reason
            FROM api_token_activity a
            JOIN api_tokens t ON t.id = a.token_id
            WHERE t.user_id = ? AND a.at >= ?
            ORDER BY a.at DESC, a.id DESC
            LIMIT ?
            """,
            (user_id, since, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def mark_used(token_id: str) -> None:
    with get_connection() as connection:
        connection.execute(
            "UPDATE api_tokens SET last_used_at = ? WHERE id = ?",
            (utc_now_iso(), token_id),
        )


def backup_done(user_id: str, day: str) -> bool:
    """Un token dell'utente ha gia' fatto il backup di quel giorno."""
    with get_connection() as connection:
        row = connection.execute(
            "SELECT 1 FROM api_tokens WHERE user_id = ? AND backup_on = ? LIMIT 1",
            (user_id, day),
        ).fetchone()
    return row is not None


def mark_backup(token_id: str, day: str) -> None:
    with get_connection() as connection:
        connection.execute(
            "UPDATE api_tokens SET backup_on = ? WHERE id = ?", (day, token_id)
        )


def revoke(user_id: str, token_id: str) -> bool:
    """Revoca un token dell'utente; False se non c'e' o era gia' revocato."""
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE api_tokens SET revoked_at = ?
            WHERE id = ? AND user_id = ? AND revoked_at IS NULL
            """,
            (utc_now_iso(), token_id, user_id),
        )
    return cursor.rowcount > 0


def revoke_all(user_id: str) -> int:
    """Revoca i token ancora validi dell'utente; quanti ne ha revocati."""
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE api_tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
            (utc_now_iso(), user_id),
        )
    return cursor.rowcount


def record_activity(
    token_id: str,
    *,
    kind: str,
    method: str = "",
    path: str = "",
    status: int = 0,
    area: str | None = None,
    reason: str | None = None,
) -> None:
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO api_token_activity
                (token_id, at, kind, method, path, status, area, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (token_id, utc_now_iso(), kind, method, path[:300], status, area, reason),
        )


def set_open_until(user_id: str, token_id: str, value: str | None) -> bool:
    """Apre o mette in pausa un token dell'utente; False se non c'e' o e' revocato."""
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE api_tokens SET open_until = ?
            WHERE id = ? AND user_id = ? AND revoked_at IS NULL
            """,
            (value, token_id, user_id),
        )
    return cursor.rowcount > 0


def pause_all(user_id: str) -> None:
    """Mette in pausa tutti i token dell'utente."""
    with get_connection() as connection:
        connection.execute(
            "UPDATE api_tokens SET open_until = NULL WHERE user_id = ?", (user_id,)
        )
