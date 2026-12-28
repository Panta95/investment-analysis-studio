"""Contratto pubblico: gli snapshot restano esclusivamente sul server."""

from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field

from app.schemas.base import BaseModel


class HistoryResources(BaseModel):
    account_ids: list[str] = Field(default_factory=list)
    portfolio_ids: list[str] = Field(default_factory=list)
    card_ids: list[str] = Field(default_factory=list)


class HistoryAction(BaseModel):
    id: str
    kind: str
    operation: Literal["insert", "update", "delete"]
    label: str
    created_at: str
    state: Literal["applied", "undone"]
    resources: HistoryResources


class HistoryUnavailable(BaseModel):
    code: str
    message: str


class HistoryLimits(BaseModel):
    max_actions: int
    retention_days: int


class HistoryState(BaseModel):
    revision: int
    can_undo: bool
    can_redo: bool
    undo_action: HistoryAction | None
    redo_action: HistoryAction | None
    undo_unavailable: HistoryUnavailable | None
    redo_unavailable: HistoryUnavailable | None
    limits: HistoryLimits
    actions: list[HistoryAction]


class HistoryClearRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, strict=True)


class HistoryCommandRequest(HistoryClearRequest):
    action_id: UUID


class HistoryMutationResponse(BaseModel):
    state: HistoryState
    resources: HistoryResources
