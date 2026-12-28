from __future__ import annotations

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from threading import RLock
from urllib.parse import urlparse

from app.core.diagnostics import diagnostics

PROXY_ENV_NAMES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)

_ENV_LOCK = RLock()


@contextmanager
def provider_network_env() -> Iterator[None]:
    """Protect provider calls from inherited dead local proxy settings."""
    started = time.monotonic()
    with _ENV_LOCK:
        diagnostics.emit(
            "provider.lock_acquired",
            level="DEBUG",
            wait_ms=round((time.monotonic() - started) * 1000),
        )
        original = {name: os.environ.get(name) for name in PROXY_ENV_NAMES}
        ignore_all_proxies = _env_truthy(
            os.getenv("PROVIDER_IGNORE_PROXY_ENV", "false")
        )

        try:
            for name in PROXY_ENV_NAMES:
                value = os.environ.get(name)
                if not value:
                    continue
                if ignore_all_proxies or _is_dead_local_proxy(value):
                    os.environ.pop(name, None)
            yield
        finally:
            for name, value in original.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


def _is_dead_local_proxy(value: str) -> bool:
    candidate = value if "://" in value else f"http://{value}"
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return False

    hostname = (parsed.hostname or "").strip("[]").lower()
    if hostname not in {"127.0.0.1", "localhost", "::1"}:
        return False

    try:
        return parsed.port == 9
    except ValueError:
        return False


def _env_truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}
