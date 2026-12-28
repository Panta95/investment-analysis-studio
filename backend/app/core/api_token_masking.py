"""Mascheratura delle risposte delle Cripto per i token che la chiedono.

get_current_user lascia in request.state (che vive nello scope ASGI) se il
token maschera gli identificativi. Le risposte JSON e CSV sotto /api/crypto,
export compresi, passano da identifier_masking prima di partire; le altre
risposte non si toccano. Le richieste del browser non passano di qui.
"""

from __future__ import annotations

import json

from app.core.api_token_audit import _has_bearer
from app.services import identifier_masking

PREFIX = "/api/crypto"


def _content_type(headers) -> str:
    for name, value in headers:
        if name.lower() == b"content-type":
            return value.decode("latin-1").lower()
    return ""


def _mask(body: bytes, content_type: str) -> bytes:
    if not body:
        return body
    text = body.decode("utf-8")
    if "json" in content_type:
        masked = identifier_masking.mask_json(json.loads(text))
        return json.dumps(masked, ensure_ascii=False, separators=(",", ":")).encode()
    return identifier_masking.mask_csv(text).encode("utf-8")


class ApiTokenMaskingMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or not scope.get("path", "").startswith(PREFIX)
            or not _has_bearer(scope)
        ):
            return await self.app(scope, receive, send)

        start: dict | None = None
        content_type = ""
        chunks: list[bytes] = []
        passthrough = False

        async def masking_send(message):
            nonlocal start, content_type, passthrough
            if message["type"] == "http.response.start":
                content_type = _content_type(message.get("headers", ()))
                masked = scope.get("state", {}).get("api_token_mask")
                if not masked or not (
                    "json" in content_type or "text/csv" in content_type
                ):
                    passthrough = True
                    await send(message)
                    return
                start = message
                return
            if message["type"] != "http.response.body" or passthrough:
                await send(message)
                return
            chunks.append(message.get("body", b""))
            if message.get("more_body"):
                return
            body = _mask(b"".join(chunks), content_type)
            assert start is not None
            headers = [
                (name, value)
                for name, value in start.get("headers", ())
                if name.lower() != b"content-length"
            ]
            headers.append((b"content-length", str(len(body)).encode()))
            await send({**start, "headers": headers})
            await send({"type": "http.response.body", "body": body})

        await self.app(scope, receive, masking_send)
