"""CMA source values are percentages; the numerical engine uses decimal returns."""

from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.base import BaseModel


class CmaAsset(BaseModel):
    id: str
    name: str
    group: Literal[
        "equity", "bonds", "cash", "gold", "commodities", "inflation", "excluded"
    ]
    arithmetic_pct: float = Field(gt=-100, le=100)
    compound_pct: float = Field(gt=-100, le=100)
    volatility_pct: float = Field(ge=0, le=150)
    hedging: str
    benchmark: str


class CmaData(BaseModel):
    name: str
    edition_year: int = Field(ge=2000, le=2100)
    as_of: date
    currency: Literal["EUR"] = "EUR"
    horizon_min: Literal[10] = 10
    horizon_max: Literal[15] = 15
    source_url: str = Field(max_length=1000)
    convention: Literal["nominal_gross_percent"] = "nominal_gross_percent"
    assets: list[CmaAsset] = Field(min_length=2, max_length=100)
    correlation: list[list[float]]
    parser_version: str = "jpm-eur-v1"


class CmaImport(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1, max_length=8_400_000)
    as_of: date
    source_url: str = Field(
        default="https://am.jpmorgan.com/us/en/asset-management/institutional/insights/portfolio-insights/ltcma/",
        max_length=1000,
    )
    sheet: str | None = Field(default=None, max_length=200)
    # Excel column letters, not zero-based indices. Labels are checked as well.
    columns: dict[str, str] = Field(default_factory=dict, max_length=6)
    preview_token: str | None = None


class ExposureWeight(BaseModel):
    asset_id: str = Field(min_length=1, max_length=100)
    weight_pct: float = Field(gt=0, le=100)


class MappingInput(BaseModel):
    edition_id: str
    card_id: str
    exposures: list[ExposureWeight] = Field(min_length=1, max_length=20)
    annual_cost_pct: float | None = Field(default=None, ge=0, lt=100)
    gold_tracker: bool = False
    confirmed: Literal[True]
    notes: str = Field(default="", max_length=2000)
    expected_revision: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def complete(self):
        if abs(sum(x.weight_pct for x in self.exposures) - 100) > 1e-6:
            raise ValueError("Le esposizioni dello strumento devono sommare al 100%.")
        if len({x.asset_id for x in self.exposures}) != len(self.exposures):
            raise ValueError("Esposizioni duplicate.")
        return self


class ConstructionPosition(BaseModel):
    weight_pct: float = Field(ge=0, le=100)
    asset_id: str | None = None
    card_id: str | None = None
    mapping_id: str | None = None
    implementation_card_id: str | None = None
    annual_cost_pct: float | None = Field(default=None, ge=0, lt=100)


class Allocation(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=160)
    kind: Literal["assets", "instruments"] = "assets"
    positions: list[ConstructionPosition] = Field(default_factory=list, max_length=60)
    source_snapshot: dict | None = None


class Scenario(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=160)
    original: bool = False
    equity_delta_pp: float = Field(default=0, ge=-50, le=50)
    correlation_blend: float = Field(default=0, ge=0, le=1)
    return_overrides: dict[str, float] = Field(default_factory=dict, max_length=20)
    volatility_overrides: dict[str, float] = Field(default_factory=dict, max_length=20)
    inflation_pct: float | None = Field(default=None, gt=-100, le=50)

    @model_validator(mode="after")
    def original_unchanged(self):
        if self.original and (
            self.equity_delta_pp
            or self.correlation_blend
            or self.return_overrides
            or self.volatility_overrides
            or self.inflation_pct is not None
        ):
            raise ValueError(
                "Le CMA originali non sono modificabili: duplica lo scenario."
            )
        if any(not -100 < v <= 100 for v in self.return_overrides.values()):
            raise ValueError("Rendimenti dello scenario fuori intervallo.")
        if any(not 0 <= v <= 150 for v in self.volatility_overrides.values()):
            raise ValueError("Volatilità dello scenario fuori intervallo.")
        return self


class ConstructionConfig(BaseModel):
    edition_id: str
    capital: float = Field(default=10000, gt=0, le=1e12)
    years: int = Field(default=10, ge=10, le=15)
    rebalancing: Literal["yearly", "monthly", "none"] = "yearly"
    seed: int = Field(default=20261019, ge=0, le=2**32 - 1)
    allocations: list[Allocation] = Field(min_length=1, max_length=4)
    scenarios: list[Scenario] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def unique_ids(self):
        for values in (self.allocations, self.scenarios):
            if len({v.id for v in values}) != len(values):
                raise ValueError("Identificativi duplicati nel progetto.")
        if sum(s.original for s in self.scenarios) != 1:
            raise ValueError("Conserva esattamente uno scenario CMA originale.")
        return self


class ProjectInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    configuration: ConstructionConfig
    expected_revision: int = Field(default=0, ge=0)


class RunInput(BaseModel):
    configuration: ConstructionConfig
    project_id: str | None = None
    preview_token: str
    accept_corrections: bool = False


class ModelFromAllocation(BaseModel):
    configuration: ConstructionConfig
    allocation_id: str
    name: str = Field(min_length=1, max_length=160)
    request_id: str = Field(min_length=1, max_length=100)
