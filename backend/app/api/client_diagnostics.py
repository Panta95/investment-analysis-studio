"""Authenticated, bounded browser telemetry without free text or document data."""

import threading
import time
from collections import OrderedDict, deque
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_current_user
from app.core.diagnostics import diagnostics
from app.schemas.auth import UserPublic

router = APIRouter(prefix="/diagnostics")
_lock = threading.Lock()
_limits: OrderedDict[str, deque] = OrderedDict()


class ClientEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: Literal[
        "render",
        "exception",
        "rejection",
        "network",
        "response",
        "handled",
        "warning",
        "http",
    ]
    route: str = Field(max_length=120, pattern=r"^[A-Za-z0-9_/:.-]*$")
    error_type: Literal[
        "Error", "TypeError", "RangeError", "ReferenceError", "SyntaxError", "Unknown"
    ] = "Unknown"
    line: int | None = Field(None, ge=0, le=10000000)
    column: int | None = Field(None, ge=0, le=10000000)
    # Only a built asset basename, never a URL or exception message.
    source: str | None = Field(
        None, max_length=100, pattern=r"^[A-Za-z0-9_.-]+\.(?:js|tsx?)$"
    )
    reference: str | None = Field(None, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    count: int = Field(1, ge=1, le=10000)
    # Solo per "http": lo stato di una risposta che non e' passata dall'app.
    http_status: int | None = Field(None, ge=100, le=599)


class ClientEvents(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[ClientEvent] = Field(min_length=1, max_length=20)


@router.post("/client-events", status_code=204)
def client_events(payload: ClientEvents, user: UserPublic = Depends(get_current_user)):
    now = time.monotonic()
    with _lock:
        queue = _limits.setdefault(user.id, deque())
        _limits.move_to_end(user.id)
        while len(_limits) > 1000:
            _limits.popitem(last=False)
        while queue and queue[0] <= now - 60:
            queue.popleft()
        if len(queue) + len(payload.events) > 60:
            raise HTTPException(429, "Troppe segnalazioni diagnostiche.")
        queue.extend([now] * len(payload.events))
    for event in payload.events:
        diagnostics.emit(
            "client." + event.event,
            level="WARNING"
            if event.event == "warning"
            or (event.event == "http" and (event.http_status or 500) < 500)
            else "ERROR",
            route=event.route,
            error_type=event.error_type,
            line=event.line,
            column=event.column,
            identifier=event.source,
            related_request_id=event.reference,
            count=event.count,
            http_status=event.http_status,
        )
