"""Pure sampling and OLS/HAC calculations; no database or provider access."""

import itertools
import math
from datetime import date

import numpy as np
import pandas as pd
from statsmodels.regression.linear_model import OLS

from app.core.application_warnings import diagnostic_warning
from app.schemas.regression import (
    Frequency,
    RegressionCoefficient,
    RegressionFit,
    RegressionObservation,
    RollingRegressionPoint,
)
from app.services.errors import ServiceError


class RegressionError(ServiceError):
    pass


def minimum_observations(frequency: Frequency, factors: int = 1) -> int:
    return max(36 if frequency == "monthly" else 52, 10 * (factors + 1))


def longest_continuous(sample: list) -> list:
    """Il tratto continuo piu' lungo di un campione, il piu' recente a parita'.

    I ritardi HAC descrivono osservazioni equispaziate: un periodo mancante non si
    comprime come se i due vicini fossero adiacenti.
    """
    segments: list[list] = [[]]
    for row in sample:
        if segments[-1] and segments[-1][-1].end_date != row.start_date:
            segments.append([])
        segments[-1].append(row)
    return max(
        segments,
        key=lambda segment: (len(segment), segment[-1].end_date if segment else ""),
    )


def sample_returns(
    portfolio: dict[date, float],
    benchmark: dict[date, float],
    frequency: Frequency,
    start: date,
    end: date,
    invalid_days: set[date] | None = None,
) -> tuple[list[RegressionObservation], int]:
    """Common endpoints near calendar boundaries, no fill or gap bridging.

    Weekly periods end Friday. A boundary tolerates at most four calendar days
    without a common quote (weekends/holidays). Both returns use identical dates.
    A missing period invalidates both adjacent returns; rolling checks contiguity.
    """
    rule = "M" if frequency == "monthly" else "W-FRI"
    common = sorted(set(portfolio) & set(benchmark))
    endpoints: dict[pd.Period, date] = {}
    for day in common:
        if start <= day <= end:
            endpoints[pd.Period(day, freq=rule)] = day
    periods = pd.period_range(start, end, freq=rule)
    bad = sorted(invalid_days or ())
    sample: list[RegressionObservation] = []
    excluded = 0
    for previous, current in itertools.pairwise(periods):
        boundary = current.end_time.date()
        if boundary > end:
            excluded += 1
            continue
        left, right = endpoints.get(previous), endpoints.get(current)
        if (
            left is None
            or right is None
            or (previous.end_time.date() - left).days > 4
            or (boundary - right).days > 4
            or any(left <= day <= right for day in bad)
        ):
            excluded += 1
            continue
        values = [portfolio[left], portfolio[right], benchmark[left], benchmark[right]]
        if not all(math.isfinite(v) and v > 0 for v in values):
            excluded += 1
            continue
        sample.append(
            RegressionObservation(
                start_date=left.isoformat(),
                end_date=right.isoformat(),
                portfolio_return=values[1] / values[0] - 1,
                benchmark_return=values[3] / values[2] - 1,
            )
        )
    return sample, excluded


