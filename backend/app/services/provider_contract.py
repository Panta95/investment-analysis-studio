"""Capacità e categorie di errore condivise dai provider."""

from __future__ import annotations

import socket
from dataclasses import dataclass
from typing import Literal

import requests

ProviderErrorCode = Literal[
    "network",
    "timeout",
    "authentication",
    "rate_limit",
    "not_found",
    "empty_data",
    "invalid_data",
    "unsupported",
    "provider_error",
]


@dataclass(frozen=True)
class ProviderCapabilities:
    search: bool
    history: bool = True
    total_return: bool = False
    profile: bool = True
    current_quote: bool = False
    holdings: bool = False
    browser_session: bool = False


class ProviderFailure(Exception):
    def __init__(
        self,
        message: str,
        *,
        code: ProviderErrorCode = "provider_error",
        http_status: int | None = None,
    ):
        super().__init__(message)
        self.error_code = code
        #: Lo stato HTTP del fornitore, per la diagnostica (il messaggio non ci va).
        self.http_status = http_status


def upstream_status(error: BaseException | None) -> int | None:
    """Lo stato HTTP con cui ha risposto il fornitore, lungo la catena delle cause.

    Viene dall'attributo `http_status` delle eccezioni dei provider o dalla
    `response` delle eccezioni di requests e simili.
    """
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        status = getattr(error, "http_status", None)
        if status is None:
            status = getattr(getattr(error, "response", None), "status_code", None)
        if isinstance(status, int) and not isinstance(status, bool):
            if 100 <= status <= 599:
                return status
        error = error.__cause__ or (
            None if error.__suppress_context__ else error.__context__
        )
    return None


def provider_error_code(error: BaseException) -> ProviderErrorCode:
    """Conserva gli errori tipizzati attraverso i wrapper di servizio."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        code = getattr(error, "error_code", None)
        if code and code != "provider_error":
            return code
        response = getattr(error, "response", None)
        status = getattr(response, "status_code", None)
        if status in (202, 401, 403):
            return "authentication"
        if status == 429:
            return "rate_limit"
        if status == 404:
            return "not_found"
        if isinstance(error, (requests.Timeout, TimeoutError)):
            return "timeout"
        if isinstance(
            error, (requests.ConnectionError, ConnectionError, socket.gaierror)
        ):
            return "network"
        # Classi dei trasporti opzionali senza importare/inizializzare browser.
        name = type(error).__name__
        if name == "JSONDecodeError":
            return "invalid_data"
        if name in {"TimeoutException", "ReadTimeout", "ConnectTimeout"}:
            return "timeout"
        if name in {"YFRateLimitError"}:
            return "rate_limit"
        if name in {"ConnectionError", "DNSError", "ProxyError"}:
            return "network"
        error = error.__cause__
    return "provider_error"
