"""L'unico punto in cui i lettori (catene ed exchange) toccano la rete.

I test e la prova E2E sostituiscono `request`; il resto dei lettori e' puro.
Gli errori diventano `ReaderError` con i codici comuni dei fornitori
(provider_contract), cosi' la Diagnostica li conta come gli altri.
"""

from __future__ import annotations

from typing import Any

import requests

from app.services.network_env import provider_network_env
from app.services.provider_contract import ProviderFailure

TIMEOUT = 20


class ReaderError(ProviderFailure):
    pass


def request(
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    json: Any = None,
    label: str,
    headers: dict[str, str] | None = None,
) -> Any:
    """Una chiamata JSON; `label` e' il nome del fornitore nei messaggi.

    `headers` serve agli exchange, che firmano ogni richiesta: chi firma passa
    l'URL gia' completo della query, perche' la firma copre il testo esatto.
    """
    try:
        with provider_network_env():
            response = requests.request(
                method,
                url,
                params=params,
                json=json,
                headers={"accept": "application/json", **(headers or {})},
                timeout=TIMEOUT,
            )
    except requests.Timeout as exc:
        raise ReaderError(f"{label} non ha risposto in tempo.", code="timeout") from exc
    except requests.RequestException as exc:
        raise ReaderError(
            f"{label} non raggiungibile: controlla la rete.", code="network"
        ) from exc
    if response.status_code == 429:
        raise ReaderError(
            f"{label}: troppe richieste.",
            code="rate_limit",
            http_status=response.status_code,
        )
    if response.status_code in (401, 403):
        reason = _reason(response)
        raise ReaderError(
            f"{label} ha rifiutato la richiesta{f' ({reason})' if reason else ''}.",
            code="authentication",
            http_status=response.status_code,
        )
    if response.status_code == 404:
        raise ReaderError(
            f"{label}: risorsa non trovata.",
            code="not_found",
            http_status=response.status_code,
        )
    if response.status_code >= 400:
        raise ReaderError(
            f"{label} ha risposto con l'errore {response.status_code}.",
            code="provider_error",
            http_status=response.status_code,
        )
    try:
        return response.json()
    except ValueError as exc:
        raise ReaderError(
            f"{label} ha risposto con dati illeggibili.", code="invalid_data"
        ) from exc


def _reason(response: requests.Response) -> str | None:
    """Il motivo scritto dal fornitore, se lo scrive: «API key doesn't exist»."""
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    reason = body.get("msg") or body.get("retMsg") or body.get("message")
    return str(reason)[:200] if reason else None
