"""Limite alla dimensione del body delle richieste.

Non c'e' un reverse proxy davanti a uvicorn, quindi il limite va messo qui:
senza, un client autenticato puo' spedire un JSON o un CSV da centinaia di MB
e mangiarsi la memoria del container. Il controllo e' doppio: il Content-Length
dichiarato viene rifiutato subito, e il conteggio dei chunk copre i client che
non lo dichiarano (trasferimento chunked).
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

MAX_BODY_BYTES = 10 * 1024 * 1024

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]


class BodyLimitMiddleware:
    def __init__(self, app: Any, max_body_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Il file (massimo 10 MiB) viaggia in JSON base64, con overhead 4/3.
        limit = self.max_body_bytes
        if scope.get("method") == "POST" and re.fullmatch(
            r"/api/portfolios/[^/]+/imports", scope.get("path", "")
        ):
            limit = (limit * 4 + 2) // 3 + 4096
        declared = _declared_content_length(scope)
        if declared is not None and declared > limit:
            await _send_too_large(send)
            return

        received = 0
        response_started = False

        async def limited_receive() -> dict[str, Any]:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLarge()
            return message

        async def tracking_send(message: dict[str, Any]) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _BodyTooLarge:
            # Se la risposta e' gia' partita non si puo' piu' cambiare status:
            # si lascia cadere la connessione.
            if not response_started:
                await _send_too_large(send)


class _BodyTooLarge(Exception):
    pass


def _declared_content_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers", []):
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


async def _send_too_large(send: Send) -> None:
    body = json.dumps(
        {"detail": "Richiesta troppo grande: il body supera il limite consentito."}
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
