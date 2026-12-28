"""Adattatore di sessione isolato, verificato contro mstarpy 11.0.1."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import requests

from app.core.config import settings
from app.core.diagnostics import diagnostics, traced
from app.services.provider_contract import ProviderFailure

CACHE_FILENAME = "morningstar_session_cache.json"


def session_cache_path() -> Path:
    return settings.data_dir / CACHE_FILENAME


def session_cache_max_age_hours() -> float:
    """Oltre questa eta' la sessione salvata si rinnova; 0 vuol dire mai."""
    value = (os.environ.get("MORNINGSTAR_SESSION_CACHE_MAX_AGE_HOURS") or "").strip()
    try:
        return float(value) if value else 12.0
    except ValueError:
        return 12.0


@dataclass(frozen=True)
class SessionCacheFile:
    """Il file della sessione salvata, letto senza aprire il browser.

    `status`: missing, invalid (illeggibile), incomplete (senza cookie o
    User-Agent), expired (piu' vecchio di `max_age_hours`) oppure ok.
    """

    status: str
    created_at: datetime | None = None
    age_hours: float | None = None
    cookies: list[dict[str, Any]] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)


def read_session_cache(cache_path: Path, max_age_hours: float) -> SessionCacheFile:
    if not cache_path.exists():
        return SessionCacheFile("missing")
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        created_at = datetime.fromisoformat(str(payload["created_at_utc"]))
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
    except Exception:  # noqa: BLE001 - cache illeggibile: si rinnova
        return SessionCacheFile("invalid")

    age_hours = (datetime.now(UTC) - created_at).total_seconds() / 3600
    cookies = payload.get("cookies") or []
    headers = payload.get("headers") or {}
    if not cookies or "User-Agent" not in headers:
        status = "incomplete"
    elif max_age_hours > 0 and age_hours > max_age_hours:
        status = "expired"
    else:
        status = "ok"
    return SessionCacheFile(status, created_at, age_hours, cookies, headers)


def morningstar_session_cache_info() -> dict[str, Any]:
    """Stato della cache cookie Morningstar letto da disco, senza aprire browser."""
    cache_path = session_cache_path()
    max_age_hours = session_cache_max_age_hours()
    cache = read_session_cache(cache_path, max_age_hours)
    return {
        "path": str(cache_path),
        "max_age_hours": max_age_hours,
        "status": cache.status,
        "created_at": cache.created_at.isoformat() if cache.created_at else None,
        "age_hours": round(cache.age_hours, 2) if cache.age_hours is not None else None,
        "cookie_count": len(cache.cookies),
    }


class CachedMorningstarSessionMixin:
    cache_path: Path | None
    cache_status: str

    def _load_cached_browser_session(
        self, cache_path: Path, max_age_hours: float
    ) -> bool:
        cache = read_session_cache(cache_path, max_age_hours)
        if cache.status != "ok":
            self.cache_status = cache.status
            return False

        self.cookies.clear()
        for cookie in cache.cookies:
            name = cookie.get("name")
            value = cookie.get("value")
            if name and value is not None:
                self.cookies.set(name, value)

        self.headers.update(cache.headers)
        self.cache_status = "hit"
        return True

    def _save_cached_browser_session(self) -> None:
        if not self.cache_path:
            return

        headers = {
            key: value
            for key, value in self.headers.items()
            if key.lower() in {"user-agent", "accept", "referer", "origin"}
        }
        payload = {
            "created_at_utc": datetime.now(UTC).isoformat(),
            "headers": headers,
            "cookies": [
                {"name": cookie.name, "value": cookie.value} for cookie in self.cookies
            ],
        }

        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        # Nome temporaneo unico per scrittura: con un .tmp condiviso due refresh
        # concorrenti si pestano i piedi (il secondo replace() trova il file
        # sparito o pubblica un contenuto a meta').
        tmp_path = self.cache_path.with_name(
            f"{self.cache_path.name}.{uuid4().hex}.tmp"
        )
        try:
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump(payload, output, indent=2)
            tmp_path.replace(self.cache_path)
        finally:
            tmp_path.unlink(missing_ok=True)

    def cache_info(self) -> dict[str, Any]:
        return {
            "enabled": self.cache_path is not None,
            "path": str(self.cache_path) if self.cache_path else None,
            "status": self.cache_status,
        }


def cached_session_class(morningstar_session_class: type) -> type:
    class CachedMorningstarSession(
        CachedMorningstarSessionMixin, morningstar_session_class
    ):
        def __init__(
            self,
            cache_path: str | Path,
            *,
            max_age_hours: float = 12,
            refresh: bool = False,
        ) -> None:
            requests.Session.__init__(self)
            self.cache_path = Path(cache_path)
            self.cache_status = "refresh_requested" if refresh else "not_loaded"

            if not refresh and self._load_cached_browser_session(
                self.cache_path, max_age_hours
            ):
                return

            self._init_browser_session()

        @traced("morningstar")
        def _init_browser_session(self) -> None:
            diagnostics.emit(
                "session.browser_started", level="DEBUG", provider="morningstar"
            )
            super()._init_browser_session()
            self.cache_status = "refreshed"
            self._save_cached_browser_session()

        @traced("morningstar")
        def request(
            self, method: str, url: str, *args: Any, **kwargs: Any
        ) -> requests.Response:
            # mstarpy non imposta timeout: una connessione piantata resterebbe
            # appesa per sempre, e con il lock provider si fermerebbe l'intera
            # app ("si blocca" senza errori). Meglio un errore dopo un minuto.
            refresh_on_waf = kwargs.pop("_refresh_on_waf", True)
            kwargs.setdefault("timeout", (15, 90))
            response = requests.Session.request(self, method, url, *args, **kwargs)
            diagnostics.emit(
                "provider.http",
                level="DEBUG",
                provider="morningstar",
                http_status=response.status_code,
                attempt=1,
            )
            if _is_waf_response(response) and refresh_on_waf:
                diagnostics.emit(
                    "session.waf",
                    level="WARNING",
                    provider="morningstar",
                    http_status=response.status_code,
                    error_code="authentication",
                )
                self._init_browser_session()
                response = requests.Session.request(self, method, url, *args, **kwargs)
                diagnostics.emit(
                    "provider.http",
                    level="DEBUG",
                    provider="morningstar",
                    http_status=response.status_code,
                    attempt=2,
                )
            if _is_waf_response(response):
                raise ProviderFailure(
                    "Morningstar richiede una sessione browser valida: rinnova i cookie con Chrome visibile sul server.",
                    code="authentication",
                )
            response.raise_for_status()
            return response

    return CachedMorningstarSession


def _is_waf_response(response: requests.Response) -> bool:
    return (
        response.status_code in {202, 403}
        or response.headers.get("x-amzn-waf-action") == "challenge"
    )
