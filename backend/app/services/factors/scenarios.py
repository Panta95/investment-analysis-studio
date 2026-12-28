"""Read-only, ex-post scenarios; never rebalances or predicts shock probabilities."""

import itertools
import math
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd

from app.core.application_warnings import diagnostic_warning
from app.db.portfolios import enabled_positions, get_portfolio
from app.db.transactions import list_transactions
from app.schemas.factor_analysis import FactorAnalysisResult
from app.schemas.factor_scenarios import (
    ActiveRisk,
    FactorScenarioRequest,
    FactorScenarioResult,
    FactorShock,
    HistoricalPoint,
    HistoricalReplay,
    HistoricalSelection,
    HistoricalWindow,
    ShockImpact,
)
from app.services.errors import NotFoundError
from app.services.factors.analysis import FactorAnalysisService
from app.services.factors.regression import RegressionError

WINDOWS = {
    "financial_crisis": HistoricalWindow(
        name="Crisi finanziaria · settembre 2008–marzo 2009",
        start=date(2008, 9, 1),
        end=date(2009, 3, 31),
        context_source="https://www.federalreservehistory.org/essays/great-recession-and-its-aftermath",
    ),
    "covid": HistoricalWindow(
        name="Shock Covid · febbraio–marzo 2020",
        start=date(2020, 2, 1),
        end=date(2020, 3, 31),
        context_source="https://www.nber.org/news/business-cycle-dating-committee-announcement-june-8-2020",
    ),
    "inflation_2022": HistoricalWindow(
        name="Azioni e tassi · anno 2022",
        start=date(2022, 1, 1),
        end=date(2022, 12, 31),
        context_source="https://www.ecb.europa.eu/press/financial-stability-publications/fsr/html/ecb.fsr202211~6383d08c21.en.html",
    ),
}


def historical_window(selection: HistoricalSelection) -> HistoricalWindow:
    if selection.episode != "custom":
        return WINDOWS[selection.episode]
    return HistoricalWindow(
        name="Periodo personalizzato",
        start=selection.start,
        end=selection.end,
        window_convention="Intervallo scelto dall'utente; si usano soltanto periodi di calendario completi.",
    )


def replay_history(
    result: FactorAnalysisResult, window: HistoricalWindow
) -> HistoricalReplay:
    """Require the whole episode in the fitted sample; never silently truncate it.

    Reconstructed = alpha + beta*f + RF, using global ex-post coefficients.
    Observed/simulated and reconstructed paths each compound their own returns.
    The sum of fitted historical returns is never passed off as a compounded loss.
    """
    rule = "M" if result.configuration.frequency == "monthly" else "W-FRI"
    expected = [
        p
        for p in pd.period_range(window.start, window.end, freq=rule)
        if p.start_time.date() >= window.start and p.end_time.date() <= window.end
    ]
    wanted = set(expected)
    rows = [p for p in result.sample if pd.Period(p.end_date, freq=rule) in wanted]
    args = dict(
        actual_kind="observed_twr"
        if result.configuration.perspective == "actual_history"
        else "composition_simulation",
        expected_periods=len(expected),
        available_periods=len(rows),
    )
    if (
        not expected
        or len(rows) != len(expected)
        or any(
            pd.Period(row.end_date, freq=rule) != period
            for row, period in zip(rows, expected)
        )
        or any(a.end_date != b.start_date for a, b in itertools.pairwise(rows))
    ):
        return HistoricalReplay(
            status="unavailable",
            reason="L'intero episodio non è coperto dal campione di stima: amplia l'intervallo o verifica prezzi, fattori e cambi. Nessun risultato parziale o riempimento dei dati mancanti.",
            **args,
        )
    actual, reconstructed = 1.0, 1.0
    invalid_reconstruction = False
    points = []
    for row in rows:
        fitted = row.fitted_return + (row.risk_free_return or 0.0)
        actual *= 1 + row.portfolio_return
        invalid_reconstruction |= fitted <= -1
        if not invalid_reconstruction:
            reconstructed *= 1 + fitted
        if not math.isfinite(actual) or not math.isfinite(reconstructed):
            raise RegressionError(
                "Scenario storico fuori scala numerica: riduci l'intervallo."
            )
        points.append(
            HistoricalPoint(
                start_date=row.start_date,
                end_date=row.end_date,
                factors=row.factors,
                risk_free_return=row.risk_free_return,
                actual_return=row.portfolio_return,
                reconstructed_return=fitted,
                actual_cumulative_return=actual - 1,
                reconstructed_cumulative_return=None
                if invalid_reconstruction
                else reconstructed - 1,
            )
        )
    return HistoricalReplay(
        status="outside_linear_range" if invalid_reconstruction else "available",
        reason="Il modello produce almeno un rendimento ≤ −100%: percorso composto ricostruito non interpretabile e omesso, senza limitarlo artificialmente."
        if invalid_reconstruction
        else None,
        start_date=rows[0].start_date,
        end_date=rows[-1].end_date,
        actual_compounded_return=actual - 1,
        reconstructed_compounded_return=None
        if invalid_reconstruction
        else reconstructed - 1,
        points=points,
        **args,
    )


