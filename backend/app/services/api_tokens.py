"""Token personali per l'assistente: aree dell'app, pausa, profili gestiti.

Un token vale per le aree scelte alla creazione (patrimonio, import,
strumenti, analisi, fisco, cripto), ciascuna in lettura o in scrittura; la
classificazione delle operazioni sta in api_token_areas. Cancellare e' un
permesso a parte, come agire da amministratore.

Un token lavora sui dati di un solo proprietario, scelto alla creazione:
l'autore o un suo profilo gestito. Sul profilo gestito agisce da utente
normale, senza i permessi da amministratore dell'autore.

Li crea l'amministratore e, se lui lo permette (users.api_tokens_enabled),
un utente secondario per i propri dati: mai con i permessi da amministratore,
e cancella solo se l'utente ha il permesso di cancellare. L'amministratore
vede i token degli altri, li mette in pausa e li revoca, ma non li apre e
del loro registro non vede i percorsi.

Ogni token ha la sua apertura (a tempo o senza scadenza) e funziona solo
mentre e' aperto: in pausa riceve 403 senza essere revocato. Nasce in pausa.
Lo stato si calcola a ogni richiesta, quindi un'apertura a tempo si richiude
da sola.

Del token si conserva solo l'impronta; il testo si mostra una volta, alla
creazione. Prima della prima scrittura di ogni giorno si fa un backup del
database. Il registro annota scritture, backup e richieste rifiutate.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from app.db import api_tokens as tokens_db
from app.db.users import get_user_by_id, list_users
from app.schemas.auth import ApiTokenCreate, UserPublic
from app.services import api_token_areas as areas
from app.services.auth import acting_profile, hash_token, user_public
from app.services.backups import BackupService
from app.services.errors import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ServiceError,
)

#: Si riconosce a colpo d'occhio in un file o in un log.
TOKEN_PREFIX = "ait_"
#: Durate proposte, in giorni.
DURATIONS = (7, 30, 90)
#: Token attivi per utente: ne basta uno per sessione di lavoro.
MAX_ACTIVE = 5
#: Il valore di api_tokens.open_until per «aperto senza scadenza».
OPEN_ALWAYS = "always"
#: Le aperture proposte: a tempo o senza scadenza.
OPEN_CHOICES = ("1h", "2h", "4h", "always")
#: Quanti giorni di registro si mostrano.
ACTIVITY_DAYS = 30
#: Codice del 403 con il token in pausa: il client lo riconosce.
PAUSED_CODE = "api_access_paused"
#: Ogni quanto si riscrive l'ultimo uso, come per le sessioni.
_LAST_USED_RESOLUTION = timedelta(minutes=5)
_TIMED = {"1h": timedelta(hours=1), "2h": timedelta(hours=2), "4h": timedelta(hours=4)}


@dataclass(frozen=True)
class TokenIdentity:
    #: Il proprietario dei dati: l'autore o il suo profilo gestito.
    user: UserPublic
    #: Chi decide i permessi: l'autore, senza ruolo da amministratore se il
    #: token non ha admin_rights.
    permissions: UserPublic
    token_id: str
    area: str
    kind: str
    #: Le risposte delle Cripto arrivano con gli identificativi accorciati.
    mask: bool = True


def _now() -> datetime:
    return datetime.now(UTC)


def _parse(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _state(row: dict[str, Any], now: datetime) -> str:
    if row.get("revoked_at"):
        return "revoked"
    expiry = _parse(row.get("expires_at"))
    if expiry is None or expiry <= now:
        return "expired"
    return "active"


# ------------------------------------------------------------------ accesso


def access_state(open_until: object, now: datetime | None = None) -> dict[str, Any]:
    """In pausa, aperto fino a una data, o aperto senza scadenza."""
    if open_until == OPEN_ALWAYS:
        return {"state": "open", "open_until": None}
    until = _parse(open_until) if open_until else None
    if until is None or until <= (now or _now()):
        return {"state": "paused", "open_until": None}
    return {"state": "timed", "open_until": until.isoformat()}


def summary_access(tokens: list[dict[str, Any]]) -> dict[str, Any]:
    """L'accesso dell'utente nel suo insieme, dai token gia' calcolati da _tokens.

    Aperto senza scadenza se lo e' un token attivo; altrimenti aperto fino
    all'ultima chiusura a tempo; in pausa se nessun token attivo e' aperto.
    Serve all'etichetta in testata e alla vista dell'amministratore.
    """
    states = [token["access"] for token in tokens if token["state"] == "active"]
    if any(state["state"] == "open" for state in states):
        return {"state": "open", "open_until": None}
    timed = [state["open_until"] for state in states if state["state"] == "timed"]
    if timed:
        latest = max(timed, key=lambda value: _parse(value) or _now())
        return {"state": "timed", "open_until": latest}
    return {"state": "paused", "open_until": None}


def access_for(user_id: str) -> dict[str, Any]:
    return summary_access(_tokens(user_id, _now()))


def set_access(user: UserPublic, token_id: str, choice: str | None) -> dict[str, Any]:
    """Apre un token per una durata, senza scadenza, o lo mette in pausa (None)."""
    require_author(user)
    if choice is None:
        value = None
    elif choice == OPEN_ALWAYS:
        value = OPEN_ALWAYS
    elif choice in _TIMED:
        value = (_now() + _TIMED[choice]).isoformat()
    else:
        raise ServiceError("Durata dell'apertura non prevista.")
    token = next(
        (row for row in tokens_db.list_tokens(user.id) if row["id"] == token_id), None
    )
    if token is None:
        raise NotFoundError("Token non trovato.")
    if value is not None and _state(token, _now()) != "active":
        raise ConflictError(
            "Il token è scaduto o revocato: non si apre.", code="api_token_inactive"
        )
    tokens_db.set_open_until(user.id, token_id, value)
    return access_state(value)


def pause_all(user: UserPublic) -> dict[str, Any]:
    """Mette in pausa tutti i token dell'utente."""
    require_author(user)
    tokens_db.pause_all(user.id)
    return access_for(user.id)


