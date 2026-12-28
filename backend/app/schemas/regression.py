"""Public contract for descriptive return regressions (decimal returns)."""

from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.base import BaseModel
from app.schemas.factors import RegressionRiskFree

Frequency = Literal["monthly", "weekly"]


class RegressionRequest(BaseModel):
    benchmark_card_id: str | None = None
    benchmark_portfolio_id: str | None = None
    start: date | None = None
    end: date | None = None
    frequency: Frequency = "monthly"
    rolling_window: int = Field(default=36, ge=36, le=260)
    risk_free_series_id: str | None = None
    risk_free_revision_id: str | None = None

    @model_validator(mode="after")
    def validate_selection(self) -> "RegressionRequest":
        if self.risk_free_revision_id and not self.risk_free_series_id:
            raise ValueError("La revisione monetaria richiede una serie.")
        if bool(self.benchmark_card_id) == bool(self.benchmark_portfolio_id):
            raise ValueError("Scegli un benchmark: una scheda oppure un modello.")
        if self.start and self.end and self.start > self.end:
            raise ValueError("La data iniziale deve precedere quella finale.")
        if self.frequency == "weekly" and self.rolling_window < 52:
            raise ValueError("La finestra settimanale richiede almeno 52 osservazioni.")
        return self


class RegressionCoefficient(BaseModel):
    name: str
    estimate: float
    standard_error: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None
    p_value: float | None = None


class RegressionFit(BaseModel):
    observations: int
    start_date: str
    end_date: str
    coefficients: list[RegressionCoefficient]
    r_squared: float
    adjusted_r_squared: float
    residual_volatility_pct: float
    intercept_annualized_pct: float
    hac_lags: int
    inference: Literal["HAC-Bartlett-t"] = "HAC-Bartlett-t"
    warnings: list[str] = Field(default_factory=list)


class RegressionObservation(BaseModel):
    start_date: str
    end_date: str
    portfolio_return: float
    benchmark_return: float
    risk_free_return: float | None = None
    portfolio_excess_return: float | None = None
    benchmark_excess_return: float | None = None
    fitted_return: float | None = None
    residual: float | None = None


class RollingRegressionPoint(BaseModel):
    date: str
    fit: RegressionFit | None = None
    reason: str | None = None


class PortfolioRegression(BaseModel):
    methodology_version: str = "benchmark-ols-hac-v2"
    portfolio_id: str
    portfolio_name: str
    benchmark_name: str
    currency: Literal["EUR"] = "EUR"
    perspective: Literal["actual_history"] = "actual_history"
    return_basis: Literal["total_returns_no_risk_free", "excess_returns"] = (
        "total_returns_no_risk_free"
    )
    risk_free: RegressionRiskFree | None = None
    configuration: RegressionRequest
    generated_at: str
    fit: RegressionFit
    rolling: list[RollingRegressionPoint]
    sample: list[RegressionObservation]
    excluded_periods: int
    warnings: list[str] = Field(default_factory=list)
