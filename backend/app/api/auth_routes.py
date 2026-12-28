from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import (
    auth_service,
    get_client_ip,
    get_session_token,
    get_session_user,
    require_admin,
    set_session_cookie,
)
from app.api.shared_services import real_portfolio_service
from app.core.config import settings
from app.schemas.auth import (
    ActingRequest,
    AuthSessionResponse,
    ChangePasswordRequest,
    LoginRequest,
    ManagedProfileListResponse,
    ManagedProfileOverviewResponse,
    ManagedProfileRequest,
    ProfileUpdateRequest,
    SessionListResponse,
    SetupRequest,
    UserCreateRequest,
    UserListResponse,
    UserPublic,
    UserUpdateRequest,
)
from app.services import api_tokens
from app.services.auth import hash_token
from app.services.errors import AuthenticationError, ServiceError
from app.services.profile_overview import managed_profiles_overview
from app.services.users import (
    AccountService,
    ManagedProfileService,
    UserAdminService,
)

# Router pubblico: setup iniziale, login e stato sessione non richiedono cookie valido.
auth_router = APIRouter()
account_service = AccountService()
user_admin_service = UserAdminService()
managed_profile_service = ManagedProfileService()


@auth_router.get("/auth/session", response_model=AuthSessionResponse)
def auth_session(request: Request) -> AuthSessionResponse:
    """Stato per il bootstrap del frontend: setup necessario e utente corrente."""
    needs_setup = auth_service.needs_setup()
    if needs_setup:
        return AuthSessionResponse(needs_setup=True)
    try:
        identity = auth_service.resolve_session(get_session_token(request))
    except AuthenticationError:
        return AuthSessionResponse(needs_setup=False)
    profiles = (
        managed_profile_service.list(identity.user).results
        if identity.user.role == "admin"
        else []
    )
    return AuthSessionResponse(
        needs_setup=False,
        user=identity.user,
        acting_as=identity.acting_as,
        managed_profiles=profiles,
        assistant_access=(
            api_tokens.access_for(identity.user.id)
            if api_tokens.can_create(identity.user)
            else None
        ),
    )


@auth_router.post("/auth/setup", response_model=UserPublic)
def auth_setup(
    payload: SetupRequest, request: Request, response: Response
) -> UserPublic:
    user = auth_service.setup_initial_admin(payload)
    # Il setup vale anche come primo login: apre subito la sessione.
    _, token = auth_service.login(
        payload.username,
        payload.password,
        get_client_ip(request),
        request.headers.get("user-agent"),
    )
    set_session_cookie(response, token)
    return user


@auth_router.post("/auth/login", response_model=UserPublic)
def auth_login(
    payload: LoginRequest, request: Request, response: Response
) -> UserPublic:
    user, token = auth_service.login(
        payload.username,
        payload.password,
        get_client_ip(request),
        request.headers.get("user-agent"),
    )
    set_session_cookie(response, token)
    return user


@auth_router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def auth_logout(request: Request) -> Response:
    auth_service.logout(get_session_token(request))
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(settings.session_cookie_name, path="/")
    return response


@auth_router.get("/auth/me", response_model=UserPublic)
def auth_me(user: UserPublic = Depends(get_session_user)) -> UserPublic:
    return user


@auth_router.patch("/auth/me", response_model=UserPublic)
def auth_update_me(
    payload: ProfileUpdateRequest, user: UserPublic = Depends(get_session_user)
) -> UserPublic:
    """Il proprio nome visualizzato: lo cambia ogni utente, non solo l'admin."""
    return account_service.update_profile(user.id, payload)


@auth_router.post("/auth/me/seen-version", response_model=UserPublic)
def auth_mark_version_seen(
    user: UserPublic = Depends(get_session_user),
) -> UserPublic:
    """Le novita' della versione in uso sono state viste: non si ripropongono."""
    return account_service.mark_version_seen(user.id)


