"""Ex-post attribution on exactly the fitted sample; no provider or DB access.

Return linking uses W[t-1] * c[j,t], W[t] = W[t-1] * (1+r[t]).
The telescoping identity sum(W[t-1]*r[t]) = W[T]-1 reconciles every prefix.
The interaction allocation depends on chronological order, including for alpha
and residual: their linked contributions need not match their arithmetic sums.

Risk uses centered sample covariances (n-1), not the HAC coefficient covariance.
Euler contributions Cov(beta[j]*f[j], y) and Cov(e, y) include all cross terms.
The constant contributes zero variance. RF is outside the excess-return model;
its variance and covariance with the target reconcile back to total returns.
"""

import itertools
import math
from dataclasses import dataclass

import numpy as np

from app.schemas.factor_analysis import FactorSample
from app.schemas.factor_attribution import (
    AttributionPeriod,
    FactorAttribution,
    ReturnAttribution,
    RiskAttribution,
    RiskContribution,
)
from app.schemas.regression import Frequency, RegressionFit
from app.services.factors.regression import RegressionError


def attribute_sample(
    sample: list[FactorSample], fit: RegressionFit, frequency: Frequency
) -> FactorAttribution:
    """Use global fitted coefficients, never rolling or validation predictions."""
    keys = [c.name for c in fit.coefficients if c.name != "intercept"]
    params = {c.name: c.estimate for c in fit.coefficients}
    monetary = _check_sample(sample)
    n = len(sample)
    x = np.array([[p.factors[key] for key in keys] for p in sample])
    beta = np.array([params[key] for key in keys])
    factor_components = x * beta
    residual = np.array([p.residual for p in sample])
    rf = np.array([p.risk_free_return or 0.0 for p in sample])
    return_keys = ["intercept", *(["risk_free"] if monetary else []), *keys, "residual"]
    components = np.column_stack(
        [
            np.full(n, params["intercept"]),
            *([rf] if monetary else []),
            factor_components,
            residual,
        ]
    )
    total = np.array([p.portfolio_return for p in sample])
    if not np.isfinite(components).all() or not np.isfinite(total).all():
        raise RegressionError("Attribuzione: contributi non finiti.")
    return FactorAttribution(
        returns=_return_attribution(sample, return_keys, components),
        risk=_risk_attribution(
            _RiskInputs(
                keys=keys,
                x=x,
                beta=beta,
                factor_components=factor_components,
                residual=residual,
                y=np.array([p.target_return for p in sample]),
                total=total,
                rf=rf,
            ),
            monetary,
            frequency,
        ),
    )


def _check_sample(sample: list[FactorSample]) -> bool:
    """Il campione stimato, continuo e con o senza tasso monetario in ogni periodo."""
    if len(sample) < 2 or any(row.residual is None for row in sample):
        raise RegressionError("Attribuzione: campione stimato insufficiente.")
    if any(a.end_date != b.start_date for a, b in itertools.pairwise(sample)):
        raise RegressionError("Attribuzione: il campione deve essere continuo.")
    monetary = sample[0].risk_free_return is not None
    if any((p.risk_free_return is not None) != monetary for p in sample):
        raise RegressionError("Attribuzione: riferimento monetario incompleto.")
    return monetary


def _return_attribution(sample, return_keys, components) -> ReturnAttribution:
    wealth = 1.0
    linked = np.zeros(len(return_keys))
    periods = []
    for i, row in enumerate(sample):
        before = wealth
        linked += before * components[i]
        wealth *= 1 + row.portfolio_return
        if not math.isfinite(wealth) or not np.isfinite(linked).all():
            raise RegressionError(
                "Attribuzione fuori scala numerica: riduci l'intervallo o verifica le unità delle fonti."
            )
        periods.append(
            AttributionPeriod(
                start_date=row.start_date,
                end_date=row.end_date,
                portfolio_return=row.portfolio_return,
                contributions=dict(zip(return_keys, components[i], strict=True)),
                wealth_before=before,
                cumulative_return=wealth - 1,
                cumulative_contributions=dict(zip(return_keys, linked, strict=True)),
                reconciliation_error=row.portfolio_return - math.fsum(components[i]),
            )
        )
    return ReturnAttribution(
        compounded_return=wealth - 1,
        linked_contributions=dict(zip(return_keys, linked, strict=True)),
        reconciliation_error=wealth - 1 - math.fsum(linked),
        max_period_reconciliation_error=max(
            abs(p.reconciliation_error) for p in periods
        ),
        periods=periods,
    )


