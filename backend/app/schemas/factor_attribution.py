"""Attribution in decimal return / squared decimal return units."""

from typing import Literal

from app.schemas.base import BaseModel


class AttributionPeriod(BaseModel):
    start_date: str
    end_date: str
    portfolio_return: float
    contributions: dict[str, float]
    wealth_before: float
    cumulative_return: float
    cumulative_contributions: dict[str, float]
    reconciliation_error: float


class ReturnAttribution(BaseModel):
    method: Literal["chronological_wealth_linking"] = "chronological_wealth_linking"
    return_basis: Literal["total_returns"] = "total_returns"
    compounded_return: float
    linked_contributions: dict[str, float]
    reconciliation_error: float
    max_period_reconciliation_error: float
    periods: list[AttributionPeriod]


class RiskContribution(BaseModel):
    key: str
    variance_contribution: float
    share_pct: float | None
    volatility_contribution_annualized_pct: float | None


class RiskAttribution(BaseModel):
    method: Literal["sample_covariance_euler"] = "sample_covariance_euler"
    return_basis: Literal["total_returns", "excess_returns"]
    observations: int
    covariance_ddof: Literal[1] = 1
    periods_per_year: int
    status: Literal["available", "near_zero_variance"]
    variance_floor: float
    variance: float
    volatility_annualized_pct: float
    systematic_variance: float
    residual_variance: float
    systematic_residual_covariance: float
    reconciliation_error: float
    contribution_reconciliation_error: float
    factor_keys: list[str]
    factor_covariance: list[list[float]]
    contributions: list[RiskContribution]
    total_return_variance: float
    risk_free_variance: float
    risk_free_target_covariance: float
    total_reconciliation_error: float


class FactorAttribution(BaseModel):
    methodology_version: Literal["factor-attribution-v1"] = "factor-attribution-v1"
    coefficient_basis: Literal["full_sample_ols"] = "full_sample_ols"
    returns: ReturnAttribution
    risk: RiskAttribution
