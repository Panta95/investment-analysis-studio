from __future__ import annotations

from datetime import UTC, datetime


def utc_now_iso() -> str:
    """L'istante corrente in UTC, nel formato ISO con cui il database lo conserva."""
    return datetime.now(UTC).isoformat()
