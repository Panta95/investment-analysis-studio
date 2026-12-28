"""Registro delle scritture fatte con un token personale.

get_current_user lascia in request.state (che vive nello scope ASGI) l'id del
token, l'area e il tipo dell'operazione: finita la risposta, se l'operazione
scrive, se ne annotano metodo, percorso, area ed esito. Le letture riuscite
non si annotano; i rifiuti li annota gia' l'autenticazione.
"""

from __future__ import annotations

import logging

from starlette.concurrency import run_in_threadpool

from app.services import api_tokens

logger = logging.getLogger(__name__)


def _has_bearer(scope) -> bool:
    for name, value in scope.get("headers", ()):
        if name == b"authorization":
            return value[:7].lower() == b"bearer "
    return False


class ApiTokenAuditMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not _has_bearer(scope):
            return await self.app(scope, receive, send)

        status_code = 500

        async def recording_send(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, recording_send)
        finally:
            state = scope.get("state", {})
            token_id = state.get("api_token_id")
            if token_id and state.get("api_token_kind") in ("write", "delete"):
                try:
                    await run_in_threadpool(
                        api_tokens.record,
                        str(token_id),
                        scope["method"],
                        scope.get("path", ""),
                        status_code,
                        state.get("api_token_area"),
                    )
                except (
                    Exception
                ):  # pragma: no cover - il registro non blocca la risposta
                    logger.exception("Registro del token non scritto")