# ------------------------------------------------------------------ token


def can_create(user: UserPublic) -> bool:
    """L'amministratore sempre; un altro utente se l'amministratore lo permette."""
    return user.role == "admin" or user.api_tokens_enabled


def require_author(user: UserPublic) -> None:
    if not can_create(user):
        raise AuthorizationError(
            "L'accesso per l'assistente non è attivo per te: chiedilo all'utente"
            " principale."
        )


def _may_delete(user: UserPublic) -> bool:
    return user.role == "admin" or user.can_delete


def _subject(user: UserPublic, subject_user_id: str | None) -> UserPublic:
    """Il proprietario dei dati del token: l'autore o un suo profilo gestito."""
    if not subject_user_id or subject_user_id == user.id:
        return user
    profile = acting_profile(user, subject_user_id)
    if profile is None:
        raise ServiceError(
            "Il token lavora sui tuoi dati o su un profilo che gestisci."
        )
    return profile


def create(user: UserPublic, payload: ApiTokenCreate) -> dict[str, Any]:
    """Un token nuovo: il testo torna qui e non si potra' piu' rileggere."""
    require_author(user)
    if payload.days not in DURATIONS:
        raise ServiceError("Durata non prevista.")
    label = payload.name.strip()
    if not label:
        raise ServiceError("Dai un nome al token.")
    chosen = {area: access for area, access in payload.areas.items() if access}
    if not chosen:
        raise ServiceError("Apri almeno un'area.")
    subject = _subject(user, payload.subject_user_id)
    if "cripto" in chosen and not subject.crypto_enabled:
        raise ServiceError(
            f"La sezione Cripto è spenta per {subject.display_name or subject.username}:"
            " accendila prima, o togli l'area."
        )
    if payload.admin_rights and user.role != "admin":
        raise ServiceError("I permessi da amministratore non sono previsti per te.")
    if payload.can_delete and not _may_delete(user):
        raise ServiceError(
            "Non hai il permesso di cancellare: il token non può averlo."
        )
    if payload.admin_rights and subject.id != user.id:
        raise ServiceError(
            "I permessi da amministratore valgono solo per un token sui tuoi dati."
        )
    if areas.DIAGNOSTICS in chosen:
        if chosen[areas.DIAGNOSTICS] != "read":
            raise ServiceError("La diagnostica si apre solo in lettura.")
        if not payload.admin_rights:
            raise ServiceError(
                "La diagnostica si legge solo con i permessi da amministratore."
            )
    now = _now()
    active = [
        row for row in tokens_db.list_tokens(user.id) if _state(row, now) == "active"
    ]
    if len(active) >= MAX_ACTIVE:
        raise ConflictError(
            f"Hai già {MAX_ACTIVE} token attivi: revocane uno prima di crearne un altro.",
            code="api_token_limit",
        )
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token_id = uuid4().hex[:12]
    tokens_db.insert_token(
        token_id=token_id,
        user_id=user.id,
        subject_user_id=subject.id,
        name=label,
        token_hash=hash_token(token),
        expires_at=(now + timedelta(days=payload.days)).isoformat(),
        areas=chosen,
        can_delete=payload.can_delete,
        admin_rights=payload.admin_rights,
        mask_identifiers=payload.mask_identifiers,
    )
    item = next(row for row in _tokens(user.id, now) if row["id"] == token_id)
    return {"token": token, "item": item}


