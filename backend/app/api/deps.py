from __future__ import annotations

from fastapi import Depends, Request, Response

from app.core.config import settings
from app.schemas.auth import UserPublic
from app.services import api_tokens
from app.services.auth import AuthService
from app.services.errors import AuthorizationError, ConflictError

auth_service = AuthService()


def get_session_token(request: Request) -> str | None:
    return request.cookies.get(settings.session_cookie_name)


def get_client_ip(request: Request) -> str:
    """L'origine della richiesta, per il throttle del login.

    X-Forwarded-For si legge SOLO se il peer TCP e' un proxy dichiarato fidato
    (TRUSTED_PROXY_IPS): l'header lo scrive chiunque, e crederci sulla parola
    farebbe scegliere all'attaccante il proprio contatore. Del valore si prende
    l'ultimo hop: e' quello che il proxy fidato ha visto davvero, tutto cio'
    che sta prima e' testo del client.
    """
    peer = request.client.host if request.client else ""
    if peer and peer in settings.trusted_proxies:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            candidate = forwarded.split(",")[-1].strip()
            if candidate:
                return candidate
    return peer


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
        max_age=int(settings.session_ttl_hours * 3600),
        path="/",
    )


def get_bearer_token(request: Request) -> str | None:
    """Il token personale dell'intestazione Authorization, se c'e'."""
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


def get_current_user(request: Request, response: Response) -> UserPublic:
    """Il proprietario dei dati della richiesta.

    Di norma e' chi ha fatto login. Se l'utente principale sta lavorando per un
    profilo gestito, e' quel profilo: tutte le pagine leggono e scrivono i suoi
    dati senza saperlo. Chi ha fatto login resta in request.state.session_user,
    ed e' lui a decidere i permessi (require_admin, password, sessioni).

    Con un token personale (Authorization: Bearer) l'utente e' il proprietario
    dei dati del token: l'autore o un suo profilo gestito. Chi decide i
    permessi e' l'autore, senza ruolo da amministratore se il token non ha
    quei permessi. Il token vale solo per le operazioni delle sue aree.
    """
    bearer = get_bearer_token(request)
    if bearer is not None:
        identity = api_tokens.authenticate(bearer, request.url.path, request.method)
        request.state.session_user = identity.permissions
        request.state.api_token_id = identity.token_id
        request.state.api_token_area = identity.area
        request.state.api_token_kind = identity.kind
        request.state.api_token_mask = identity.mask
        response.headers["X-Authenticated-User"] = identity.user.id
        request.state.session_headers = [
            (b"x-authenticated-user", identity.user.id.encode())
        ]
        return identity.user
    # FastAPI merges dependency headers into ordinary JSON responses. The
    # middleware also carries them into explicit Response/FileResponse/streams.
    # Request state is shared with sync dependencies running in worker threads.
    token = get_session_token(request)
    identity = auth_service.resolve_session(token)
    user, renewed = identity.effective, identity.renewed
    request.state.session_user = identity.user
    expected_user = request.headers.get("X-Expected-User")
    if expected_user is not None and expected_user != user.id:
        raise ConflictError(
            "La sessione è cambiata in un'altra scheda. Aggiorna i dati prima di continuare.",
            code="session_changed",
        )
    # Se il rinnovo ha esteso la scadenza sul database, va esteso anche il
    # Max-Age del cookie: il browser lo butterebbe alla scadenza originaria.
    if renewed and token:
        set_session_cookie(response, token)
    # Il browser può aver cambiato sessione in un'altra scheda mentre una
    # richiesta è in corso: il client scarta risposte di un altro utente.
    response.headers["X-Authenticated-User"] = user.id
    request.state.session_headers = [
        (name, value)
        for name, value in response.raw_headers
        if name in {b"x-authenticated-user", b"set-cookie"}
    ]
    return user


def get_session_user(
    request: Request, user: UserPublic = Depends(get_current_user)
) -> UserPublic:
    """Chi ha fatto login, anche mentre lavora per un profilo gestito."""
    return getattr(request.state, "session_user", user)


def require_admin(user: UserPublic = Depends(get_session_user)) -> UserPublic:
    if user.role != "admin":
        raise AuthorizationError("Operazione riservata all'utente principale.")
    return user


def require_can_delete(user: UserPublic = Depends(get_current_user)) -> UserPublic:
    if user.role != "admin" and not user.can_delete:
        raise AuthorizationError(
            "Non sei abilitato alla cancellazione: chiedi all'utente principale."
        )
    return user


def require_browser_session(
    request: Request, user: UserPublic = Depends(get_current_user)
) -> UserPublic:
    """Rotte che un token personale non usa: le chiavi degli exchange."""
    ensure_browser_session(request)
    return user


def ensure_browser_session(request: Request) -> None:
    if getattr(request.state, "api_token_id", None):
        raise AuthorizationError(
            "Le chiavi degli exchange si gestiscono solo dal browser, non con un token."
        )


def require_crypto(user: UserPublic = Depends(get_current_user)) -> UserPublic:
    """La sezione Cripto, per chi ce l'ha accesa.

    Vale sul proprietario dei dati: un profilo gestito ha il suo interruttore,
    e chi lavora per lui vede le cripto solo se le ha lui.
    """
    if not user.crypto_enabled:
        raise AuthorizationError("La sezione Cripto non è abilitata per questo utente.")
    return user