def shock_impact(result: FactorAnalysisResult, shock: FactorShock) -> ShockImpact:
    keys = {f.key for f in result.factors}
    if set(shock.values) != keys:
        raise RegressionError(
            "Specifica uno shock per ciascun fattore del modello, anche zero; non aggiungere fattori diversi."
        )
    beta = {c.name: c.estimate for c in result.fit.coefficients}
    contributions = {}
    outside = []
    for factor in result.factors:
        value = shock.values[factor.key]
        # Native points for macro rates/spreads, decimal changes elsewhere.
        limit = 10000 if factor.unit == "basis_points" else 10
        if abs(value) > limit:
            raise RegressionError(
                f"{factor.name}: shock fuori scala; verifica l'unità del fattore."
            )
        contributions[factor.key] = beta[factor.key] * value
        history = [p.factors[factor.key] for p in result.sample]
        if value < min(history) or value > max(history):
            outside.append(factor.key)
    total = math.fsum(contributions.values())
    if not math.isfinite(total):
        raise RegressionError("Impatto dello shock fuori scala numerica.")
    return ShockImpact(
        factor_contributions=contributions,
        total_impact=total,
        outside_sample_keys=outside,
        outside_linear_range=total <= -1,
    )


def compare_risk(
    primary: FactorAnalysisResult, objective: FactorAnalysisResult
) -> ActiveRisk:
    def coordinates(result):
        return [
            (p.start_date, p.end_date, p.factors, p.risk_free_return)
            for p in result.sample
        ]

    if (
        coordinates(primary) != coordinates(objective)
        or primary.configuration.currency != objective.configuration.currency
        or primary.configuration.frequency != objective.configuration.frequency
        or primary.return_basis != objective.return_basis
    ):
        raise RegressionError(
            "Il confronto richiede date, fattori e riferimento monetario identici."
        )
    beta_a = {p.name: p.estimate for p in primary.fit.coefficients}
    beta_b = {p.name: p.estimate for p in objective.fit.coefficients}
    keys = [f.key for f in primary.factors]
    beta = np.array([beta_a[k] - beta_b[k] for k in keys])
    x = np.array([[p.factors[k] for k in keys] for p in primary.sample])
    residual_a = np.array([p.residual for p in primary.sample])
    residual_b = np.array([p.residual for p in objective.sample])
    residual = residual_a - residual_b
    active = np.array(
        [
            a.portfolio_return - b.portfolio_return
            for a, b in zip(primary.sample, objective.sample, strict=True)
        ]
    )
    systematic = x @ beta

    def cov(a, b):
        return float((a - a.mean()) @ (b - b.mean()) / (len(a) - 1))

    variance, sys_variance, res_variance = (
        cov(active, active),
        cov(systematic, systematic),
        cov(residual, residual),
    )
    cross = cov(systematic, residual)
    return ActiveRisk(
        observations=len(active),
        variance=variance,
        systematic_variance=sys_variance,
        residual_variance=res_variance,
        residual_covariance=cov(residual_a, residual_b),
        systematic_residual_covariance=cross,
        tracking_error_annualized_pct=math.sqrt(
            variance * primary.attribution.risk.periods_per_year
        )
        * 100,
        reconciliation_error=variance - sys_variance - res_variance - 2 * cross,
        beta_differences=dict(zip(keys, beta, strict=True)),
    )


