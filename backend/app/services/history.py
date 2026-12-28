"""Registro e comandi transazionali della cronologia personale.

I servizi di dominio forniscono autorizzazione e mutazione come callback:
entrambe sono eseguite sotto lo stesso BEGIN IMMEDIATE del registro. Il callback
di mutazione deve rilevare i no-op PRIMA di rigenerare timestamp o ID.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic
from typing import Any, Literal, Protocol

from app.core.diagnostics import diagnostics
from app.db import history as db
from app.db.connection import get_connection, read_snapshot, transaction
from app.db.users import get_user_by_id
from app.schemas.auth import UserPublic
from app.schemas.history import (
    HistoryAction,
    HistoryLimits,
    HistoryMutationResponse,
    HistoryResources,
    HistoryState,
    HistoryUnavailable,
)
from app.services.errors import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ServiceError,
)

Direction = Literal["undo", "redo"]


def action_images(action: dict, direction: Direction) -> tuple[Any, Any]:
    """(com'e' adesso, come deve tornare) secondo l'azione registrata e il verso."""
    before, after = json.loads(action["before_json"]), json.loads(action["after_json"])
    return (after, before) if direction == "undo" else (before, after)


class HistoryHandler(Protocol):
    """Gestore interno esplicito, mai scelto o configurato dal client.

    check e' in sola lettura: verifica proprieta', immagine attesa, dipendenze
    e validazioni del dominio. apply ripristina gli ID originali e ricostruisce
    gli effetti nella connessione corrente, senza provider o API di creazione.
    Le immagini JSON sono gia' protette dal controllo payload_version.
    """

    def check(self, user_id: str, action: dict, direction: Direction) -> None: ...

    def apply(self, user_id: str, action: dict, direction: Direction) -> None: ...


@dataclass(frozen=True)
class MutationResult:
    response: Any
    status_code: int = 200
    action: db.ActionDraft | None = None
    # Solo scritture effettive fuori copertura su conti/portafogli/modelli.
    invalidate_history: bool = False


@dataclass(frozen=True)
class MutationResponse:
    response: Any
    status_code: int
    replayed: bool = False


@dataclass
class _CommandDiagnostic:
    # Solo metadati del comando corrente, mai condivisi fra richieste.
    kind: str | None = None
    replayed: bool = False


def request_fingerprint(
    method: str, path: str, body: Any, expected_revision: int | None
) -> str:
    request = [method.upper(), path, body, expected_revision]
    return hashlib.sha256(db.encode(request).encode("utf-8")).hexdigest()


def record_external_change(user_id: str) -> None:
    """Solo dopo una scrittura effettiva fuori copertura, nella sua transazione."""
    with get_connection() as connection:
        from app.services.tax.accounting import synchronize_user

        synchronize_user(user_id)
        now = db.utc_now()
        db.cleanup_user(connection, user_id, now)
        db.invalidate_redo(connection, user_id, now)