@dataclass(frozen=True)
class _RiskInputs:
    """Le serie del campione: fattori x, beta, residuo, obiettivo y, totale e RF."""

    keys: list[str]
    x: np.ndarray
    beta: np.ndarray
    factor_components: np.ndarray
    residual: np.ndarray
    y: np.ndarray
    total: np.ndarray
    rf: np.ndarray


def _cov(a, b) -> float:
    return float((a - a.mean()) @ (b - b.mean()) / (len(a) - 1))


def _risk_attribution(
    data: _RiskInputs, monetary: bool, frequency: Frequency
) -> RiskAttribution:
    n = len(data.y)
    centered_x = data.x - data.x.mean(axis=0)
    covariance = centered_x.T @ centered_x / (n - 1)
    systematic = data.factor_components.sum(axis=1)
    variance = _cov(data.y, data.y)
    systematic_variance = float(data.beta @ covariance @ data.beta)
    residual_variance = _cov(data.residual, data.residual)
    cross = _cov(systematic, data.residual)
    total_variance = _cov(data.total, data.total)
    rf_variance = _cov(data.rf, data.rf)
    rf_cross = _cov(data.rf, data.y)
    # Absolute near-zero guard plus a relative guard for cancellation of large
    # opposing components. Do not clamp negative Euler contributions.
    risk_components = np.column_stack([data.factor_components, data.residual])
    standalone = sum(_cov(c, c) for c in risk_components.T)
    if not np.isfinite(covariance).all() or not all(
        math.isfinite(v)
        for v in [
            variance,
            systematic_variance,
            residual_variance,
            cross,
            total_variance,
            rf_variance,
            rf_cross,
            standalone,
        ]
    ):
        raise RegressionError(
            "Attribuzione del rischio fuori scala numerica: verifica le unità delle fonti."
        )
    floor = max(1e-16, 1e-12 * standalone)
    available = variance > floor
    annual = 12 if frequency == "monthly" else 52
    volatility = math.sqrt(variance * annual) * 100
    contributions = []
    for key, component in zip([*data.keys, "residual"], risk_components.T, strict=True):
        value = _cov(component, data.y)
        contributions.append(
            RiskContribution(
                key=key,
                variance_contribution=value,
                share_pct=value / variance * 100 if available else None,
                volatility_contribution_annualized_pct=value / variance * volatility
                if available
                else None,
            )
        )
    return RiskAttribution(
        return_basis="excess_returns" if monetary else "total_returns",
        observations=n,
        periods_per_year=annual,
        status="available" if available else "near_zero_variance",
        variance_floor=floor,
        variance=variance,
        volatility_annualized_pct=volatility,
        systematic_variance=systematic_variance,
        residual_variance=residual_variance,
        systematic_residual_covariance=cross,
        reconciliation_error=variance
        - systematic_variance
        - residual_variance
        - 2 * cross,
        contribution_reconciliation_error=variance
        - math.fsum(c.variance_contribution for c in contributions),
        factor_keys=data.keys,
        factor_covariance=covariance.tolist(),
        contributions=contributions,
        total_return_variance=total_variance,
        risk_free_variance=rf_variance,
        risk_free_target_covariance=rf_cross,
        total_reconciliation_error=total_variance
        - variance
        - rf_variance
        - 2 * rf_cross,
    )
