"""ASGI correlation stays alive until the streaming response finishes."""

import asyncio
import re
import time
from uuid import uuid4

from app.core.diagnostics import (
    collection,
    diagnostic_context,
    diagnostics,
    request_id,
    route_template,
)


class DiagnosticMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        reference = uuid4().hex
        token = request_id.set(reference)
        state = {"warnings": set(), "problems": False}
        collector_token = collection.set(state)
        context_token = diagnostic_context.set({"_http_scope": scope})
        started = time.monotonic()
        sent = False
        completed = False
        cancelled = False
        status = 200

        async def correlated_send(message):
            nonlocal sent, status, completed
            if message["type"] == "http.response.start":
                sent = True
                status = message["status"]
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", reference.encode()))
                if scope.get("path", "").startswith("/api/admin/diagnostics"):
                    headers = [
                        (k, v) for k, v in headers if k.lower() != b"cache-control"
                    ]
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            if message["type"] == "http.response.body" and not message.get(
                "more_body", False
            ):
                completed = True
            await send(message)

        try:
            await self.app(scope, receive, correlated_send)
        except Exception as exc:
            diagnostics.emit(
                "request.failed",
                level="ERROR",
                exc=exc,
                error_code="internal_error",
                interrupted=sent,
            )
            if sent:
                raise
            status = 500
            await correlated_send(
                {
                    "type": "http.response.start",
                    "status": 500,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await correlated_send(
                {
                    "type": "http.response.body",
                    "body": b'{"detail":"Errore interno del server."}',
                }
            )
        except asyncio.CancelledError:
            cancelled = True
            diagnostics.emit("request.cancelled", level="INFO", interrupted=True)
            raise
        finally:
            if not completed and not cancelled:
                diagnostics.emit(
                    "request.interrupted", level="WARNING", interrupted=True
                )
            if not scope.get("path", "").startswith(
                ("/api/admin/diagnostics", "/api/diagnostics/")
            ):
                route = scope.get("route")
                path = scope.get("path", "")
                template = re.sub(r"\{[^}]+\}", ":id", route_template(scope))
                code = None
                if status == 404:
                    code = (
                        (
                            "api_not_found"
                            if getattr(route, "name", "frontend_spa_fallback")
                            == "frontend_spa_fallback"
                            else "not_found"
                        )
                        if path.startswith("/api/")
                        else "static_not_found"
                    )
                elif status >= 500:
                    code = "http_server_error"
                elif status >= 400:
                    code = "http_client_error"
                if status == 409 and state.get("expected_http"):
                    code = state["expected_http"]
                diagnostics.emit(
                    "request.completed",
                    level="INFO"
                    if state["problems"]
                    or (status == 409 and state.get("expected_http"))
                    else "ERROR"
                    if status >= 500
                    else "WARNING"
                    if status >= 400
                    else "DEBUG",
                    route=template,
                    method=scope.get("method"),
                    resource_kind="api" if path.startswith("/api/") else "static",
                    error_code=code,
                    operation=getattr(route, "name", "http"),
                    http_status=status,
                    duration_ms=round((time.monotonic() - started) * 1000),
                )
            request_id.reset(token)
            collection.reset(collector_token)
            diagnostic_context.reset(context_token)
