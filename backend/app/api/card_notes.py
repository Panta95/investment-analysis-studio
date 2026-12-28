"""Annotazioni personali: separate dall'anagrafica e dalle note condivise."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import Field

from app.api.deps import get_current_user
from app.db.connection import get_connection, transaction
from app.schemas.auth import UserPublic
from app.schemas.base import BaseModel
from app.services.errors import NotFoundError

card_notes_router = APIRouter()


class PrivateCardNote(BaseModel):
    note: str = Field(default="", max_length=10000)


def _require_card(connection, card_id: str) -> None:
    if not connection.execute(
        "SELECT 1 FROM instrument_cards WHERE id = ?", (card_id,)
    ).fetchone():
        raise NotFoundError("Scheda strumento non trovata.")


@card_notes_router.get("/cards/{card_id}/private-note", response_model=PrivateCardNote)
def get_private_note(
    card_id: str, user: UserPublic = Depends(get_current_user)
) -> PrivateCardNote:
    with get_connection() as connection:
        _require_card(connection, card_id)
        row = connection.execute(
            "SELECT note FROM private_card_notes WHERE user_id = ? AND card_id = ?",
            (user.id, card_id),
        ).fetchone()
    return PrivateCardNote(note=row["note"] if row else "")


@card_notes_router.put("/cards/{card_id}/private-note", response_model=PrivateCardNote)
def save_private_note(
    card_id: str, payload: PrivateCardNote, user: UserPublic = Depends(get_current_user)
) -> PrivateCardNote:
    note = payload.note.strip()
    with transaction() as connection:
        _require_card(connection, card_id)
        if note:
            connection.execute(
                "INSERT INTO private_card_notes (user_id, card_id, note, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (user_id, card_id) DO UPDATE SET note = excluded.note, updated_at = excluded.updated_at",
                (user.id, card_id, note, datetime.now(UTC).isoformat()),
            )
        else:
            connection.execute(
                "DELETE FROM private_card_notes WHERE user_id = ? AND card_id = ?",
                (user.id, card_id),
            )
    return PrivateCardNote(note=note)