@auth_router.post("/auth/password", status_code=status.HTTP_204_NO_CONTENT)
def auth_change_password(
    payload: ChangePasswordRequest,
    request: Request,
    user: UserPublic = Depends(get_session_user),
) -> Response:
    token = get_session_token(request)
    account_service.change_password(
        user.id,
        payload,
        current_token_hash=hash_token(token) if token else None,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@auth_router.get("/auth/sessions", response_model=SessionListResponse)
def list_sessions_endpoint(
    request: Request,
    user: UserPublic = Depends(get_session_user),
) -> SessionListResponse:
    """Le proprie sessioni attive, con quella corrente marcata."""
    token = get_session_token(request)
    return account_service.list_sessions(user.id, hash_token(token) if token else None)


@auth_router.post(
    "/auth/sessions/logout-others", status_code=status.HTTP_204_NO_CONTENT
)
def logout_other_sessions_endpoint(
    request: Request,
    user: UserPublic = Depends(get_session_user),
) -> Response:
    """Chiude le sessioni su tutti gli altri dispositivi, non questa."""
    token = get_session_token(request)
    account_service.logout_other_sessions(user.id, hash_token(token) if token else None)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@auth_router.delete(
    "/auth/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT
)
def close_session_endpoint(
    session_id: str,
    request: Request,
    user: UserPublic = Depends(get_session_user),
) -> Response:
    """Chiude una sola delle proprie sessioni (un dispositivo), non la corrente."""
    token = get_session_token(request)
    account_service.close_session(
        user.id, session_id, hash_token(token) if token else None
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@auth_router.post("/auth/acting", response_model=AuthSessionResponse)
def auth_acting(
    payload: ActingRequest,
    request: Request,
    admin: UserPublic = Depends(require_admin),
) -> AuthSessionResponse:
    """Per chi lavora questa sessione: un profilo gestito, o di nuovo se stessi.

    Vale per la sola sessione da cui arriva, come una scheda del browser: le
    altre schede se ne accorgono dall'utente dei dati, che cambia.
    """
    token = get_session_token(request)
    if not token:
        raise AuthenticationError("Autenticazione richiesta.")
    managed_profile_service.act_as(admin, hash_token(token), payload.user_id)
    return auth_session(request)


# Gestione utenti: solo l'utente principale.
users_router = APIRouter(dependencies=[Depends(require_admin)])


@users_router.get("/users", response_model=UserListResponse)
def list_users_endpoint() -> UserListResponse:
    return user_admin_service.list()


@users_router.post("/users", response_model=UserPublic)
def create_user_endpoint(payload: UserCreateRequest) -> UserPublic:
    return user_admin_service.create(payload)


@users_router.patch("/users/{user_id}", response_model=UserPublic)
def update_user_endpoint(user_id: str, payload: UserUpdateRequest) -> UserPublic:
    return user_admin_service.update(user_id, payload)


@users_router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user_endpoint(
    user_id: str,
    admin: UserPublic = Depends(require_admin),
) -> Response:
    if admin.id == user_id:
        raise ServiceError("Non puoi eliminare il tuo stesso utente.")
    user_admin_service.delete(user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@users_router.delete(
    "/users/{user_id}/sessions", status_code=status.HTTP_204_NO_CONTENT
)
def revoke_user_sessions_endpoint(user_id: str) -> Response:
    """Revoca esplicita: chiude subito le sessioni dell'utente, senza toccare
    il suo stato (disattivazione e reset password lo fanno gia' da sole)."""
    user_admin_service.revoke_sessions(user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@users_router.get("/profiles", response_model=ManagedProfileListResponse)
def list_profiles_endpoint(
    admin: UserPublic = Depends(require_admin),
) -> ManagedProfileListResponse:
    return managed_profile_service.list(admin)


@users_router.get("/profiles/overview", response_model=ManagedProfileOverviewResponse)
def profiles_overview_endpoint(
    admin: UserPublic = Depends(require_admin),
) -> ManagedProfileOverviewResponse:
    """Le persone gestite con patrimonio, conti, portafogli e stati del Piano."""
    return managed_profiles_overview(admin, real_portfolio_service)


@users_router.post("/profiles", response_model=UserPublic)
def create_profile_endpoint(
    payload: ManagedProfileRequest,
    admin: UserPublic = Depends(require_admin),
) -> UserPublic:
    return managed_profile_service.create(admin, payload)


@users_router.patch("/profiles/{profile_id}", response_model=UserPublic)
def rename_profile_endpoint(
    profile_id: str,
    payload: ManagedProfileRequest,
    admin: UserPublic = Depends(require_admin),
) -> UserPublic:
    return managed_profile_service.rename(admin, profile_id, payload)


@users_router.delete("/profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_profile_endpoint(
    profile_id: str,
    admin: UserPublic = Depends(require_admin),
) -> Response:
    managed_profile_service.delete(admin, profile_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