def _tokens(user_id: str, now: datetime) -> list[dict[str, Any]]:
    result = []
    for row in tokens_db.list_tokens(user_id):
        open_until = row.pop("open_until")
        result.append(
            {**row, "state": _state(row, now), "access": access_state(open_until, now)}
        )
    return result


def list_for(user: UserPublic) -> dict[str, Any]:
    user_id = user.id
    now = _now()
    rows = _tokens(user_id, now)
    since = (now - timedelta(days=ACTIVITY_DAYS)).isoformat()
    return {
        "results": rows,
        "total": len(rows),
        "activity": tokens_db.list_activity(user_id, since),
        # Cosa puo' chiedere il pannello «Nuovo token».
        "allows": {
            "admin_rights": user.role == "admin",
            "can_delete": _may_delete(user),
        },
        "durations": list(DURATIONS),
        "access": summary_access(rows),
        # Le aree della griglia; la diagnostica ha un interruttore suo.
        "areas": [
            {
                "id": area,
                "label": areas.AREA_LABELS[area],
                "default": access,
            }
            for area, access in areas.DEFAULT_ACCESS.items()
        ],
        "max_active": MAX_ACTIVE,
    }


def revoke(user_id: str, token_id: str) -> None:
    if not tokens_db.revoke(user_id, token_id):
        raise NotFoundError("Token non trovato o già revocato.")


def disable(user_id: str) -> int:
    """L'amministratore spegne l'assistente per un utente: token revocati e in pausa.

    Riaccendere non riattiva niente: l'utente crea token nuovi.
    """
    revoked = tokens_db.revoke_all(user_id)
    tokens_db.pause_all(user_id)
    return revoked


# ------------------------------------------------------------------ amministratore


def _other_user(user_id: str) -> dict[str, Any]:
    """Un utente con login che non e' l'amministratore: i suoi token li vede lui."""
    target = get_user_by_id(user_id)
    if target is None or target.get("managed_by") or target["role"] == "admin":
        raise NotFoundError("Utente non trovato.")
    return target


def overview_for_admin() -> dict[str, Any]:
    """L'accesso degli altri utenti: stato, token e registro senza i percorsi.

    Il percorso dice su quali dati ha lavorato il token: resta all'utente.
    """
    now = _now()
    since = (now - timedelta(days=ACTIVITY_DAYS)).isoformat()
    results = []
    for user in list_users():
        if user["role"] == "admin":
            continue
        enabled = bool(user.get("api_tokens_enabled"))
        tokens = _tokens(str(user["id"]), now) if enabled else []
        activity = (
            [
                {**row, "path": None}
                for row in tokens_db.list_activity(str(user["id"]), since)
            ]
            if enabled
            else []
        )
        results.append(
            {
                "user_id": user["id"],
                "username": user["username"],
                "display_name": user.get("display_name"),
                "is_active": bool(user["is_active"]),
                "enabled": enabled,
                "access": summary_access(tokens),
                "tokens": tokens,
                "activity": activity,
            }
        )
    return {"results": results, "total": len(results)}


def pause_for(user_id: str) -> dict[str, Any]:
    """L'amministratore mette in pausa tutti i token di un utente; aprirli no."""
    _other_user(user_id)
    tokens_db.pause_all(user_id)
    return access_for(user_id)


def revoke_for(user_id: str, token_id: str) -> None:
    _other_user(user_id)
    revoke(user_id, token_id)


# ------------------------------------------------------------------ richieste


class _Refused(Exception):
    def __init__(self, error: ServiceError, reason: str, area: str | None) -> None:
        self.error, self.reason, self.area = error, reason, area


def authenticate(token: str, path: str, method: str) -> TokenIdentity:
    """Chi c'e' dietro il token, se e' aperto e l'area lo permette.

    Ogni rifiuto di un token esistente finisce nel registro, letture comprese:
    un token usato mentre e' in pausa si nota.
    """
    if not token.startswith(TOKEN_PREFIX):
        raise AuthenticationError("Token non valido.")
    row = tokens_db.token_by_hash(hash_token(token))
    if row is None:
        raise AuthenticationError("Token non valido.")
    token_id = str(row["token_id"])
    method = method.upper()
    try:
        identity = _authorize(row, path, method)
    except _Refused as refused:
        status = 401 if isinstance(refused.error, AuthenticationError) else 403
        tokens_db.record_activity(
            token_id,
            kind="refused",
            method=method,
            path=path,
            status=status,
            area=refused.area,
            reason=refused.reason,
        )
        raise refused.error from None
    last_used = _parse(row["token_last_used_at"]) if row["token_last_used_at"] else None
    if last_used is None or _now() - last_used >= _LAST_USED_RESOLUTION:
        tokens_db.mark_used(token_id)
    if identity.kind != "read":
        _backup_before_first_write(identity.permissions.id, token_id)
    return identity


