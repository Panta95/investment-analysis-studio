from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import settings
from app.db.connection import transaction
from app.db.sessions import (
    delete_session,
    get_session_user,
    insert_session,
    mark_session_used,
    purge_expired_sessions,
    touch_session,
)
from app.db.users import count_users, get_user_by_id, get_user_by_username, insert_user
from app.schemas.auth import SetupRequest, UserPublic
from app.services.errors import AuthenticationError, ConflictError, TooManyAttemptsError

# Parametri scrypt: ~16 MiB di memoria per hash, adeguati a un'app locale
# e senza dipendenze esterne (hashlib è nella standard library).
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32

_LOGIN_MAX_FAILURES = 5
_LOGIN_WINDOW_SECONDS = 15 * 60
#: Tetto per ORIGINE, indipendente dallo username: piu' largo del budget per
#: coppia, perche' deve fermare chi spruzza tentativi su molti username, non
#: punire il titolare che sbaglia la propria password qualche volta.
_LOGIN_IP_MAX_FAILURES = 15

# Hash fittizio usato quando lo username non esiste, per non rivelare
# tramite i tempi di risposta quali utenti sono registrati.
_DUMMY_HASH: str | None = None


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT_N,
        _SCRYPT_R,
        _SCRYPT_P,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(derived).decode("ascii"),
    )


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, n_str, r_str, p_str, salt_b64, hash_b64 = stored_hash.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_str),
            r=int(r_str),
            p=int(p_str),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(derived, expected)


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
    return _DUMMY_HASH


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _session_expiry() -> str:
    return (_now() + timedelta(hours=settings.session_ttl_hours)).isoformat()


class LoginThrottle:
    """Blocca temporaneamente il login dopo troppi tentativi falliti.

    La memoria e' vincolata: check() non crea mai voci nuove (altrimenti ogni
    username inventato da un client anonimo resterebbe nel dizionario per la
    vita del processo), record_failure() ripulisce le voci scadute e, oltre un
    tetto massimo, scarta quella con il fallimento piu' vecchio.
    """

    _MAX_TRACKED = 1024

    def __init__(
        self,
        max_failures: int = _LOGIN_MAX_FAILURES,
        window_seconds: int = _LOGIN_WINDOW_SECONDS,
    ) -> None:
        self._max_failures = max_failures
        self._window_seconds = window_seconds
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def check(self, username: str) -> None:
        key = username.strip().lower()
        cutoff = time.monotonic() - self._window_seconds
        with self._lock:
            stamps = self._failures.get(key)
            if stamps is None:
                return
            recent = [stamp for stamp in stamps if stamp > cutoff]
            if recent:
                self._failures[key] = recent
            else:
                self._failures.pop(key, None)
                return
            if len(recent) >= self._max_failures:
                raise TooManyAttemptsError(
                    "Troppi tentativi di accesso falliti. Riprova tra qualche minuto."
                )

    def record_failure(self, username: str) -> None:
        key = username.strip().lower()
        cutoff = time.monotonic() - self._window_seconds
        with self._lock:
            # Prima i vecchi: le liste ormai fuori finestra non servono piu'.
            expired = [
                tracked
                for tracked, stamps in self._failures.items()
                if not stamps or stamps[-1] <= cutoff
            ]
            for tracked in expired:
                del self._failures[tracked]
            if key not in self._failures and len(self._failures) >= self._MAX_TRACKED:
                oldest = min(self._failures, key=lambda k: self._failures[k][-1])
                del self._failures[oldest]
            self._failures.setdefault(key, []).append(time.monotonic())

    def reset(self, username: str) -> None:
        with self._lock:
            self._failures.pop(username.strip().lower(), None)