class HistoryService:
    def __init__(self, handlers: dict[str, HistoryHandler] | None = None):
        # Nessun gestore viene abilitato prima della relativa integrazione.
        self.handlers = dict(handlers or {})

    @staticmethod
    def _current_user(user_id: str) -> UserPublic:
        row = get_user_by_id(user_id)
        if row is None or not row["is_active"]:
            raise AuthenticationError("Sessione non valida. Accedi nuovamente.")
        return UserPublic(**row)

    @classmethod
    def authorize_mutation(cls, user_id: str, *, delete: bool = False) -> None:
        user = cls._current_user(user_id)
        if delete and user.role != "admin" and not user.can_delete:
            raise AuthorizationError("Non sei abilitato alla cancellazione.")

    @staticmethod
    def _next_actions(rows: list[dict]) -> tuple[dict | None, dict | None]:
        undo = next((row for row in reversed(rows) if row["applied"]), None)
        redo = next((row for row in rows if not row["applied"]), None)
        return undo, redo

    @staticmethod
    def _public_action(row: dict | None) -> HistoryAction | None:
        if row is None:
            return None
        return HistoryAction(
            id=row["id"],
            kind=row["kind"],
            operation=row["operation"],
            label=row["label"],
            created_at=row["created_at"],
            state="applied" if row["applied"] else "undone",
            resources=HistoryResources.model_validate(
                json.loads(row["resources_json"])
            ),
        )

    def _check(
        self, user: UserPublic, row: dict, direction: Direction
    ) -> HistoryHandler:
        if row["payload_version"] != db.PAYLOAD_VERSION:
            raise ConflictError(
                "Versione dei dati di recupero non supportata da questa versione dell'app.",
                code="history_state_conflict",
            )
        # L'eccezione riguarda soltanto undo di un proprio inserimento;
        # redo di una cancellazione richiede sempre il permesso corrente.
        if (
            direction == "redo"
            and row["operation"] == "delete"
            and user.role != "admin"
            and not user.can_delete
        ):
            raise AuthorizationError(
                "Non sei abilitato a ripetere questa cancellazione."
            )
        handler = self.handlers.get(row["kind"])
        if handler is None:
            raise ConflictError(
                "Il recupero di questo tipo di azione non è ancora disponibile.",
                code="history_state_conflict",
            )
        handler.check(user.id, row, direction)
        return handler

    def _unavailable(
        self,
        user: UserPublic,
        row: dict | None,
        direction: Direction,
    ) -> HistoryUnavailable | None:
        if row is None:
            return HistoryUnavailable(
                code="history_empty", message="Nessuna azione disponibile."
            )
        try:
            self._check(user, row, direction)
        except ConflictError as error:
            return HistoryUnavailable(code=error.code, message=str(error))
        except AuthorizationError as error:
            return HistoryUnavailable(code="forbidden", message=str(error))
        except NotFoundError as error:
            return HistoryUnavailable(code="not_found", message=str(error))
        return None

    def _state(self, connection: sqlite3.Connection, user: UserPublic) -> HistoryState:
        rows = db.list_actions(connection, user.id)
        undo, redo = self._next_actions(rows)
        undo_unavailable = self._unavailable(user, undo, "undo")
        redo_unavailable = self._unavailable(user, redo, "redo")
        return HistoryState(
            revision=db.revision(connection, user.id),
            can_undo=undo_unavailable is None,
            can_redo=redo_unavailable is None,
            undo_action=self._public_action(undo),
            redo_action=self._public_action(redo),
            undo_unavailable=undo_unavailable,
            redo_unavailable=redo_unavailable,
            limits=HistoryLimits(
                max_actions=db.MAX_ACTIONS, retention_days=db.RETENTION_DAYS
            ),
            actions=[self._public_action(row) for row in reversed(rows)],
        )

    def get(self, user_id: str) -> HistoryState:
        # Di solito non c'è niente da pulire (ogni scrittura pulisce già): lo
        # stato si legge senza il lock di scrittura, così una pagina che lo
        # chiede non resta in coda dietro un'operazione lunga fino all'errore.
        with read_snapshot() as connection:
            user = self._current_user(user_id)
            rows = db.list_actions(connection, user_id)
            if not db.expired_actions(rows, db.utc_now()):
                return self._state(connection, user)
        with transaction() as connection:
            user = self._current_user(user_id)
            db.cleanup_user(connection, user_id, db.utc_now())
            return self._state(connection, user)

    def command(
        self,
        user_id: str,
        command: Literal["undo", "redo", "clear"],
        *,
        expected_revision: int,
        idempotency_key: str,
        action_id: str | None = None,
    ) -> HistoryMutationResponse:
        """Valida e applica un comando; un conflitto non esegue altri comandi.

        I fallimenti di precondizione committano soltanto la pulizia delle voci
        scadute. Gli errori durante apply o la scrittura della ricevuta causano
        invece rollback dell'intera transazione, inclusi gli effetti derivati.
        """
        start = monotonic()
        outcome = "failed"
        diagnostic = _CommandDiagnostic()
        try:
            response = self._command(
                user_id,
                command,
                expected_revision=expected_revision,
                idempotency_key=idempotency_key,
                action_id=action_id,
                diagnostic=diagnostic,
            )
            outcome = "replayed" if diagnostic.replayed else "ok"
            return response
        except ConflictError as error:
            outcome = error.code
            raise
        except AuthorizationError:
            outcome = "forbidden"
            raise
        except AuthenticationError:
            outcome = "unauthenticated"
            raise
        except NotFoundError:
            outcome = "not_found"
            raise
        finally:
            diagnostics.emit(
                "history.command",
                operation=command,
                identifier=diagnostic.kind,
                status=outcome,
                duration_ms=round((monotonic() - start) * 1000, 2),
            )

    def _command(
        self,
        user_id: str,
        command: Literal["undo", "redo", "clear"],
        *,
        expected_revision: int,
        idempotency_key: str,
        action_id: str | None,
        diagnostic: _CommandDiagnostic,
    ) -> HistoryMutationResponse:
        if command not in ("undo", "redo", "clear"):
            raise ValueError("Comando cronologia sconosciuto.")
        self._validate_key(idempotency_key)
        if idempotency_key is None:
            raise ServiceError("Il comando richiede una chiave di idempotenza.")
        body = {"expected_revision": expected_revision}
        if command != "clear":
            body["action_id"] = action_id
        fingerprint = request_fingerprint(
            "POST", f"/api/history/{command}", body, expected_revision
        )
        failure = None
        with transaction() as connection:
            user = self._current_user(user_id)
            now = db.utc_now()
            # Leggere esclusivamente nell'ambito dell'utente autenticato. Il tipo
            # resta disponibile anche se controlli, apply o commit falliscono.
            row = db.get_action(connection, user_id, action_id) if action_id else None
            if row is not None:
                diagnostic.kind = row["kind"]
            receipt = db.get_receipt(connection, user_id, idempotency_key, now)
            if receipt is not None:
                self._check_fingerprint(receipt, fingerprint)
                db.cleanup_user(connection, user_id, now)
                diagnostic.replayed = True
                return HistoryMutationResponse.model_validate_json(
                    receipt["response_json"]
                )

            # Leggere prima della pulizia permette di distinguere un'azione appena
            # scaduta da un ID inesistente, sempre nell'ambito dell'utente.
            db.cleanup_user(connection, user_id, now)
            handler = None
            try:
                if command != "clear":
                    if row is None:
                        raise NotFoundError("Azione non trovata.")
                    if row["created_at"] <= db.timestamp(
                        now - timedelta(days=db.RETENTION_DAYS)
                    ):
                        raise ConflictError(
                            "L'azione è scaduta.", code="history_expired"
                        )
                if expected_revision != db.revision(connection, user_id):
                    raise ConflictError(
                        "La cronologia è cambiata. Aggiorna i dati prima di riprovare.",
                        code="history_changed",
                    )
                if command != "clear":
                    undo, redo = self._next_actions(
                        db.list_actions(connection, user_id)
                    )
                    expected = undo if command == "undo" else redo
                    if expected is None or expected["id"] != action_id:
                        raise ConflictError(
                            "Questa non è più la prossima azione disponibile.",
                            code="history_changed",
                        )
                    handler = self._check(user, row, command)
            except (ConflictError, AuthorizationError, NotFoundError) as error:
                failure = error

            if failure is None:
                resources = HistoryResources()
                if command == "clear":
                    db.clear_actions(connection, user_id, now)
                else:
                    handler.apply(user_id, row, command)
                    from app.services.tax.accounting import synchronize_user

                    synchronize_user(user_id)
                    db.set_applied(
                        connection, user_id, action_id, command == "redo", now
                    )
                    resources = HistoryResources.model_validate(
                        json.loads(row["resources_json"])
                    )
                response = HistoryMutationResponse(
                    state=self._state(connection, user), resources=resources
                )
                db.insert_receipt(
                    connection,
                    user_id,
                    idempotency_key,
                    fingerprint,
                    200,
                    response.model_dump(mode="json"),
                    now,
                )
        if failure is not None:
            raise failure
        return response

    @staticmethod
    def _validate_key(key: str | None) -> None:
        if key is not None and (not key.strip() or len(key) > 200):
            raise ServiceError("Chiave di idempotenza non valida.")

    @staticmethod
    def _check_fingerprint(receipt: dict, fingerprint: str) -> None:
        if receipt["fingerprint"] != fingerprint:
            raise ConflictError(
                "Chiave di idempotenza già usata per una richiesta diversa.",
                code="idempotency_key_reused",
            )

    def run_mutation(
        self,
        user_id: str,
        *,
        method: str,
        path: str,
        body: Any,
        authorize: Callable[[], None],
        mutate: Callable[[], MutationResult],
        idempotency_key: str | None = None,
        expected_revision: int | None = None,
    ) -> MutationResponse:
        """Dati, effetti, registro e ricevuta committano o falliscono insieme.

        authorize verifica l'attore e i permessi correnti, anche sui retry.
        Le verifiche sulle righe da modificare appartengono a mutate: un retry
        di DELETE deve poter ritrovare la ricevuta dopo la scomparsa della riga.
        Nessuna callback puo' eseguire I/O esterno o commit indipendenti.
        """
        self._validate_key(idempotency_key)
        fingerprint = request_fingerprint(method, path, body, expected_revision)
        with transaction() as connection:
            authorize()
            now = db.utc_now()
            receipt = (
                db.get_receipt(connection, user_id, idempotency_key, now)
                if idempotency_key is not None
                else None
            )
            if receipt is not None:
                self._check_fingerprint(receipt, fingerprint)
                db.cleanup_user(connection, user_id, now)
                return MutationResponse(
                    json.loads(receipt["response_json"]), receipt["status_code"], True
                )
            db.cleanup_user(connection, user_id, now)
            if expected_revision is not None and expected_revision != db.revision(
                connection, user_id
            ):
                raise ConflictError(
                    "La cronologia è cambiata. Aggiorna i dati prima di riprovare.",
                    code="history_changed",
                )
            result = mutate()
            from app.services.tax.accounting import synchronize_user

            synchronize_user(user_id)
            if not 200 <= result.status_code < 300:
                raise ValueError("Una mutazione fallita deve sollevare un'eccezione.")
            # Convalida anche senza chiave: nessun commit di risposte non serializzabili.
            db.encode(result.response)
            if result.action is not None:
                if result.invalidate_history:
                    raise ValueError("Una modifica registrata non è fuori copertura.")
                db.append_action(connection, user_id, result.action, now)
            elif result.invalidate_history:
                db.invalidate_redo(connection, user_id, now)
            if idempotency_key is not None:
                db.insert_receipt(
                    connection,
                    user_id,
                    idempotency_key,
                    fingerprint,
                    result.status_code,
                    result.response,
                    now,
                )
            return MutationResponse(result.response, result.status_code)
