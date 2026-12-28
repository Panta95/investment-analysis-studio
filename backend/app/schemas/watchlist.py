from __future__ import annotations

from typing import Any

from pydantic import Field, field_validator

from app.schemas.base import BaseModel


class WatchlistSaveRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("La watchlist deve avere un nome.")
        return text


class Watchlist(BaseModel):
    id: str
    name: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    updated_at: str


class WatchlistListResponse(BaseModel):
    results: list[Watchlist]
    total: int
