"""Diagnostics and expanding-window validation, independent of data providers."""

import math

import numpy as np
from statsmodels.regression.linear_model import OLS
from statsmodels.stats.diagnostic import acorr_ljungbox, het_breuschpagan

from app.schemas.factor_analysis import (
    ChronologicalValidation,
    FactorDiagnostics,
    FactorSample,
    InfluentialObservation,
    ModelComparison,
    ValidationPoint,
)
from app.schemas.regression import Frequency, RollingRegressionPoint
from app.services.factors.regression import (
    RegressionError,
    fit_regression,
    minimum_observations,
)


def finite(value) -> float | None:
    return float(value) if np.isfinite(value) else None


def diagnostics(
    y: np.ndarray,
    x: np.ndarray,
    keys: list[str],
    dates: list[str],
    frequency: Frequency,
) -> FactorDiagnostics:
    n, k = x.shape
    standardized = (x - x.mean(axis=0)) / x.std(axis=0)
    correlation = np.corrcoef(x, rowvar=False) if k > 1 else np.ones((1, 1))
    vif = []
    for column in range(k):
        if k == 1:
            vif.append(1.0)
            continue
        others = np.column_stack([np.ones(n), np.delete(standardized, column, axis=1)])
        denominator = 1 - OLS(standardized[:, column], others).fit().rsquared
        vif.append(1 / denominator if denominator > 1e-12 else None)
    design = np.column_stack([np.ones(n), x])
    ols = OLS(y, design).fit()
    lags = math.floor(4 * (n / 100) ** (2 / 9))
    robust = ols.get_robustcov_results(
        cov_type="HAC", maxlags=lags, use_correction=True, use_t=True
    )
    perfect = float(np.std(ols.resid)) < 1e-12
    joint, autocorrelation, hetero = None, None, None
    influential = []
    diagnostic_lags = min(6 if frequency == "monthly" else 12, n // 5)
    if not perfect:
        restriction = np.column_stack([np.zeros(k), np.eye(k)])
        covariance = restriction @ robust.cov_params() @ restriction.T
        if np.linalg.matrix_rank(covariance) == k:
            joint = finite(
                robust.wald_test(restriction, use_f=True, scalar=True).pvalue
            )
        autocorrelation = finite(
            acorr_ljungbox(ols.resid, lags=[diagnostic_lags], return_df=True)[
                "lb_pvalue"
            ].iloc[0]
        )
        hetero = finite(het_breuschpagan(ols.resid, design, robust=True)[1])
        influence = ols.get_influence()
        for day, residual, cook in zip(
            dates,
            influence.resid_studentized_internal,
            influence.cooks_distance[0],
            strict=True,
        ):
            if abs(residual) > 3 or cook > 4 / n:
                influential.append(
                    InfluentialObservation(
                        date=day,
                        studentized_residual=finite(residual),
                        cooks_distance=finite(cook),
                    )
                )
    influential.sort(key=lambda p: p.cooks_distance or 0, reverse=True)
    return FactorDiagnostics(
        keys=keys,
        correlation=correlation.tolist(),
        vif={
            key: finite(value) if value is not None else None
            for key, value in zip(keys, vif, strict=True)
        },
        condition_number=float(np.linalg.cond(standardized)),
        joint_wald_p_value=joint,
        autocorrelation_p_value=autocorrelation,
        autocorrelation_lags=diagnostic_lags,
        heteroskedasticity_p_value=hetero,
        influential_count=len(influential),
        influential=influential[:10],
    )


def chronological_validation(
    y: np.ndarray, x: np.ndarray, dates: list[str], frequency: Frequency, training: int
) -> ChronologicalValidation:
    minimum_test = 12 if frequency == "monthly" else 26
    if len(y) - training < minimum_test:
        return ChronologicalValidation(
            status="insufficient",
            reason=f"Servono almeno {training} periodi di stima e {minimum_test} periodi di verifica.",
            training_observations=training,
        )
    points = []
    for end in range(training, len(y)):
        design = np.column_stack([np.ones(end), x[:end]])
        if np.linalg.matrix_rank(design) != design.shape[1]:
            return ChronologicalValidation(
                status="insufficient",
                reason="Un campione di training ha fattori non identificabili.",
                training_observations=training,
            )
        params = np.linalg.lstsq(design, y[:end], rcond=None)[0]
        points.append(
            ValidationPoint(
                date=dates[end],
                actual=float(y[end]),
                predicted=float(np.r_[1, x[end]] @ params),
                historical_mean=float(y[:end].mean()),
            )
        )
    errors = np.array([p.actual - p.predicted for p in points])
    baseline = np.array([p.actual - p.historical_mean for p in points])
    denominator = float(baseline @ baseline)
    return ChronologicalValidation(
        status="available",
        training_observations=training,
        observations=len(points),
        rmse_pct=float(np.sqrt(np.mean(errors**2)) * 100),
        mae_pct=float(np.mean(np.abs(errors)) * 100),
        r_squared_vs_mean=float(1 - (errors @ errors) / denominator)
        if denominator > 1e-16
        else None,
        points=points,
    )


def analyze_sample(
    sample: list[FactorSample], keys: list[str], frequency: Frequency, window: int
):
    y = np.array([row.target_return for row in sample])
    x = np.array([[row.factors[key] for key in keys] for row in sample]).reshape(
        -1, len(keys)
    )
    fit, predictions, residuals = fit_regression(
        y,
        x,
        keys,
        frequency,
        sample[0].start_date if sample else "",
        sample[-1].end_date if sample else "",
    )
    for row, predicted, residual in zip(sample, predictions, residuals, strict=True):
        row.fitted_return, row.residual = float(predicted), float(residual)
    rolling = []
    for end in range(window, len(sample) + 1):
        point = RollingRegressionPoint(date=sample[end - 1].end_date)
        try:
            point.fit = fit_regression(
                y[end - window : end],
                x[end - window : end],
                keys,
                frequency,
                sample[end - window].start_date,
                point.date,
            )[0]
        except RegressionError as exc:
            point.reason = str(exc)
        rolling.append(point)
    dates = [row.end_date for row in sample]
    training = max(
        minimum_observations(frequency, len(keys)), math.floor(len(sample) * 0.7)
    )
    validation = chronological_validation(y, x, dates, frequency, training)
    comparison = None
    if len(keys) > 1:
        simple = fit_regression(
            y, x[:, :1], keys[:1], frequency, sample[0].start_date, sample[-1].end_date
        )[0]
        comparison = ModelComparison(
            name=f"Solo {keys[0]}",
            fit=simple,
            validation=chronological_validation(
                y, x[:, :1], dates, frequency, training
            ),
        )
    return (
        fit,
        rolling,
        diagnostics(y, x, keys, dates, frequency),
        validation,
        comparison,
    )
