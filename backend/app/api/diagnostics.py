"""Admin-only diagnostics; status reads never initialize a provider/browser."""

import json
import platform
import time
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.deps import require_admin
from app.core.config import installed_commit
from app.core.diagnostics import diagnostics
from app.services.imports.parsers import (
    DIRECTA_PARSER_VERSION,
    PARSER_VERSION,
    ZURICH_PARSER_VERSION,
)
from app.services.morningstar_session import morningstar_session_cache_info
from app.version import APP_VERSION

router = APIRouter(prefix="/admin/diagnostics", dependencies=[Depends(require_admin)])


def system_status():
    commit = installed_commit()
    try:
        mstarpy = version("mstarpy")
    except PackageNotFoundError:
        mstarpy = None
    packages = {}
    for package in ("pypdf", "openpyxl"):
        try:
            packages[package] = version(package)
        except PackageNotFoundError:
            packages[package] = None
    cache = morningstar_session_cache_info()
    from app.services.morningstar_prices import status as price_status

    return {
        "app_version": APP_VERSION,
        "commit": commit,
        "python": platform.python_version(),
        "architecture": platform.machine(),
        "parser": f"{PARSER_VERSION}, {DIRECTA_PARSER_VERSION}, {ZURICH_PARSER_VERSION}",
        **packages,
        "mstarpy": mstarpy,
        "uptime_seconds": round(time.monotonic() - diagnostics.started),
        "debug_active": diagnostics.active(),
        "expires_at": diagnostics.expires_at,
        "persistent": diagnostics.writable,
        "morningstar_session": {
            k: cache.get(k)
            for k in ("status", "created_at", "age_hours", "max_age_hours")
        },
        "morningstar_prices": price_status(),
        "providers": diagnostics.provider_outcomes(),
    }


@router.get("/status")
def status():
    return system_status()


class DebugRequest(BaseModel):
    action: Literal["start", "extend", "stop"]


@router.post("/debug")
def debug(payload: DebugRequest):
    diagnostics.debug(payload.action)
    return system_status()


def event_filters(
    since: datetime | None = None,
    until: datetime | None = None,
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] | None = None,
    provider: str | None = Query(None, max_length=40),
    reference: str | None = Query(None, max_length=80),
    category: Literal["imports", "browser", "backend", "providers", "data"]
    | None = None,
    group: str | None = Query(None, max_length=32, pattern=r"^[a-f0-9]{32}$"),
):
    def utc(value):
        if value is None:
            return None
        return value.replace(tzinfo=value.tzinfo or UTC).astimezone(UTC).isoformat()

    return dict(
        since=utc(since),
        until=utc(until),
        level=level,
        provider=provider,
        reference=reference,
        category=category,
        group=group,
    )


@router.get("/events")
def events(
    filters: dict = Depends(event_filters),
    before: str | None = Query(None, max_length=120),
    limit: int = Query(100, ge=1, le=200),
):
    return diagnostics.events(**filters, before=before, limit=limit)


@router.get("/issues")
def issues(
    filters: dict = Depends(event_filters),
    before: str | None = Query(None, max_length=120),
    limit: int = Query(100, ge=1, le=200),
):
    return diagnostics.issues(**filters, before=before, limit=limit)


@router.get("/export")
def export(filters: dict = Depends(event_filters)):
    # Bounded export; communicate truncation rather than silently losing history.
    selected = diagnostics.events(**filters, limit=2000)
    summary = diagnostics.issues(**filters, limit=2000)
    summary["truncated"] = summary["truncated"] or summary["next_cursor"] is not None
    summary["max_exported_groups"] = 2000
    report = {
        "schema_version": 2,
        "generated_at": datetime.now(UTC).isoformat(),
        "system": system_status(),
        "filters": filters,
        "issue_summary": summary,
        "events": selected["events"],
        "truncated": selected["next_cursor"] is not None,
        "max_events": 2000,
    }
    return Response(
        json.dumps(report, ensure_ascii=False),
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="diagnostica.json"',
            "Cache-Control": "no-store",
        },
    )