def _authorize(row: dict[str, Any], path: str, method: str) -> TokenIdentity:
    now = _now()
    state = _state(
        {"revoked_at": row["token_revoked_at"], "expires_at": row["token_expires_at"]},
        now,
    )
    if state == "revoked":
        raise _Refused(
            AuthenticationError("Token revocato: creane uno nuovo dal profilo."),
            "token revocato",
            None,
        )
    if state == "expired":
        raise _Refused(
            AuthenticationError("Token scaduto: creane uno nuovo dal profilo."),
            "token scaduto",
            None,
        )
    if not row["is_active"]:
        raise _Refused(
            AuthenticationError("Utente disabilitato: contatta l'utente principale."),
            "utente disabilitato",
            None,
        )
    if row["role"] != "admin" and not row.get("api_tokens_enabled"):
        raise _Refused(
            AuthorizationError(
                "L'accesso per l'assistente è spento per questo utente."
            ),
            "assistente spento",
            None,
        )
    if access_state(row.get("token_open_until"), now)["state"] == "paused":
        raise _Refused(
            AuthorizationError(
                "Token in pausa: aprilo dal profilo.",
                code=PAUSED_CODE,
            ),
            "token in pausa",
            None,
        )

    operations = areas.match(method, path)
    if not operations or any(operation.area is None for operation in operations):
        raise _Refused(
            AuthorizationError(
                "Questa richiesta non si fa con un token: solo dal browser."
            ),
            "mai con un token",
            None,
        )
    granted: dict[str, str] = row["token_areas"]
    can_delete = row["token_can_delete"]
    for operation in operations:
        area = str(operation.area)
        label = areas.AREA_LABELS[area]
        access = granted.get(area)
        if access is None:
            raise _Refused(
                AuthorizationError(f"Il token non apre l'area {label}."),
                f"{label} chiusa",
                area,
            )
        if operation.kind != "read" and access != "write":
            raise _Refused(
                AuthorizationError(f"Il token apre l'area {label} in sola lettura."),
                f"{label} in sola lettura",
                area,
            )
        if operation.kind == "delete" and not can_delete:
            raise _Refused(
                AuthorizationError("Il token non può cancellare."),
                "cancellazione non permessa",
                area,
            )

    author = user_public(row)
    subject_id = str(row["token_subject_user_id"])
    if subject_id == author.id:
        owner = author
    else:
        profile = acting_profile(author, subject_id)
        if profile is None:
            raise _Refused(
                AuthorizationError("Il profilo del token non è più disponibile."),
                "profilo non disponibile",
                str(operations[0].area),
            )
        owner = profile
    admin = (
        row["token_admin_rights"] and owner.id == author.id and author.role == "admin"
    )
    permissions = author if admin else author.model_copy(update={"role": "member"})
    kinds = {operation.kind for operation in operations}
    kind = "delete" if "delete" in kinds else "write" if "write" in kinds else "read"
    return TokenIdentity(
        user=owner,
        permissions=permissions,
        token_id=str(row["token_id"]),
        area=str(operations[0].area),
        kind=kind,
        mask=bool(row["token_mask_identifiers"]),
    )


def _backup_before_first_write(user_id: str, token_id: str) -> None:
    """Un backup al giorno, prima della prima scrittura: senza, non si scrive.

    Il giorno vale per l'utente, non per il token: con due token si fa un
    backup solo.
    """
    today = datetime.now().date().isoformat()
    if tokens_db.backup_done(user_id, today):
        return
    try:
        BackupService().create()
    except ServiceError as exc:
        tokens_db.record_activity(
            token_id,
            kind="backup",
            status=500,
            reason=f"Backup prima della prima scrittura di oggi non riuscito: {exc}",
        )
        raise ServiceError(
            f"Prima di scrivere con il token serve un backup, che non è riuscito: {exc}"
        ) from exc
    tokens_db.mark_backup(token_id, today)
    tokens_db.record_activity(
        token_id,
        kind="backup",
        status=200,
        reason="Backup del database prima della prima scrittura di oggi",
    )


def record(
    token_id: str, method: str, path: str, status: int, area: str | None
) -> None:
    tokens_db.record_activity(
        token_id,
        kind="write",
        method=method.upper(),
        path=path,
        status=status,
        area=area,
    )
