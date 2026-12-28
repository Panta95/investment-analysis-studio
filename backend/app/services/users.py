from __future__ import annotations

from uuid import uuid4

from app.core.config import settings
from app.db.sessions import (
    delete_sessions_for_user,
    delete_user_session,
    list_sessions_for_user,
    session_activity,
    set_session_acting_user,
)
from app.db.users import (
    delete_user,
    get_user_by_id,
    get_user_by_username,
    insert_user,
    list_managed_profiles,
    list_users,
    mark_version_seen,
    update_user,
)
from app.schemas.auth import (
    ChangePasswordRequest,
    ManagedProfileListResponse,
    ManagedProfileRequest,
    ProfileUpdateRequest,
    SessionInfo,
    SessionListResponse,
    UserAdminRow,
    UserCreateRequest,
    UserListResponse,
    UserPublic,
    UserUpdateRequest,
)
from app.services import api_tokens
from app.services.auth import acting_profile, hash_password, verify_password
from app.services.errors import AuthenticationError, NotFoundError, ServiceError
from app.services.user_agents import describe_user_agent
from app.version import APP_VERSION


class UserAdminService:
    """Gestione utenti riservata all'utente principale (admin)."""

    def list(self) -> UserListResponse:
        activity = session_activity()
        users = [
            UserAdminRow(
                **user,
                last_used_at=activity.get(str(user["id"]), {}).get("last_used_at"),
                session_count=activity.get(str(user["id"]), {}).get("active", 0),
            )
            for user in list_users()
        ]
        return UserListResponse(results=users, total=len(users))

    def create(self, payload: UserCreateRequest) -> UserPublic:
        if get_user_by_username(payload.username) is not None:
            raise ServiceError("Esiste già un utente con questo username.")
        user = insert_user(
            username=payload.username,
            password_hash=hash_password(payload.password),
            role="member",
            display_name=payload.display_name,
            can_delete=payload.can_delete,
            crypto_enabled=payload.crypto_enabled,
        )
        return UserPublic(**user)

    def update(self, user_id: str, payload: UserUpdateRequest) -> UserPublic:
        target = _login_user(user_id)

        fields_set = payload.model_fields_set
        updates: dict[str, object] = {}

        if target["role"] == "admin" and (
            "can_delete" in fields_set or "is_active" in fields_set
        ):
            raise ServiceError(
                "L'utente principale non può essere disabilitato o limitato nei permessi."
            )

        if "display_name" in fields_set:
            updates["display_name"] = payload.display_name
        if "can_delete" in fields_set and payload.can_delete is not None:
            updates["can_delete"] = payload.can_delete
        # A differenza della cancellazione, le cripto non sono un permesso
        # dell'utente principale per definizione: le accende anche per se'.
        if "crypto_enabled" in fields_set and payload.crypto_enabled is not None:
            updates["crypto_enabled"] = payload.crypto_enabled
        if (
            "api_tokens_enabled" in fields_set
            and payload.api_tokens_enabled is not None
        ):
            if target["role"] == "admin":
                raise ServiceError(
                    "L'utente principale crea sempre i token per l'assistente."
                )
            updates["api_tokens_enabled"] = payload.api_tokens_enabled
        if "is_active" in fields_set and payload.is_active is not None:
            updates["is_active"] = payload.is_active
        if payload.password is not None:
            updates["password_hash"] = hash_password(payload.password)

        updated = update_user(user_id, updates)
        if updated is None:
            raise NotFoundError("Utente non trovato.")

        # Spegnere l'assistente revoca i token e li mette in pausa.
        if updates.get("api_tokens_enabled") is False:
            api_tokens.disable(user_id)

        # Disabilitazione o reset password invalidano le sessioni attive dell'utente.
        if updates.get("is_active") is False or "password_hash" in updates:
            delete_sessions_for_user(user_id)

        return UserPublic(**updated)

    def delete(self, user_id: str) -> None:
        target = _login_user(user_id)
        if target["role"] == "admin":
            raise ServiceError("L'utente principale non può essere eliminato.")
        # ON DELETE CASCADE rimuove sessioni, portafogli e watchlist dell'utente.
        delete_user(user_id)

    def revoke_sessions(self, user_id: str) -> None:
        """Chiude subito tutte le sessioni di un utente, senza toccare altro.

        La disattivazione e il reset password lo fanno gia' da sole; questa e'
        la revoca esplicita, per quando serve chiudere le sessioni SENZA
        cambiare lo stato dell'utente (es. un dispositivo perso).
        """
        _login_user(user_id)
        delete_sessions_for_user(user_id)


def _login_user(user_id: str) -> dict:
    """Un utente che accede: i profili gestiti si curano dalla loro sezione.

    Senza questo filtro, dalla pagina Utenti si potrebbe dare una password a un
    profilo gestito, cioe' trasformarlo in un accesso che nessuno ha deciso.
    """
    target = get_user_by_id(user_id)
    if target is None or target.get("managed_by"):
        raise NotFoundError("Utente non trovato.")
    return target


# Mai verificabile: verify_password rifiuta tutto cio' che non e' uno scrypt.
_NO_PASSWORD = "!"


