"""Pure moments and simulation. No database, HTTP or source-provider access."""

import math

import numpy as np

from app.services.errors import ServiceError

METHODOLOGY = "cma-lognormal-monthly-v1"
PATHS = 10000
BLOCK = 500
CORRELATION_LIMIT = 0.005


class SimulationCancelled(Exception):
    pass


def repair_correlation(matrix, *, log_conversion=False):
    """Higham alternating projections with Dykstra correction, unit diagonal."""
    matrix = np.asarray(matrix, dtype=float)
    if (
        matrix.ndim != 2
        or matrix.shape[0] != matrix.shape[1]
        or not np.isfinite(matrix).all()
    ):
        raise ServiceError("Matrice di correlazione non valida.")
    if (
        np.max(np.abs(matrix)) > 1 + (CORRELATION_LIMIT if log_conversion else 1e-10)
        or not np.allclose(matrix, matrix.T, atol=1e-10, rtol=0)
        or not np.allclose(np.diag(matrix), 1, atol=1e-10, rtol=0)
    ):
        raise ServiceError(
            "Correlazioni fuori intervallo, asimmetriche o diagonale diversa da uno."
        )
    matrix = (matrix + matrix.T) / 2
    if np.linalg.eigvalsh(matrix).min() >= -1e-12:
        return matrix, 0.0
    current = matrix.copy()
    correction = np.zeros_like(current)
    for _ in range(1000):
        residual = current - correction
        eig, vectors = np.linalg.eigh(residual)
        projected = (vectors * np.maximum(eig, 0)) @ vectors.T
        correction = projected - residual
        previous = current
        current = projected.copy()
        np.fill_diagonal(current, 1)
        if (
            np.max(np.abs(current - previous)) < 1e-13
            and np.linalg.eigvalsh(current).min() >= -1e-11
        ):
            break
    else:
        raise ServiceError("La rettifica della matrice non converge.")
    change = float(np.max(np.abs(current - matrix)))
    if change > CORRELATION_LIMIT + 1e-10:
        raise ServiceError(
            f"Matrice incompatibile: rettifica necessaria {change:.6f}, superiore a 0,005 per coefficiente."
        )
    return current, change


def lognormal_parameters(mu, sigma, correlation):
    """Exact annual simple-return moments => annual log-return moments."""
    mu, sigma = np.asarray(mu), np.asarray(sigma)
    if not np.isfinite(mu).all() or np.any(mu <= -1) or np.any(sigma < 0):
        raise ServiceError("Momenti annuali non validi.")
    corr, raw_change = repair_correlation(correlation)
    covariance = np.outer(sigma, sigma) * corr
    ratio = covariance / np.outer(1 + mu, 1 + mu)
    if np.any(ratio <= -1):
        raise ServiceError("Correlazioni incompatibili con rendimenti lognormali.")
    log_cov = np.log1p(ratio)
    log_sigma = np.sqrt(np.maximum(np.diag(log_cov), 0))
    active = log_sigma > 0
    log_change = 0.0
    if active.any():
        subset = np.ix_(active, active)
        denom = np.outer(log_sigma[active], log_sigma[active])
        log_corr = log_cov[subset] / denom
        fixed, log_change = repair_correlation(log_corr, log_conversion=True)
        log_cov[subset] = fixed * denom
    effective_cov = np.outer(1 + mu, 1 + mu) * np.expm1(log_cov)
    effective_corr = corr.copy()
    positive = sigma > 0
    if positive.any():
        subset = np.ix_(positive, positive)
        effective_corr[subset] = effective_cov[subset] / np.outer(
            sigma[positive], sigma[positive]
        )
    total_change = float(np.max(np.abs(effective_corr - correlation)))
    if total_change > CORRELATION_LIMIT + 1e-10:
        raise ServiceError(
            "La calibrazione lognormale richiede una rettifica complessiva superiore a 0,005."
        )
    log_mu = np.log1p(mu) - np.diag(log_cov) / 2
    eig, vectors = np.linalg.eigh(log_cov)
    factor = vectors * np.sqrt(np.maximum(eig, 0))
    return {
        "mu": mu.tolist(),
        "sigma": sigma.tolist(),
        "correlation": effective_corr.tolist(),
        "covariance": effective_cov.tolist(),
        "log_mu": log_mu.tolist(),
        "log_covariance": log_cov.tolist(),
        "factor": factor.tolist(),
        "correction": {
            "arithmetic_max": raw_change,
            "log_max": log_change,
            "effective_max": total_change,
        },
        "compound_model_pct": (np.expm1(log_mu) * 100).tolist(),
    }


