from __future__ import annotations

from pydantic import Field

from app.schemas.base import BaseModel


class PortfolioGroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    portfolio_ids: list[str] = Field(default_factory=list, max_length=50)


class PortfolioGroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    #: Se presente, sostituisce l'intero insieme dei membri.
    portfolio_ids: list[str] | None = Field(default=None, max_length=50)


class PortfolioGroup(BaseModel):
    id: str
    name: str
    description: str | None = None
    member_ids: list[str] = Field(default_factory=list)
    member_count: int = 0


class PortfolioGroupListResponse(BaseModel):
    results: list[PortfolioGroup] = Field(default_factory=list)
    total: int = 0