def fit_regression(
    target: np.ndarray,
    factors: np.ndarray,
    names: list[str],
    frequency: Frequency,
    start_date: str,
    end_date: str,
) -> tuple[RegressionFit, np.ndarray, np.ndarray]:
    """Factor columns are decimal returns; intercept is per observation.

    Supports multiple factors for later adapters. Inference is descriptive,
    two-sided, with HAC Bartlett covariance and finite-sample correction.
    """
    y = np.asarray(target, dtype=float)
    x = np.asarray(factors, dtype=float)
    if x.ndim != 2 or y.ndim != 1 or len(y) != len(x) or x.shape[1] != len(names):
        raise RegressionError("Dimensioni del campione non coerenti.")
    n, k = x.shape
    required = minimum_observations(frequency, k)
    if n < required:
        raise RegressionError(
            f"Servono almeno {required} rendimenti {('mensili' if frequency == 'monthly' else 'settimanali')} "
            f"completi e comuni; disponibili {n}. Amplia il periodo o aggiorna i dati."
        )
    if not k or not np.isfinite(y).all() or not np.isfinite(x).all():
        raise RegressionError(
            "Il campione contiene valori non finiti o nessun fattore."
        )
    spread = np.std(x, axis=0)
    if np.any(spread < 1e-10) or np.std(y) < 1e-10:
        raise RegressionError(
            "Rendimenti costanti: la regressione non è identificabile."
        )
    standardized = (x - x.mean(axis=0)) / spread
    design = np.column_stack([np.ones(n), x])
    if np.linalg.matrix_rank(np.column_stack([np.ones(n), standardized])) < k + 1:
        raise RegressionError(
            "Fattori linearmente dipendenti: rimuovi quelli duplicati."
        )
    messages: list[str] = []
    if np.linalg.cond(standardized) > 30:
        messages.append(
            diagnostic_warning(
                "regression.fattori_molto_correlati_i_singoli.2a0e90",
                "Fattori molto correlati: i singoli coefficienti possono essere instabili.",
            )
        )
    lags = min(n - 1, math.floor(4 * (n / 100) ** (2 / 9)))
    fitted = OLS(y, design).fit(
        cov_type="HAC",
        cov_kwds={"maxlags": lags, "kernel": "bartlett", "use_correction": True},
        use_t=True,
    )
    perfect = float(np.std(fitted.resid)) < 1e-12
    if perfect:
        messages.append(
            diagnostic_warning(
                "regression.adattamento_pressoch_esatto_p_value.e16ac5",
                "Adattamento pressoché esatto: p-value e intervalli non sono informativi e sono omessi.",
            )
        )
    intervals = fitted.conf_int(alpha=0.05)

    def inference(value: float) -> float | None:
        return float(value) if not perfect and math.isfinite(value) else None

    coefficients = [
        RegressionCoefficient(
            name=name,
            estimate=float(fitted.params[i]),
            standard_error=inference(fitted.bse[i]),
            ci_low=inference(intervals[i, 0]),
            ci_high=inference(intervals[i, 1]),
            p_value=inference(fitted.pvalues[i]),
        )
        for i, name in enumerate(["intercept", *names])
    ]
    annual = 12 if frequency == "monthly" else 52
    result = RegressionFit(
        observations=n,
        start_date=start_date,
        end_date=end_date,
        coefficients=coefficients,
        r_squared=float(fitted.rsquared),
        adjusted_r_squared=float(fitted.rsquared_adj),
        residual_volatility_pct=float(
            np.std(fitted.resid, ddof=1) * np.sqrt(annual) * 100
        ),
        intercept_annualized_pct=float(fitted.params[0] * annual * 100),
        hac_lags=lags,
        warnings=messages,
    )
    return result, fitted.fittedvalues, fitted.resid


def fit_sample(
    sample: list[RegressionObservation], frequency: Frequency
) -> RegressionFit:
    fit, predictions, residuals = fit_regression(
        np.array(
            [
                row.portfolio_excess_return
                if row.portfolio_excess_return is not None
                else row.portfolio_return
                for row in sample
            ]
        ),
        np.array(
            [
                row.benchmark_excess_return
                if row.benchmark_excess_return is not None
                else row.benchmark_return
                for row in sample
            ]
        ).reshape(-1, 1),
        ["benchmark"],
        frequency,
        sample[0].start_date if sample else "",
        sample[-1].end_date if sample else "",
    )
    for row, predicted, residual in zip(sample, predictions, residuals, strict=True):
        row.fitted_return = float(predicted)
        row.residual = float(residual)
    return fit


def rolling_regression(
    sample: list[RegressionObservation], frequency: Frequency, window: int
) -> list[RollingRegressionPoint]:
    result = []
    for end in range(window, len(sample) + 1):
        subset = sample[end - window : end]
        point = RollingRegressionPoint(date=subset[-1].end_date)
        if any(a.end_date != b.start_date for a, b in itertools.pairwise(subset)):
            point.reason = "Finestra incompleta: contiene periodi esclusi."
        else:
            try:
                # Do not replace the full-sample fitted returns in the export.
                point.fit = fit_sample([row.model_copy() for row in subset], frequency)
            except RegressionError as exc:
                point.reason = str(exc)
        result.append(point)
    return result