def allocation_statistics(allocation, scenario, assets):
    weights = np.array(allocation["weights"])
    exposures = np.array(allocation["exposure_matrix"])
    costs = np.array(allocation["costs"])
    asset_weights = weights @ exposures
    mu = np.array(scenario["mu"])
    covariance = np.array(scenario["covariance"])
    # One-year buy-and-hold moment at initial weights, costs deducted annually.
    # The compound/rebalanced terminal result is computed by simulation instead.
    net_exposure = (weights * (1 - costs)) @ exposures
    annual_return = float(np.sum(weights * ((exposures @ (1 + mu)) * (1 - costs) - 1)))
    variance = max(0, float(net_exposure @ covariance @ net_exposure))
    contributions = net_exposure * (covariance @ net_exposure)
    return {
        "arithmetic_pct": annual_return * 100,
        "volatility_pct": math.sqrt(variance) * 100,
        "risk_contributions": [
            {
                "asset_id": a["id"],
                "name": a["name"],
                "weight_pct": float(asset_weights[i] * 100),
                "variance_contribution": float(contributions[i]),
                "risk_pct": float(contributions[i] / variance * 100)
                if variance > 1e-16
                else None,
            }
            for i, a in enumerate(assets)
        ],
        "moments_convention": "Momenti annuali ai pesi iniziali, dopo i costi annui; la traiettoria incorpora ribilanciamento e composizione mensile.",
    }


def simulate(
    snapshot, cancelled=lambda: False, progress=lambda value: None, *, paths=PATHS
):
    config = snapshot["configuration"]
    months = config["years"] * 12
    capital = float(config["capital"])
    allocations = snapshot["allocations"]
    scenarios = snapshot["scenarios"]
    assets = snapshot["assets"]
    results = []
    for si, scenario in enumerate(scenarios):
        rng = np.random.Generator(np.random.PCG64(config["seed"]))
        tracks = [np.empty((paths, months + 1)) for _ in allocations]
        drawdowns = [np.zeros(paths) for _ in allocations]
        for track in tracks:
            track[:, 0] = capital
        for start in range(0, paths, BLOCK):
            if cancelled():
                raise SimulationCancelled()
            end = min(start + BLOCK, paths)
            count = end - start
            shocks = rng.standard_normal((count, months, len(assets)))
            log_returns = (
                shocks @ (np.array(scenario["factor"]).T / math.sqrt(12))
                + np.array(scenario["log_mu"]) / 12
            )
            with np.errstate(over="raise", invalid="raise"):
                gross = np.exp(log_returns)
                for ai, allocation in enumerate(allocations):
                    weights = np.array(allocation["weights"])
                    exposure = np.array(allocation["exposure_matrix"])
                    fee = np.exp(np.log1p(-np.array(allocation["costs"])) / 12)
                    holdings = np.tile(capital * weights, (count, 1))
                    peak = np.full(count, capital)
                    for month in range(months):
                        if month % 12 == 0 and cancelled():
                            raise SimulationCancelled()
                        holdings *= (gross[:, month] @ exposure.T) * fee
                        wealth = holdings.sum(axis=1)
                        if not np.isfinite(wealth).all() or np.any(wealth <= 0):
                            raise ServiceError(
                                "Simulazione fuori scala numerica: rivedi le ipotesi."
                            )
                        tracks[ai][start:end, month + 1] = wealth
                        peak = np.maximum(peak, wealth)
                        drawdowns[ai][start:end] = np.maximum(
                            drawdowns[ai][start:end], 1 - wealth / peak
                        )
                        if config["rebalancing"] == "monthly" or (
                            config["rebalancing"] == "yearly" and (month + 1) % 12 == 0
                        ):
                            holdings = wealth[:, None] * weights
            progress((si + end / paths) / len(scenarios))
        for ai, allocation in enumerate(allocations):
            terminal = tracks[ai][:, -1]
            quantiles = np.quantile(tracks[ai], [0.05, 0.25, 0.5, 0.75, 0.95], axis=0)
            inflation_factor = (1 + scenario["inflation_pct"] / 100) ** config["years"]
            worst_count = max(1, math.ceil(paths * 0.05))
            worst = np.partition(terminal, worst_count - 1)[:worst_count]
            stats = allocation_statistics(allocation, scenario, assets)
            results.append(
                {
                    **stats,
                    "allocation_id": allocation["id"],
                    "allocation_name": allocation["name"],
                    "scenario_id": scenario["id"],
                    "scenario_name": scenario["name"],
                    "original": scenario["original"],
                    "inflation_pct": scenario["inflation_pct"],
                    "terminal_p05": float(quantiles[0, -1]),
                    "terminal_median": float(quantiles[2, -1]),
                    "terminal_p95": float(quantiles[4, -1]),
                    "terminal_real_median": float(quantiles[2, -1] / inflation_factor),
                    "probability_loss_pct": float(np.mean(terminal < capital) * 100),
                    "probability_real_loss_pct": float(
                        np.mean(terminal / inflation_factor < capital) * 100
                    ),
                    "expected_shortfall_pct": float((1 - worst.mean() / capital) * 100),
                    "drawdown_median_pct": float(np.median(drawdowns[ai]) * 100),
                    "drawdown_p95_pct": float(np.quantile(drawdowns[ai], 0.95) * 100),
                    "bands": [
                        {
                            "month": m,
                            **{
                                key: float(quantiles[q, m])
                                for q, key in enumerate(
                                    ("p05", "p25", "p50", "p75", "p95")
                                )
                            },
                        }
                        for m in range(months + 1)
                    ],
                }
            )
    return {"methodology": METHODOLOGY, "paths": paths, "results": results}
