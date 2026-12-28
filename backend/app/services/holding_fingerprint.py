"""Impronta v2: solo contenuto persistibile, non posizione/ordine di trasporto."""

import hashlib
import json
from decimal import Decimal

_FIELDS = (
    "symbol",
    "name",
    "isin",
    "cusip",
    "sedol",
    "country",
    "sector",
    "currency",
    "security_type",
    "asset_class",
    "weight_pct",
    "shares",
    "market_value",
)
_NUMBERS = {"weight_pct", "shares", "market_value"}


def _canonical(value):
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return sorted(
            (_canonical(item) for item in value),
            key=lambda item: json.dumps(item, sort_keys=True),
        )
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(Decimal(str(value)).normalize())
    return value


def content_hash(rows, as_of, exposures=None):
    normalized = []
    for row in rows:
        item = {}
        for key in _FIELDS:
            value = row.get(key)
            if value is not None and key in _NUMBERS:
                value = str(Decimal(str(value)).normalize())
            item[key] = value
        normalized.append(item)
    payload = _canonical({"rows": normalized, "as_of": as_of, "exposures": exposures})
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, default=str
    ).encode()
    return "v2:" + hashlib.sha256(encoded).hexdigest()
