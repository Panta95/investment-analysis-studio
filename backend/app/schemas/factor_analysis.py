"""Explicit perspectives and units for multifactor research."""

from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.base import BaseModel
from app.schemas.factor_attribution import FactorAttribution
from app.schemas.factors import FactorMetadata, FactorRevision
from app.schemas.regression import Frequency, RegressionFit, RollingRegressionPoint


class AnalysisFactor(BaseModel):
    source: Literal["card", "series"]
    id: str = Field(min_length=1, max_length=100)
    revision_id: str | None = None
    role: Literal["equity", "rates", "credit", "gold", "fx", "style", "other"] = "other"

    @model_validator(mode="after")
    def revision_only_for_series(self) -> "AnalysisFactor":
        if self.source == "card" and self.revision_id:
            raise ValueError("Le revisioni sono disponibili per le serie del catalogo.")
        return self


class FactorAnalysisRequest(BaseModel):
    portfolio_id: str = Field(min_length=1, max_length=100)
    perspective: Literal["actual_history", "current_composition", "model"] = (
        "actual_history"
    )
    model: Literal["benchmark", "multi_asset", "french"] = "multi_asset"
    currency: Literal["EUR", "USD"] = "EUR"
    frequency: Frequency = "monthly"
    start: date | None = None
    end: date | None = None
    rebalancing: Literal["monthly", "none"] = "monthly"
    rolling_window: int = Field(default=60, ge=36, le=260)
    factors: list[AnalysisFactor] = Field(default_factory=list, max_length=6)
    include_momentum: bool = True
    risk_free_series_id: str | None = None
    risk_free_revision_id: str | None = None

    @model_validator(mode="after")
    def consistent_model(self) -> "FactorAnalysisRequest":
        if self.start and self.start.year < 1900:
            raise ValueError("Il periodo di analisi deve iniziare dal 1900 in poi.")
        if self.start and self.end and self.start > self.end:
            raise ValueError("La data iniziale deve precedere quella finale.")
        if self.risk_free_revision_id and not self.risk_free_series_id:
            raise ValueError("La revisione monetaria richiede una serie.")
        if len({(f.source, f.id) for f in self.factors}) != len(self.factors):
            raise ValueError("Non inserire due volte la stessa fonte.")
        if self.model == "french":
            if self.currency != "USD" or self.frequency != "monthly":
                raise ValueError("French richiede rendimenti mensili in USD.")
            count = 6 if self.include_momentum else 5
            if "rolling_window" not in self.model_fields_set:
                self.rolling_window = 84 if self.include_momentum else 60
        else:
            count = len(self.factors)
            if (self.model == "benchmark" and count != 1) or (
                self.model == "multi_asset" and count < 2
            ):
                raise ValueError(
                    "Scegli un fattore per il benchmark, da due a sei per il multi-asset."
                )
        minimum = max(36 if self.frequency == "monthly" else 52, 10 * (count + 1))
        if self.rolling_window < minimum:
            raise ValueError(
                f"Con questi fattori la finestra richiede almeno {minimum} osservazioni."
            )
        return self


class FactorDescription(BaseModel):
    key: str
    name: str
    selection: AnalysisFactor
    kind: str
    unit: str
    transformation: str
    metadata: FactorMetadata | None = None
    revision: FactorRevision | None = None


class CompositionWeight(BaseModel):
    card_id: str
    name: str
    weight_pct: float
    price_date: str | None = None


class FactorTarget(BaseModel):
    name: str
    snapshot_date: str | None = None
    simulation_start_date: str | None = None
    weights: list[CompositionWeight] = Field(default_factory=list)
    # Obbligazioni dirette e certificati: fuori dalla simulazione, con il peso
    # che avevano prima di riproporzionare gli altri.
    excluded: list[CompositionWeight] = Field(default_factory=list)
    rebalancing: str | None = None
    costs: str


class FactorSample(BaseModel):
    start_date: str
    end_date: str
    portfolio_return: float
    risk_free_return: float | None = None
    target_return: float
    factors: dict[str, float]
    fitted_return: float | None = None
    residual: float | None = None


class InfluentialObservation(BaseModel):
    date: str
    studentized_residual: float | None
    cooks_distance: float | None


class FactorDiagnostics(BaseModel):
    keys: list[str]
    correlation: list[list[float]]
    vif: dict[str, float | None]
    condition_number: float
    joint_wald_p_value: float | None = None
    autocorrelation_p_value: float | None = None
    autocorrelation_lags: int
    heteroskedasticity_p_value: float | None = None
    influential_count: int
    influential: list[InfluentialObservation]


class ValidationPoint(BaseModel):
    date: str
    actual: float
    predicted: float
    historical_mean: float


class ChronologicalValidation(BaseModel):
    status: Literal["available", "insufficient"]
    reason: str | None = None
    training_observations: int
    observations: int = 0
    rmse_pct: float | None = None
    mae_pct: float | None = None
    r_squared_vs_mean: float | None = None
    points: list[ValidationPoint] = Field(default_factory=list)


class ModelComparison(BaseModel):
    name: str
    fit: RegressionFit
    validation: ChronologicalValidation


class FactorAnalysisResult(BaseModel):
    methodology_version: str = "multifactor-hac-v2"
    configuration: FactorAnalysisRequest
    generated_at: str
    target: FactorTarget
    factors: list[FactorDescription]
    monetary: FactorDescription | None = None
    return_basis: Literal["total_returns", "excess_returns"]
    fit: RegressionFit
    rolling: list[RollingRegressionPoint]
    diagnostics: FactorDiagnostics
    validation: ChronologicalValidation
    comparison: ModelComparison | None = None
    attribution: FactorAttribution
    sample: list[FactorSample]
    excluded_periods: int
    warnings: list[str]


class HistorySource(BaseModel):
    name: str
    role: Literal["target", "factor", "monetary"]
    start_date: str | None = None
    end_date: str | None = None


class FactorHistoryCheck(BaseModel):
    """Il campione che userebbe un calcolo, senza stimare nulla."""

    observations: int
    minimum: int
    start_date: str | None = None
    end_date: str | None = None
    rolling_estimates: int
    sources: list[HistorySource]
    excluded: list[CompositionWeight] = Field(default_factory=list)


class FactorConfigurationInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    configuration: FactorAnalysisRequest


class FactorConfiguration(FactorConfigurationInput):
    id: str
    updated_at: str
