from typing import Annotated, TypedDict

from fastapi import APIRouter, Depends, Header, Request

from app.api.deps import get_current_user
from app.schemas.auth import UserPublic
from app.schemas.history import (
    HistoryClearRequest,
    HistoryCommandRequest,
    HistoryMutationResponse,
    HistoryState,
)
from app.services.card_lifecycle import ListingReplacementHandler
from app.services.history import HistoryService
from app.services.imports.history import ImportHistoryHandler
from app.services.model_history import ModelHistoryHandler
from app.services.movement_history import MovementHistoryHandler, TransferHistoryHandler
from app.services.tax.history import TaxHistoryHandler
from app.services.transaction_history import TransactionHistoryHandler

history_router = APIRouter(prefix="/history", tags=["history"])
history_service = HistoryService(
    {
        "transaction": TransactionHistoryHandler(),
        "movement": MovementHistoryHandler(),
        "transfer": TransferHistoryHandler(),
        "model": ModelHistoryHandler(),
        "import": ImportHistoryHandler(),
        "listing_replacement": ListingReplacementHandler(),
        "tax": TaxHistoryHandler(),
    }
)
IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", min_length=1, max_length=200)
]


class HistoryHeaders(TypedDict):
    """Gli argomenti di una modifica registrata nella cronologia, per il servizio."""

    idempotency_key: str | None
    expected_revision: int | None


def history_headers(
    idempotency_key: str | None = Header(
        default=None, alias="Idempotency-Key", min_length=1, max_length=200
    ),
    history_revision: int | None = Header(
        default=None, alias="X-History-Revision", ge=0
    ),
) -> HistoryHeaders:
    """Chiave di idempotenza e revisione attesa, entrambe facoltative.

    Senza chiave la modifica non si ripete in modo sicuro; senza revisione non si
    controlla che la cronologia sia quella vista dal client.
    """
    return {"idempotency_key": idempotency_key, "expected_revision": history_revision}


async def history_request_body(request: Request) -> dict:
    """Impronta del JSON ricevuto prima delle normalizzazioni del modello API."""
    return await request.json()


@history_router.get("", response_model=HistoryState)
def get_history(user: UserPublic = Depends(get_current_user)) -> HistoryState:
    return history_service.get(user.id)


@history_router.post("/undo", response_model=HistoryMutationResponse)
def undo_history(
    payload: HistoryCommandRequest,
    idempotency_key: IdempotencyKey,
    user: UserPublic = Depends(get_current_user),
) -> HistoryMutationResponse:
    return history_service.command(
        user.id,
        "undo",
        expected_revision=payload.expected_revision,
        action_id=str(payload.action_id),
        idempotency_key=idempotency_key,
    )


@history_router.post("/redo", response_model=HistoryMutationResponse)
def redo_history(
    payload: HistoryCommandRequest,
    idempotency_key: IdempotencyKey,
    user: UserPublic = Depends(get_current_user),
) -> HistoryMutationResponse:
    return history_service.command(
        user.id,
        "redo",
        expected_revision=payload.expected_revision,
        action_id=str(payload.action_id),
        idempotency_key=idempotency_key,
    )


@history_router.post("/clear", response_model=HistoryMutationResponse)
def clear_history(
    payload: HistoryClearRequest,
    idempotency_key: IdempotencyKey,
    user: UserPublic = Depends(get_current_user),
) -> HistoryMutationResponse:
    return history_service.command(
        user.id,
        "clear",
        expected_revision=payload.expected_revision,
        idempotency_key=idempotency_key,
    )
