"""Series metadata separates financial meaning, currency and numeric units."""

from datetime import date
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.base import BaseModel

SeriesKind = Literal[
    "total_return_index",
    "price_index",
    "etf_proxy",
    "long_short",
    "excess_return",
    "risk_free_index",
    "risk_free_return",
    "macro_change",
]
SeriesUnit = Literal["index_points", "decimal", "percent", "basis_points"]
SeriesProvider = Literal["csv", "ecb_estr", "french_developed", "french_momentum"]
INDEX_KINDS = {"total_return_index", "price_index", "etf_proxy", "risk_free_index"}


class FactorMetadata(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    kind: SeriesKind
    frequency: Literal["daily", "weekly", "monthly"]
    unit: SeriesUnit
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    quotation_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    hedging: Literal["unhedged", "hedged", "not_applicable", "unknown"] = "unknown"
    hedge_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    source: str = Field(min_length=1, max_length=200)
    source_url: str | None = Field(default=None, max_length=1000)
    notes: str = Field(default="", max_length=3000)

    @field_validator("name", "source")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Il testo non può essere vuoto.")
        return value.strip()

    @field_validator("source_url")
    @classmethod
    def source_link(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith(("https://", "http://")):
            raise ValueError("La fonte deve essere un URL http o https.")
        return value

    @model_validator(mode="after")
    def coherent_units(self) -> "FactorMetadata":
        if self.kind in INDEX_KINDS and self.unit != "index_points":
            raise ValueError("Un indice o prezzo richiede l'unità punti indice/prezzo.")
        if self.kind not in INDEX_KINDS and self.unit == "index_points":
            raise ValueError(
                "Un rendimento o variazione richiede decimali, percentuali o punti base."
            )
        if self.unit == "basis_points" and self.kind != "macro_change":
            raise ValueError("I punti base sono riservati alle variazioni macro.")
        if (self.hedging == "hedged") != bool(self.hedge_currency):
            raise ValueError(
                "Indica la valuta di copertura soltanto per una serie coperta."
            )
        return self

    @property
    def stored_unit(self) -> SeriesUnit:
        return "decimal" if self.unit == "percent" else self.unit


class FactorObservation(BaseModel):
    date: date
    value: float | None


class FactorRevision(BaseModel):
    id: str
    version: int
    created_at: str
    source_checksum: str
    content_checksum: str
    observations: int
    missing: int
    start_date: str
    end_date: str


class FactorSeries(BaseModel):
    id: str
    provider: SeriesProvider
    metadata: FactorMetadata
    stored_unit: SeriesUnit
    current_revision: FactorRevision | None = None


class FactorSeriesDetail(FactorSeries):
    revisions: list[FactorRevision]
    observations: list[FactorObservation]


class FactorImportRequest(BaseModel):
    metadata: FactorMetadata
    csv_text: str = Field(min_length=1, max_length=2_000_000)
    delimiter: Literal[",", ";"] = ","
    decimal_separator: Literal[".", ","] = "."
    series_id: str | None = Field(default=None, max_length=100)
    expected_revision: str | None = Field(default=None, max_length=100)
    preview_digest: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def require_version(self) -> "FactorImportRequest":
        if bool(self.series_id) != bool(self.expected_revision):
            raise ValueError(
                "Per aggiornare una serie servono identificativo e revisione corrente."
            )
        return self


class FactorImportPreview(BaseModel):
    digest: str
    metadata: FactorMetadata
    stored_unit: SeriesUnit
    observations: int
    missing: int
    start_date: str
    end_date: str
    sample: list[FactorObservation]
    # Il valore com'è scritto nel file, per ogni riga di `sample` (stesso ordine).
    sample_source: list[str | None] = Field(default_factory=list)
    warnings: list[str]


class FactorRefreshResult(BaseModel):
    series: list[FactorSeries]
    updated: int


class RegressionRiskFree(BaseModel):
    series_id: str
    metadata: FactorMetadata
    revision: FactorRevision


class FactorSeriesUse(BaseModel):
    """Una configurazione fattoriale che legge la serie.

    `revision_id` nullo: la configurazione segue la revisione corrente; altrimenti
    resta su quella fissata.
    """

    series_id: str
    configuration_id: str
    name: str
    revision_id: str | None = None


class FxCoverage(BaseModel):
    currency: str
    first_date: str | None = None
    last_date: str | None = None
    updated_at: str | None = None


class FactorDataOverview(BaseModel):
    uses: list[FactorSeriesUse]
    # Configurazioni di altri utenti per serie: contano per l'eliminazione, i nomi no.
    other_uses: dict[str, int]
    usd_eur: FxCoverage
