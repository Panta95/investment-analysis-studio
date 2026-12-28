from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from app.schemas.base import BaseModel
from app.schemas.price_validation import PriceValidationDetails


class FxRate(BaseModel):
    currency: str
    # Euro per un'unita' della valuta. None se il tasso non e' ancora in cache.
    rate: float | None = None
    rate_date: str | None = None


class FxRatesResponse(BaseModel):
    base_currency: str = "EUR"
    results: list[FxRate] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)


class FxRefreshRequest(BaseModel):
    # Vuoto: aggiorna tutte le valute usate da schede e conti.
    currencies: list[str] = Field(default_factory=list, max_length=40)

    @field_validator("currencies")
    @classmethod
    def normalize(cls, values: list[str]) -> list[str]:
        return [value.strip().upper() for value in values if value.strip()]


class FxRefreshResult(PriceValidationDetails):
    """Com'e' andato un tasso. Le quattro voci sono le stesse dei prezzi, e
    dicono cose diverse: 'skipped' = non ho chiesto (era gia' all'ultima seduta,
    o l'avevo appena chiesto), 'unchanged' = ho chiesto e non c'era niente di
    nuovo."""

    currency: str
    status: Literal["updated", "unchanged", "skipped", "error"]
    rate: float | None = None
    rate_date: str | None = None
    message: str | None = None
    error_code: str | None = None


class FxRefreshResponse(BaseModel):
    base_currency: str = "EUR"
    results: list[FxRefreshResult] = Field(default_factory=list)