class ManagedProfileService:
    """Le persone di cui l'utente principale cura i dati, senza che accedano.

    Un profilo gestito e' un utente vero per tutto il resto dell'app (conti,
    portafogli e modelli hanno il suo user_id), cosi' i suoi dati restano
    separati da quelli di chi lo gestisce senza toccare nessuna query.
    """

    def list(self, manager: UserPublic) -> ManagedProfileListResponse:
        profiles = [UserPublic(**p) for p in list_managed_profiles(manager.id)]
        return ManagedProfileListResponse(results=profiles, total=len(profiles))

    def create(self, manager: UserPublic, payload: ManagedProfileRequest) -> UserPublic:
        profile = insert_user(
            username=f"profilo-{uuid4().hex[:12]}",
            password_hash=_NO_PASSWORD,
            role="member",
            display_name=payload.display_name,
            can_delete=True,
            managed_by=manager.id,
        )
        return UserPublic(**profile)

    def rename(
        self, manager: UserPublic, profile_id: str, payload: ManagedProfileRequest
    ) -> UserPublic:
        self._owned(manager, profile_id)
        updated = update_user(profile_id, {"display_name": payload.display_name})
        if updated is None:
            raise NotFoundError("Profilo non trovato.")
        return UserPublic(**updated)

    def delete(self, manager: UserPublic, profile_id: str) -> None:
        self._owned(manager, profile_id)
        # ON DELETE CASCADE porta via conti, portafogli e modelli del profilo;
        # le sessioni che lavoravano per lui tornano al loro titolare.
        delete_user(profile_id)

    def act_as(
        self, manager: UserPublic, token_hash: str, profile_id: str | None
    ) -> UserPublic | None:
        if profile_id is None:
            set_session_acting_user(token_hash, None)
            return None
        self._owned(manager, profile_id)
        set_session_acting_user(token_hash, profile_id)
        profile = acting_profile(manager, profile_id)
        if profile is None:
            raise NotFoundError("Profilo non trovato.")
        return profile

    @staticmethod
    def _owned(manager: UserPublic, profile_id: str) -> dict:
        profile = get_user_by_id(profile_id)
        if profile is None or profile.get("managed_by") != manager.id:
            raise NotFoundError("Profilo non trovato.")
        return profile


class AccountService:
    """Operazioni che ogni utente può fare sul proprio account."""

    def change_password(
        self,
        user_id: str,
        payload: ChangePasswordRequest,
        current_token_hash: str | None,
    ) -> None:
        user = get_user_by_id(user_id)
        if user is None:
            raise NotFoundError("Utente non trovato.")
        if not verify_password(payload.current_password, str(user["password_hash"])):
            raise AuthenticationError("La password attuale non è corretta.")

        update_user(user_id, {"password_hash": hash_password(payload.new_password)})
        # Invalida le sessioni su altri dispositivi, mantenendo quella corrente.
        delete_sessions_for_user(user_id, keep_token_hash=current_token_hash)

    def list_sessions(
        self, user_id: str, current_token_hash: str | None
    ) -> SessionListResponse:
        """Le proprie sessioni attive, con quella corrente marcata.

        L'id esposto e' l'impronta troncata dell'hash del token: basta a
        distinguere le righe fra loro, e non serve a nient'altro.
        """
        results = [
            SessionInfo(
                id=str(row["token_hash"])[:12],
                created_at=str(row["created_at"]),
                last_used_at=str(row["last_used_at"]),
                expires_at=str(row["expires_at"]),
                current=row["token_hash"] == current_token_hash,
                device=describe_user_agent(row.get("user_agent")),
            )
            for row in list_sessions_for_user(user_id)
        ]
        return SessionListResponse(
            results=results, total=len(results), ttl_hours=settings.session_ttl_hours
        )

    def logout_other_sessions(
        self, user_id: str, current_token_hash: str | None
    ) -> None:
        """Chiude tutte le sessioni tranne quella da cui arriva la richiesta."""
        delete_sessions_for_user(user_id, keep_token_hash=current_token_hash)

    def close_session(
        self, user_id: str, session_id: str, current_token_hash: str | None
    ) -> None:
        """Chiude una propria sessione, riconosciuta dall'id dell'elenco.

        Non la corrente: per quella c'e' Esci, che toglie anche il cookie.
        """
        matches = [
            str(row["token_hash"])
            for row in list_sessions_for_user(user_id)
            if str(row["token_hash"])[:12] == session_id
        ]
        if not matches:
            raise NotFoundError("Sessione non trovata: forse è già scaduta o chiusa.")
        if current_token_hash in matches:
            raise ServiceError("Per chiudere questa sessione usa Esci.")
        for token_hash in matches:
            delete_user_session(user_id, token_hash)

    def update_profile(self, user_id: str, payload: ProfileUpdateRequest) -> UserPublic:
        updates: dict[str, object] = {}
        if "display_name" in payload.model_fields_set:
            updates["display_name"] = payload.display_name
        updated = update_user(user_id, updates)
        if updated is None:
            raise NotFoundError("Utente non trovato.")
        return UserPublic(**updated)

    def mark_version_seen(self, user_id: str) -> UserPublic:
        """Le novita' della versione in uso sono state viste (o non c'era nulla da vedere)."""
        updated = mark_version_seen(user_id, APP_VERSION)
        if updated is None:
            raise NotFoundError("Utente non trovato.")
        return UserPublic(**updated)
