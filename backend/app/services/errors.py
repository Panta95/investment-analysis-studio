from __future__ import annotations


class ServiceError(Exception):
    """Errore applicativo imputabile alla richiesta del client (HTTP 400)."""


class ConflictError(ServiceError):
    """Conflitto applicativo risolvibile o da mostrare al client (HTTP 409)."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        context: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.context = context or {}


class NotFoundError(ServiceError):
    """Risorsa richiesta inesistente (HTTP 404)."""


class AuthenticationError(ServiceError):
    """Credenziali assenti o non valide (HTTP 401)."""


class AuthorizationError(ServiceError):
    """Utente autenticato ma senza i permessi richiesti (HTTP 403).

    `code`, se c'e', distingue un rifiuto che il client tratta a parte (per
    esempio l'accesso dell'assistente in pausa)."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class TooManyAttemptsError(ServiceError):
    """Troppi tentativi falliti in poco tempo (HTTP 429)."""


class MarketDataError(ServiceError):
    """Analisi, ricerca o download dei prezzi non riusciti (HTTP 400).

    `error_code` distingue i guasti dei provider (`provider_error_code`)."""

    def __init__(self, message: str, *, error_code: str | None = None):
        super().__init__(message)
        self.error_code = error_code
