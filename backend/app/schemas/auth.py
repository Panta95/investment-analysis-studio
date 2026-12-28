from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.base import BaseModel

UserRole = Literal["admin", "member"]

_USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9._-]{3,32}$")

PASSWORD_MIN_LENGTH = 8


def _validate_username(value: str) -> str:
    text = value.strip()
    if not _USERNAME_PATTERN.fullmatch(text):
        raise ValueError(
            "Username non valido: usa 3-32 caratteri tra lettere, numeri, punto, trattino e underscore."
        )
    return text


def _validate_password(value: str) -> str:
    if len(value) < PASSWORD_MIN_LENGTH:
        raise ValueError(
            f"La password deve avere almeno {PASSWORD_MIN_LENGTH} caratteri."
        )
    return value


class UserPublic(BaseModel):
    id: str
    username: str
    display_name: str | None = None
    role: UserRole
    can_delete: bool = False
    #: La sezione Cripto: chi non ce l'ha non la vede e riceve 403.
    crypto_enabled: bool = False
    #: Puo' creare token per l'assistente (l'amministratore sempre).
    api_tokens_enabled: bool = False
    is_active: bool = True
    #: Il profilo gestito da questo utente: niente login, lo cura lui.
    managed_by: str | None = None
    #: L'ultima versione di cui ha visto le novita'; None se mai registrata.
    last_seen_version: str | None = None
    created_at: str
    updated_at: str


class ApiAccessState(BaseModel):
    """paused: in pausa; timed: aperto fino a open_until; open: senza scadenza.

    Vale per un token o, riassunto, per tutti i token attivi di un utente.
    """

    state: Literal["paused", "timed", "open"]
    open_until: str | None = None


class AuthSessionResponse(BaseModel):
    """Stato auth per il frontend: serve il setup iniziale? Chi è loggato?

    'user' è chi ha fatto login e decide i permessi; 'acting_as' è il profilo
    gestito per cui sta lavorando, i cui dati leggono e scrivono le pagine.
    """

    needs_setup: bool
    user: UserPublic | None = None
    acting_as: UserPublic | None = None
    managed_profiles: list[UserPublic] = Field(default_factory=list)
    #: L'accesso per l'assistente di chi ha fatto login (solo l'amministratore).
    assistant_access: ApiAccessState | None = None


class SessionInfo(BaseModel):
    """Una sessione attiva, senza nulla di spendibile: l'id e' un'impronta
    troncata dell'hash del token, riconoscibile ma inutile a chi la legge."""

    id: str
    created_at: str
    last_used_at: str
    expires_at: str
    current: bool = False
    #: Browser e sistema riassunti dallo user agent ("Firefox su Windows");
    #: None per le sessioni aperte prima che si registrasse, o non riconosciute.
    device: str | None = None


class SessionListResponse(BaseModel):
    results: list[SessionInfo]
    total: int
    #: Quanto dura una sessione dall'ultimo uso (rinnovo "sliding").
    ttl_hours: float | None = None


class SetupRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    display_name: str | None = Field(default=None, max_length=120)

    _check_username = field_validator("username")(_validate_username)
    _check_password = field_validator("password")(_validate_password)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(max_length=256)

    _check_new_password = field_validator("new_password")(_validate_password)


class ProfileUpdateRequest(BaseModel):
    """Cio' che ogni utente cambia di se': per ora il nome visualizzato."""

    display_name: str | None = Field(default=None, max_length=120)

    @field_validator("display_name")
    @classmethod
    def check_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class UserCreateRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    display_name: str | None = Field(default=None, max_length=120)
    can_delete: bool = False
    crypto_enabled: bool = False

    _check_username = field_validator("username")(_validate_username)
    _check_password = field_validator("password")(_validate_password)


class UserUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    can_delete: bool | None = None
    crypto_enabled: bool | None = None
    api_tokens_enabled: bool | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, max_length=256)

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_password(value)


class UserAdminRow(UserPublic):
    """Un utente nell'elenco dell'amministratore, con l'uso delle sessioni."""

    #: Il piu' recente ultimo uso delle sue sessioni; None se non e' mai entrato
    #: (o se le sessioni sono state chiuse).
    last_used_at: str | None = None
    #: Sessioni ancora valide.
    session_count: int = 0


class UserListResponse(BaseModel):
    results: list[UserAdminRow]
    total: int


class ManagedProfileRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)

    @field_validator("display_name")
    @classmethod
    def check_display_name(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("Indica il nome della persona.")
        return text


class ManagedProfileListResponse(BaseModel):
    results: list[UserPublic]
    total: int


class ManagedProfileOverview(BaseModel):
    """Una persona gestita in breve, per la sua card."""

    profile: UserPublic
    #: Liquidita' dei conti piu' valore dei portafogli reali, ai prezzi noti.
    total_wealth: float = 0
    account_count: int = 0
    portfolio_count: int = 0
    #: Stati scritti a mano per il Piano e la data dell'ultimo.
    state_count: int = 0
    last_state_as_of: str | None = None


class ManagedProfileOverviewResponse(BaseModel):
    results: list[ManagedProfileOverview]
    total: int


class ActingRequest(BaseModel):
    """Per chi lavorare: un profilo gestito, oppure None per tornare a sé."""

    user_id: str | None = None


ApiTokenArea = Literal[
    "patrimonio", "import", "strumenti", "analisi", "fisco", "cripto", "diagnostica"
]


class ApiTokenCreate(BaseModel):
    """Un token personale per l'assistente.

    areas: per ogni area aperta 'read' o 'write' (None o assente: chiusa).
    subject_user_id: il proprietario dei dati, l'autore (None) o un suo profilo
    gestito; non cambia dopo la creazione.
    """

    name: str = Field(min_length=1, max_length=60)
    days: Literal[7, 30, 90] = 30
    areas: dict[ApiTokenArea, Literal["read", "write"] | None] = Field(
        default_factory=dict
    )
    subject_user_id: str | None = None
    can_delete: bool = False
    admin_rights: bool = False
    #: Spento = «identificativi in chiaro»: le risposte delle Cripto arrivano
    #: con indirizzi, hash e IP accorciati.
    mask_identifiers: bool = True


class ApiAccessUpdate(BaseModel):
    """Apre un token per una durata o senza scadenza, o lo mette in pausa (None)."""

    open_for: Literal["1h", "2h", "4h", "always"] | None = None
