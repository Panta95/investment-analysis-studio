"""Stable import tokens, using the existing history JSON representation."""

import hashlib

from app.db.history import encode


def digest(value) -> str:
    return hashlib.sha256(encode(value).encode()).hexdigest()
