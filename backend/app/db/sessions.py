from __future__ import annotations

from typing import Any

from app.db.connection import get_connection
from app.db.timestamps import utc_now_iso

#: Quanto si conserva dello user agent: basta a riconoscere browser e sistema.
_USER_AGENT_MAX_LENGTH = 400


def insert_session(
    token_hash: str, user_id: str, expires_at: str, user_agent: str | None = None
) -> None:
    now = utc_now_iso()
    agent = (user_agent or "").strip()[:_USER_AGENT_MAX_LENGTH] or None
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO sessions
                (token_hash, user_id, created_at, expires_at, last_used_at, user_agent)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (token_hash, user_id, now, expires_at, now, agent),
        )


def get_session_user(token_hash: str) -> dict[str, Any] | None:
    """Utente associato a una sessione non scaduta, o None."""
    now = utc_now_iso()
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT u.*, s.expires_at AS session_expires_at,
                   s.last_used_at AS session_last_used_at,
                   s.acting_user_id AS session_acting_user_id
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ?
            """,
            (token_hash, now),
        ).fetchone()
    if row is None:
        return None
    payload = dict(row)
    for flag in ("can_delete", "crypto_enabled", "api_tokens_enabled", "is_active"):
        payload[flag] = bool(payload.get(flag))
    return payload


def list_sessions_for_user(user_id: str) -> list[dict[str, Any]]:
    """Le sessioni non scadute dell'utente, dalla piu' recente attivita'.

    Le scadute non si mostrano: sono gia' morte, ed elencarle suggerirebbe
    che ci sia qualcosa da revocare dove non c'e' piu' niente.
    """
    now = utc_now_iso()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT token_hash, created_at, expires_at, last_used_at, user_agent
            FROM sessions
            WHERE user_id = ? AND expires_at > ?
            ORDER BY last_used_at DESC
            """,
            (user_id, now),
        ).fetchall()
    return [dict(row) for row in rows]


def touch_session(token_hash: str, expires_at: str) -> None:
    with get_connection() as connection:
        connection.execute(
            "UPDATE sessions SET last_used_at = ?, expires_at = ? WHERE token_hash = ?",
            (utc_now_iso(), expires_at, token_hash),
        )


def mark_session_used(token_hash: str) -> None:
    """Solo l'ultimo uso, senza estendere la scadenza."""
    with get_connection() as connection:
        connection.execute(
            "UPDATE sessions SET last_used_at = ? WHERE token_hash = ?",
            (utc_now_iso(), token_hash),
        )


def set_session_acting_user(token_hash: str, acting_user_id: str | None) -> None:
    with get_connection() as connection:
        connection.execute(
            "UPDATE sessions SET acting_user_id = ? WHERE token_hash = ?",
            (acting_user_id, token_hash),
        )


def delete_session(token_hash: str) -> None:
    with get_connection() as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def delete_user_session(user_id: str, token_hash: str) -> None:
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM sessions WHERE user_id = ? AND token_hash = ?",
            (user_id, token_hash),
        )


def delete_sessions_for_user(user_id: str, keep_token_hash: str | None = None) -> None:
    with get_connection() as connection:
        if keep_token_hash is None:
            connection.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        else:
            connection.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                (user_id, keep_token_hash),
            )


def purge_expired_sessions() -> None:
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM sessions WHERE expires_at <= ?", (utc_now_iso(),)
        )


def session_activity() -> dict[str, dict[str, Any]]:
    """Per utente: sessioni ancora valide e ultimo uso (anche di quelle scadute)."""
    now = utc_now_iso()
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT user_id,
                   SUM(CASE WHEN expires_at > ? THEN 1 ELSE 0 END) AS active,
                   MAX(last_used_at) AS last_used_at
            FROM sessions
            GROUP BY user_id
            """,
            (now,),
        ).fetchall()
    return {
        str(row["user_id"]): {
            "active": int(row["active"] or 0),
            "last_used_at": row["last_used_at"],
        }
        for row in rows
    }
