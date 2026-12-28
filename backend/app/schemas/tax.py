"""Personal tax estimates; monetary inputs are decimal, never binary floats."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.base import BaseModel
from app.schemas.transactions import TransactionCreateRequest


class LossBucket(BaseModel):
    # None only in readings saved before the year became mandatory: the engine
    # still computes them, but a wallet cannot be saved until they get a year.
    year: int | None = Field(default=None, ge=1900, le=9995)
    amount: Decimal = Field(ge=0, max_digits=20, decimal_places=2)


class TaxSnapshot(BaseModel):
    as_of: date
    buckets: list[LossBucket] = Field(default_factory=list, max_length=100)
    note: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def valid_years(self):
        years = [b.year for b in self.buckets]
        if None in years:
            raise ValueError(
                f"Rilevazione del {self.as_of:%d/%m/%Y}: indica l'anno di origine di "
                "ogni importo. Senza anno la minus non scadrebbe mai e il saldo "
                "risulterebbe più alto del vero."
            )
        if len(years) != len(set(years)):
            raise ValueError("Un solo importo per anno.")
        if any(y > self.as_of.year for y in years):
            raise ValueError(
                "L'anno di origine non può essere successivo alla rilevazione."
            )
        return self


class TaxProfile(BaseModel):
    kind: Literal["diverse", "fund", "unsupported"]
    rate: Decimal = Field(default=Decimal(26), gt=0, le=26)
    government_share: Decimal = Field(default=Decimal(0), ge=0, le=100)


class TaxPeriod(BaseModel):
    start: date
    end: date | None = None
    rate_mode: Literal["effective", "government_share"] = "effective"
    rate: Decimal = Field(default=Decimal(26), gt=0, le=26)
    government_share: Decimal = Field(default=Decimal(0), ge=0, le=100)


class InstrumentTaxProfile(BaseModel):
    expected_revision: int = Field(default=0, ge=0)
    mode: Literal["fixed", "variable"] = "fixed"
    kind: Literal["diverse", "fund", "unsupported"]
    income_kind: Literal["capital", "diverse", "unsupported"] = "capital"
    periods: list[TaxPeriod] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def valid_periods(self):
        self.periods.sort(key=lambda p: p.start)
        for i, period in enumerate(self.periods):
            if period.end and period.end < period.start:
                raise ValueError("La fine del periodo precede l'inizio.")
            if self.mode == "variable" and period.end is None:
                raise ValueError("Indica la fine dei periodi a tassazione variabile.")
            if period.rate_mode == "effective" and period.government_share != 0:
                raise ValueError(
                    "L'aliquota effettiva non ammette una seconda agevolazione."
                )
            if period.rate_mode == "government_share" and (
                self.kind != "fund" or period.rate != 26
            ):
                raise ValueError(
                    "La quota agevolata si applica ai fondi con aliquota ordinaria 26%."
                )
            if i and (
                self.periods[i - 1].end is None
                or self.periods[i - 1].end >= period.start
            ):
                raise ValueError("I periodi fiscali non possono sovrapporsi.")
        return self


class TaxAdjustment(BaseModel):
    fiscal_date: date | None = None
    sequence: int = Field(default=0, ge=0)
    fiscal_cost_eur: Decimal | None = Field(default=None, ge=0)
    fiscal_result_eur: Decimal | None = None
    # None lets a bond sale take the issue discount from the documents.
    capital_income_eur: Decimal | None = Field(default=None, ge=0)
    note: str = Field(default="", max_length=1000)


class TaxWalletValues(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    portfolio_ids: list[str] = Field(default_factory=list, max_length=200)
    snapshots: list[TaxSnapshot] = Field(default_factory=list, max_length=500)
    profiles: dict[str, TaxProfile] = Field(default_factory=dict)
    adjustments: dict[str, TaxAdjustment] = Field(default_factory=dict)
    confirmed_zero: bool = False
    snapshot_mode: Literal["baseline", "comparison"] = "baseline"
    account_id: str | None = None

    @model_validator(mode="after")
    def unique_values(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Inserisci il nome dello zainetto.")
        if len(set(self.portfolio_ids)) != len(self.portfolio_ids):
            raise ValueError("Portafoglio associato più volte.")
        dates = [s.as_of for s in self.snapshots]
        if len(dates) != len(set(dates)):
            raise ValueError("Una sola rilevazione per data.")
        return self


class TaxWalletUpdate(TaxWalletValues):
    expected_revision: int = Field(ge=1)


class ReconstructionRequest(BaseModel):
    as_of: date
    confirmed_zero: bool = False
    from_origin: bool = False


class TaxActivation(BaseModel):
    source_fingerprint: str
    confirmed_zero: bool = False
    from_origin: bool = False
    account_id: str


class TaxActivationPreview(BaseModel):
    confirmed_zero: bool = False
    from_origin: bool = False
    account_id: str


class TaxOperationPreview(BaseModel):
    transactions: list[TransactionCreateRequest] = Field(min_length=1, max_length=500)
    replace_ids: list[str] = Field(default_factory=list, max_length=500)
    fiscal_dates: list[date | None] = Field(default_factory=list, max_length=500)


class SettlementUpdate(BaseModel):
    expected_revision: int = Field(ge=1)
    amount: Decimal | None = Field(default=None, ge=0, max_digits=20, decimal_places=2)
    payment_date: date | None = None
    verified: bool = False
    note: str = Field(default="", max_length=1000)
    linked_movement_id: str | None = None
    reset: bool = False


class SimulatedSale(TaxAdjustment):
    portfolio_id: str
    card_id: str
    quantity: Decimal = Field(gt=0)
    price: Decimal = Field(gt=0)
    fees_eur: Decimal = Field(default=Decimal(0), ge=0)
    fx_rate: Decimal = Field(default=Decimal(1), gt=0)
    accrued_interest: Decimal = Decimal(0)
    fiscal_date: date


class SimulationRequest(BaseModel):
    as_of: date
    sales: list[SimulatedSale] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def future_sales(self):
        if any(s.fiscal_date < self.as_of for s in self.sales):
            raise ValueError(
                "Le vendite simulate devono seguire la data di riferimento."
            )
        return self


class ScenarioValues(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    inputs: SimulationRequest
    source_fingerprint: str

    @field_validator("name")
    @classmethod
    def meaningful_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Inserisci il nome dello scenario.")
        return value


class ScenarioUpdate(ScenarioValues):
    expected_revision: int = Field(ge=1)