class AuthService:
    def __init__(self) -> None:
        # Due contatori, due domande. La coppia username+origine risponde a
        # "questo client sta provando le password di QUESTO utente?": chi
        # conosce uno username non puo' piu' tenerne fuori il titolare, perche'
        # esaurisce il budget della SUA coppia e quella del titolare resta
        # intatta. Il contatore per sola origine risponde a "questo client sta
        # provando TUTTI gli username?", che la chiave composta da sola non
        # vedrebbe (ogni username nuovo azzererebbe il conto).
        self._throttle = LoginThrottle()
        self._ip_throttle = LoginThrottle(max_failures=_LOGIN_IP_MAX_FAILURES)

    @staticmethod
    def _pair_key(username: str, client_ip: str) -> str:
        return f"{username.strip().lower()}|{client_ip}"

    def needs_setup(self) -> bool:
        return count_users() == 0

    def setup_initial_admin(self, payload: SetupRequest) -> UserPublic:
        """Crea l'utente principale: consentito solo a database utenti vuoto."""
        password_hash = hash_password(payload.password)
        with transaction():
            if not self.needs_setup():
                raise ConflictError(
                    "Il setup iniziale è già stato completato: gli utenti vanno creati dall'utente principale.",
                    code="setup_completed",
                )
            user = insert_user(
                username=payload.username,
                password_hash=password_hash,
                role="admin",
                display_name=payload.display_name,
                can_delete=True,
            )
        return user_public(user)

    def login(
        self,
        username: str,
        password: str,
        client_ip: str = "",
        user_agent: str | None = None,
    ) -> tuple[UserPublic, str]:
        """Verifica le credenziali e apre una sessione. Ritorna (utente, token)."""
        pair_key = self._pair_key(username, client_ip)
        self._throttle.check(pair_key)
        self._ip_throttle.check(client_ip)

        user = get_user_by_username(username)
        if user is None:
            # Confronto comunque contro un hash fittizio per uniformare i tempi.
            verify_password(password, _dummy_hash())
            self._record_failure(pair_key, client_ip)
            raise AuthenticationError("Credenziali non valide.")

        if not verify_password(password, str(user["password_hash"])):
            self._record_failure(pair_key, client_ip)
            raise AuthenticationError("Credenziali non valide.")

        if not user["is_active"]:
            raise AuthenticationError(
                "Utente disabilitato: contatta l'utente principale."
            )
        if user.get("managed_by"):
            # La password di un profilo gestito non verifica mai; questo e' il
            # secondo lucchetto, se un giorno qualcuno gliene impostasse una.
            self._record_failure(pair_key, client_ip)
            raise AuthenticationError("Credenziali non valide.")

        # Il successo azzera la coppia, non il contatore d'origine: quello
        # decade da solo con la finestra, e un accesso riuscito non deve
        # ripulire la fedina di chi stava spruzzando tentativi.
        self._throttle.reset(pair_key)
        purge_expired_sessions()

        token = secrets.token_urlsafe(32)
        insert_session(
            hash_token(token), str(user["id"]), _session_expiry(), user_agent
        )
        return user_public(user), token

    def _record_failure(self, pair_key: str, client_ip: str) -> None:
        self._throttle.record_failure(pair_key)
        self._ip_throttle.record_failure(client_ip)

    def logout(self, token: str | None) -> None:
        if token:
            delete_session(hash_token(token))

    def resolve_session(self, token: str | None) -> SessionIdentity:
        """Chi ha fatto login, per chi sta lavorando, e se la sessione e' stata estesa."""
        user, renewed, acting_user_id = self._authenticate(token)
        return SessionIdentity(
            user=user,
            acting_as=acting_profile(user, acting_user_id),
            renewed=renewed,
        )

    def _authenticate(self, token: str | None) -> tuple[UserPublic, bool, str | None]:
        if not token:
            raise AuthenticationError("Autenticazione richiesta.")

        token_hash = hash_token(token)
        user = get_session_user(token_hash)
        if user is None:
            raise AuthenticationError(
                "Sessione scaduta o non valida: effettua di nuovo il login."
            )
        if not user["is_active"]:
            delete_session(token_hash)
            raise AuthenticationError(
                "Utente disabilitato: contatta l'utente principale."
            )

        renewed = self._renew_if_needed(token_hash, str(user["session_expires_at"]))
        if not renewed:
            _mark_used_if_stale(token_hash, user.get("session_last_used_at"))
        return user_public(user), renewed, user.get("session_acting_user_id")

    def _renew_if_needed(self, token_hash: str, expires_at: str) -> bool:
        # Rinnovo "sliding": estende la sessione quando resta meno di metà TTL,
        # evitando una scrittura su database a ogni richiesta.
        try:
            expiry = datetime.fromisoformat(expires_at)
        except ValueError:
            return False
        remaining = expiry - _now()
        if remaining < timedelta(hours=settings.session_ttl_hours / 2):
            touch_session(token_hash, _session_expiry())
            return True
        return False


#: Ogni quanto si riscrive l'ultimo uso di una sessione: abbastanza spesso da
#: dire "adesso" o "un'ora fa" nel profilo, non a ogni richiesta.
_LAST_USED_RESOLUTION = timedelta(minutes=5)


def _mark_used_if_stale(token_hash: str, last_used_at: object) -> None:
    try:
        last_used = datetime.fromisoformat(str(last_used_at))
    except ValueError:
        last_used = None
    if last_used is not None and last_used.tzinfo is None:
        last_used = last_used.replace(tzinfo=UTC)
    if last_used is None or _now() - last_used >= _LAST_USED_RESOLUTION:
        mark_session_used(token_hash)


@dataclass(frozen=True)
class SessionIdentity:
    user: UserPublic
    acting_as: UserPublic | None
    renewed: bool

    @property
    def effective(self) -> UserPublic:
        """Il proprietario dei dati che la richiesta legge e scrive."""
        return self.acting_as or self.user


def acting_profile(user: UserPublic, acting_user_id: str | None) -> UserPublic | None:
    """Il profilo per cui la sessione lavora, se e' ancora lecito.

    Solo l'utente principale lavora per altri, e solo per i profili che gestisce
    e che sono attivi. Un riferimento non piu' valido non e' un errore: la
    sessione torna semplicemente al suo titolare.
    """
    if not acting_user_id or user.role != "admin":
        return None
    profile = get_user_by_id(acting_user_id)
    if profile is None or profile.get("managed_by") != user.id:
        return None
    if not profile["is_active"]:
        return None
    return user_public(profile)


def user_public(user: dict[str, Any]) -> UserPublic:
    return UserPublic(
        id=str(user["id"]),
        username=str(user["username"]),
        display_name=user.get("display_name"),
        role=str(user["role"]),  # type: ignore[arg-type]
        can_delete=bool(user["can_delete"]),
        crypto_enabled=bool(user.get("crypto_enabled")),
        api_tokens_enabled=bool(user.get("api_tokens_enabled")),
        is_active=bool(user["is_active"]),
        managed_by=user.get("managed_by"),
        last_seen_version=user.get("last_seen_version"),
        created_at=str(user["created_at"]),
        updated_at=str(user["updated_at"]),
    )
