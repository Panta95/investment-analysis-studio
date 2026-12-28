"""Additive display metadata for persisted fiscal events."""

from typing import Literal

from pydantic import ConfigDict, Field

from app.schemas.base import BaseModel


class LossComponents(BaseModel):
    result: float
    fees: float


class FiscalSettlementDetail(BaseModel):
    id: str
    status: Literal["booked", "pending", "suspended"]
    payment_date: str
    amount: float | None
    inline: bool
    account_id: str | None
    movement_id: str | None
    verified: bool


class FiscalDisplayEvent(BaseModel):
    # Keep the existing event contract, including profiles and replay metadata.
    model_config = ConfigDict(extra="allow")
    operative_tax: float
    recorded_tax: float
    additional_tax: float
    loss_components: LossComponents | None = None
    settlement_details: list[FiscalSettlementDetail] = Field(default_factory=list)