def check_supported(user_id: str, portfolio_id: str, *, objective=False):
    portfolio = get_portfolio(portfolio_id, user_id)
    if portfolio is None:
        raise NotFoundError("Portafoglio o modello obiettivo non trovato.")
    if objective and portfolio["kind"] == "real":
        raise RegressionError(
            "L'obiettivo deve essere un modello a pesi o quote, non un altro portafoglio reale."
        )
    positions = (
        list_transactions(portfolio_id)
        if portfolio["kind"] == "real"
        else enabled_positions(portfolio)
    )
    if any(
        p.get("instrument_type") not in {"etf", "fund", "stock", "index"}
        for p in positions
    ):
        raise RegressionError(
            "Gli scenari richiedono ETF, fondi, azioni o indici. Bond diretti, certificati e strategie non lineari richiedono un modello dedicato; nessuna posizione viene ignorata."
        )


class FactorScenarioService:
    def build(
        self, user_id: str, request: FactorScenarioRequest
    ) -> FactorScenarioResult:
        check_supported(user_id, request.configuration.portfolio_id)
        objective_request = None
        if request.objective_portfolio_id:
            check_supported(user_id, request.objective_portfolio_id, objective=True)
            objective_request = request.configuration.model_copy(
                update={
                    "portfolio_id": request.objective_portfolio_id,
                    "perspective": "model",
                    "rebalancing": request.objective_rebalancing,
                }
            )
        service = FactorAnalysisService()
        primary = service.build(
            user_id, request.configuration, align_with=objective_request
        )
        objective = None
        active_risk = None
        if objective_request:
            objective_request = primary.configuration.model_copy(
                update={
                    "portfolio_id": request.objective_portfolio_id,
                    "perspective": "model",
                    "rebalancing": request.objective_rebalancing,
                }
            )
            objective = service.build(
                user_id, objective_request, align_with=primary.configuration
            )
            active_risk = compare_risk(primary, objective)
        window = historical_window(request.historical)
        return FactorScenarioResult(
            configuration=request.model_copy(
                update={"configuration": primary.configuration}
            ),
            generated_at=datetime.now(UTC).isoformat(),
            primary=primary,
            objective=objective,
            active_risk=active_risk,
            historical_window=window,
            primary_history=replay_history(primary, window),
            objective_history=replay_history(objective, window) if objective else None,
            primary_shock=shock_impact(primary, request.shock)
            if request.shock
            else None,
            objective_shock=shock_impact(objective, request.shock)
            if objective and request.shock
            else None,
            warnings=[
                diagnostic_warning(
                    "factor_scenarios.ricostruzione_storica_ex_post_con.7649e8",
                    "Ricostruzione storica ex post con intercetta, beta globali e RF; residuo escluso. Usa soltanto episodi interamente coperti dal campione di stima, non è una previsione fuori campione né una ricostruzione prima dell'esistenza degli strumenti.",
                ),
                diagnostic_warning(
                    "factor_scenarios.finestre_storiche_convenzionali_periodi_completi.37a221",
                    "Finestre storiche convenzionali, periodi completi mensili o settimanali. I confini effettivi possono precedere le date selezionate per usare l'ultimo prezzo comune; fonti e revisioni sono quelle dell'analisi, non un archivio delle pubblicazioni dell'epoca.",
                ),
                diagnostic_warning(
                    "factor_scenarios.shock_simultanei_per_un_solo.b75871",
                    "Shock simultanei per un solo periodo alla frequenza della stima, nelle unità dei regressori: impatto β·shock rispetto a fattori zero. Intercetta, RF e residuo esclusi dall'impatto; non è un rendimento totale previsto. Nessuna probabilità o intervallo di perdita assegnato.",
                ),
                diagnostic_warning(
                    "factor_scenarios.verifica_coerenza_economica_e_sovrapposizioni.375262",
                    "Verifica coerenza economica e sovrapposizioni: lo shock di un ETF obbligazionario è un rendimento del proxy, non una variazione del tasso o dello spread; i fattori FX possono già essere inclusi nei proxy convertiti. Il sistema non traduce automaticamente tassi in prezzi né converte spread valutari.",
                ),
                diagnostic_warning(
                    "factor_scenarios.beta_correlazioni_e_liquidit_possono.6e635d",
                    "Beta, correlazioni e liquidità possono cambiare nelle crisi. Linearità senza convexity, opzioni o variazioni di leva; ETF/fondi con strategie non lineari non sono identificabili automaticamente e richiedono un'analisi dedicata.",
                ),
                diagnostic_warning(
                    "factor_scenarios.confronto_del_rischio_sulle_stesse.e6da19",
                    "Confronto del rischio sulle stesse date, valuta, fattori e revisioni. L'obiettivo è simulato con pesi scelti oggi e ribilanciamento dichiarato; nessuna modifica a posizioni o modello obiettivo memorizzato.",
                ),
            ],
        )
