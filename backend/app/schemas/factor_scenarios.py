"""Explicit historical windows, one-period factor shocks, and common-sample risk."""

from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.base import BaseModel
from app.schemas.factor_analysis import FactorAnalysisRequest, FactorAnalysisResult


class HistoricalSelection(BaseModel):
    episode: Literal["financial_crisis", "covid", "inflation_2022", "custom"] = "covid"
    start: date | None = None
    end: date | None = None

    @model_validator(mode="after")
    def valid_window(self):
        if self.episode == "custom":
            if not self.start or not self.end or self.start > self.end:
                raise ValueError("Specifica un intervallo storico valido.")
            if (
                self.start.year < 1900
                or self.end > date.today()
                or (self.end - self.start).days > 3660
            ):
                raise ValueError(
                    "Intervallo storico dal 1900 a oggi, lungo al massimo dieci anni."
                )
        elif self.start or self.end:
            raise ValueError(
                "Le finestre predefinite hanno date fisse; scegli Personalizzato per cambiarle."
            )
        return self


class FactorShock(BaseModel):
    values: dict[str, float] = Field(min_length=1, max_length=6)


class FactorScenarioRequest(BaseModel):
    configuration: FactorAnalysisRequest
    objective_rebalancing: Literal["monthly", "none"] = "monthly"
    objective_portfolio_id: str | None = Field(
        default=None, min_length=1, max_length=100
    )
    historical: HistoricalSelection = Field(default_factory=HistoricalSelection)
    shock: FactorShock | None = None


class HistoricalWindow(BaseModel):
    name: str
    start: date
    end: date
    context_source: str | None = None
    window_convention: str = "Finestra di analisi scelta dall'app, non datazione universale della crisi. I link descrivono il contesto, non forniscono i rendimenti."


class HistoricalPoint(BaseModel):
    start_date: str
    end_date: str
    factors: dict[str, float]
    risk_free_return: float | None
    actual_return: float
    reconstructed_return: float
    actual_cumulative_return: float
    reconstructed_cumulative_return: float | None


class HistoricalReplay(BaseModel):
    status: Literal["available", "unavailable", "outside_linear_range"]
    reason: str | None = None
    actual_kind: Literal["observed_twr", "composition_simulation"]
    expected_periods: int
    available_periods: int
    start_date: str | None = None
    end_date: str | None = None
    actual_compounded_return: float | None = None
    reconstructed_compounded_return: float | None = None
    points: list[HistoricalPoint] = Field(default_factory=list)


class ShockImpact(BaseModel):
    factor_contributions: dict[str, float]
    total_impact: float
    outside_sample_keys: list[str]
    outside_linear_range: bool


class ActiveRisk(BaseModel):
    observations: int
    variance: float
    systematic_variance: float
    residual_variance: float
    residual_covariance: float
    systematic_residual_covariance: float
    tracking_error_annualized_pct: float
    reconciliation_error: float
    beta_differences: dict[str, float]


class FactorScenarioResult(BaseModel):
    methodology_version: Literal["factor-scenarios-v1"] = "factor-scenarios-v1"
    configuration: FactorScenarioRequest
    generated_at: str
    primary: FactorAnalysisResult
    objective: FactorAnalysisResult | None = None
    active_risk: ActiveRisk | None = None
    historical_window: HistoricalWindow
    primary_history: HistoricalReplay
    objective_history: HistoricalReplay | None = None
    primary_shock: ShockImpact | None = None
    objective_shock: ShockImpact | None = None
    warnings: list[str]
