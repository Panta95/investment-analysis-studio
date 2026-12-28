"""HTTP dei token personali: si gestiscono solo dal browser.

Li crea l'amministratore e, se lui lo permette, un utente secondario per i
propri dati. L'amministratore vede anche i token degli altri utenti, li mette
in pausa e li revoca (/api/assistant-access).

Le rotte stanno in «mai» della classificazione (api_token_areas): un token non
puo' crearne altri, revocarli ne' aprirli.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import get_session_user, require_admin
from app.schemas.auth import ApiAccessState, ApiAccessUpdate, ApiTokenCreate, UserPublic
from app.services import api_tokens


def require_token_author(user: UserPublic = Depends(get_session_user)) -> UserPublic:
    """Chi ha fatto login, se puo' creare token per l'assistente."""
    api_tokens.require_author(user)
    return user


api_tokens_router = APIRouter(
    prefix="/auth/tokens", dependencies=[Depends(require_token_author)]
)


@api_tokens_router.get("")
def list_tokens(user: UserPublic = Depends(require_token_author)) -> dict[str, Any]:
    return api_tokens.list_for(user)


@api_tokens_router.post("")
def create_token(
    payload: ApiTokenCreate, user: UserPublic = Depends(require_token_author)
) -> dict[str, Any]:
    return api_tokens.create(user, payload)


@api_tokens_router.post("/pause", response_model=ApiAccessState)
def pause_all_tokens(
    user: UserPublic = Depends(require_token_author),
) -> dict[str, Any]:
    """Mette in pausa tutti i token; torna lo stato riassunto (in pausa)."""
    return api_tokens.pause_all(user)


@api_tokens_router.put("/{token_id}/access", response_model=ApiAccessState)
def update_token_access(
    token_id: str,
    payload: ApiAccessUpdate,
    user: UserPublic = Depends(require_token_author),
) -> dict[str, Any]:
    """Apre un token per una durata o senza scadenza, o lo mette in pausa."""
    return api_tokens.set_access(user, token_id, payload.open_for)


@api_tokens_router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(
    token_id: str, user: UserPublic = Depends(require_token_author)
) -> Response:
    api_tokens.revoke(user.id, token_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


assistant_access_router = APIRouter(
    prefix="/assistant-access", dependencies=[Depends(require_admin)]
)


@assistant_access_router.get("/users")
def list_users_access() -> dict[str, Any]:
    """L'accesso per l'assistente degli altri utenti, senza i percorsi del registro."""
    return api_tokens.overview_for_admin()


@assistant_access_router.post("/users/{user_id}/pause", response_model=ApiAccessState)
def pause_user_access(user_id: str) -> dict[str, Any]:
    return api_tokens.pause_for(user_id)


@assistant_access_router.delete(
    "/users/{user_id}/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT
)
def revoke_user_token(user_id: str, token_id: str) -> Response:
    api_tokens.revoke_for(user_id, token_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
