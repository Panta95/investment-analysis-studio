from typing import Literal

from pydantic import Field

from app.schemas.base import BaseModel


class PriceIssue(BaseModel):
    severity: Literal["warning", "error"] = "error"
    provider: str | None = Field(None, max_length=30, pattern=r"^[a-z]+$")
    symbol: str | None = Field(None, max_length=80, pattern=r"^[A-Za-z0-9^=._-]*$")
    code: str = Field(max_length=40, pattern=r"^[a-z_]+$")
    field: str = Field(max_length=40, pattern=r"^[a-z_]+$")
    date: str | None = Field(None, max_length=10, pattern=r"^\d{4}-\d{2}-\d{2}$")


class PriceValidationDetails(BaseModel):
    price_basis: str | None = Field(None, max_length=30)
    rows_received: int = Field(0, ge=0)
    rows_usable: int = Field(0, ge=0)
    rows_invalid: int = Field(0, ge=0)
    rows_skipped: int = Field(0, ge=0)
    rows_duplicate: int = Field(0, ge=0)
    rows_excluded: int = Field(0, ge=0)
    issue_count: int = Field(0, ge=0)
    issues: list[PriceIssue] = Field(default_factory=list, max_length=20)
    warnings: list[str] = Field(default_factory=list, max_length=20)


def with_validation(result, details: dict):
    return type(result).model_validate({**result.model_dump(), **details})
