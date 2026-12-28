import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from app.core.application_warnings import diagnostic_warning
from app.schemas.factor_analysis import (
    AnalysisFactor,
    FactorAnalysisRequest,
    FactorAnalysisResult,
    FactorHistoryCheck,
    FactorSample,
    FactorTarget,
    HistorySource,
)
from app.services.factors.analysis_sources import (
    AnalysisSource,
    load_factor,
    target_series,
)
from app.services.factors.attribution import attribute_sample
from app.services.factors.regression import (
    RegressionError,
    longest_continuous,
    minimum_observations,
    sample_returns,
)
from app.services.factors.sources import FRENCH_RISK_FREE, french_model_series
from app.services.factors.statistics import analyze_sample


def period_value(
    source: AnalysisSource, left: date, right: date, frequency: str
) -> float | None:
    if source.levels:
        a, b = source.values.get(left), source.values.get(right)
        value = (
            b / a - 1 if a is not None and b is not None and a > 0 and b > 0 else None
        )
    else:
        label = pd.Period(
            right, freq="M" if frequency == "monthly" else "W-FRI"
        ).end_time.date()
        value = source.values.get(label)
    return value if value is not None and math.isfinite(value) else None


@dataclass
class PreparedSample:
    target: FactorTarget
    levels: dict[date, float]
    sources: list[AnalysisSource]
    monetary: AnalysisSource | None
    selections: list[AnalysisFactor]
    rf_id: str | None
    sample: list[FactorSample]
    excluded: int
    messages: list[str]


def _model_selections(
    request: FactorAnalysisRequest, messages: list[str]
) -> tuple[list[AnalysisFactor], str | None]:
    """I fattori e il riferimento monetario. Il modello French ha i suoi, fissi."""
    selections = list(request.factors)
    rf_id = request.risk_free_series_id
    if request.model != "french":
        return selections, rf_id
    ids = french_model_series(request.include_momentum)
    if selections and [(f.source, f.id) for f in selections] != [
        ("series", id) for id in ids
    ]:
        raise RegressionError(
            "Il modello French usa il gruppo Developed predefinito, nello stesso ordine."
        )
    selections = selections or [
        AnalysisFactor(source="series", id=id, role="equity" if i == 0 else "style")
        for i, id in enumerate(ids)
    ]
    if rf_id and rf_id != FRENCH_RISK_FREE:
        raise RegressionError(
            "French Developed richiede il riferimento RF USA della stessa fonte."
        )
    messages.append(
        diagnostic_warning(
            "factor_analysis.french_developed_analizza_azioni_dei.c9e014",
            "French Developed analizza azioni dei mercati sviluppati in USD: non è un modello completo del rischio obbligazionario, emergente o valutario in EUR.",
        )
    )
    return selections, FRENCH_RISK_FREE


def _check_risk_free(
    request: FactorAnalysisRequest,
    sources: list[AnalysisSource],
    monetary: AnalysisSource | None,
    messages: list[str],
) -> None:
    """Un fattore gia' in eccesso vuole un riferimento monetario coerente, e le serie
    French vogliono quello della stessa revisione."""
    excess = any(s.description.kind == "excess_return" for s in sources)
    if monetary is None and excess:
        raise RegressionError(
            "Un fattore già in eccesso richiede un riferimento monetario coerente anche per il portafoglio."
        )
    if request.model == "french":
        hashes = {
            s.description.revision.source_checksum for s in [*sources[:5], monetary]
        }
        if len(hashes) != 1:
            raise RegressionError(
                "Le cinque serie French e RF devono provenire dalla stessa revisione del dataset."
            )
    for source in sources:
        if source.description.selection.id == "french-developed-mkt-rf" and (
            not monetary
            or monetary.description.selection.id != "french-developed-rf"
            or monetary.description.revision.source_checksum
            != source.description.revision.source_checksum
        ):
            raise RegressionError(
                "Mkt-RF French richiede RF French dalla stessa revisione, anche in un modello personalizzato."
            )
    if request.model != "french" and excess:
        messages.append(
            diagnostic_warning(
                "factor_analysis.per_le_serie_csv_gi.e9a8e8",
                "Per le serie CSV già in eccesso verifica che la fonte usi lo stesso riferimento monetario scelto: la sola valuta non lo garantisce.",
            )
        )


def _factor_rows(
    sampled: list,
    sources: list[AnalysisSource],
    monetary: AnalysisSource | None,
    frequency: str,
) -> list[FactorSample]:
    """Le righe del campione con il valore di ogni fattore; senza un valore si saltano."""
    sample = []
    for row in sampled:
        left = date.fromisoformat(row.start_date)
        right = date.fromisoformat(row.end_date)
        rf = period_value(monetary, left, right, frequency) if monetary else 0.0
        values = [period_value(s, left, right, frequency) for s in sources]
        if rf is None or any(v is None for v in values):
            continue
        sample.append(
            FactorSample(
                start_date=row.start_date,
                end_date=row.end_date,
                portfolio_return=row.portfolio_return,
                risk_free_return=rf if monetary else None,
                target_return=row.portfolio_return - rf,
                factors={
                    s.description.key: v - rf if monetary and s.subtract_rf else v
                    for s, v in zip(sources, values, strict=True)
                },
            )
        )
    return sample


def _span(name: str, role: str, values: dict) -> HistorySource:
    """Il primo e l'ultimo dato di una serie: dice quale fonte accorcia il campione."""
    days = sorted(d for d, v in values.items() if v is not None)
    return HistorySource(
        name=name,
        role=role,
        start_date=days[0].isoformat() if days else None,
        end_date=days[-1].isoformat() if days else None,
    )


class FactorAnalysisService:
    def check(self, user_id: str, request: FactorAnalysisRequest) -> FactorHistoryCheck:
        """Quanti periodi userebbe il calcolo e da dove viene il limite."""
        prepared = self._prepare(user_id, request)
        sample = prepared.sample
        sources = [
            _span(prepared.target.name, "target", prepared.levels),
            *[_span(s.description.name, "factor", s.values) for s in prepared.sources],
        ]
        if prepared.monetary:
            sources.append(
                _span(
                    prepared.monetary.description.name,
                    "monetary",
                    prepared.monetary.values,
                )
            )
        return FactorHistoryCheck(
            observations=len(sample),
            minimum=minimum_observations(request.frequency, len(prepared.sources)),
            start_date=sample[0].start_date if sample else None,
            end_date=sample[-1].end_date if sample else None,
            rolling_estimates=max(0, len(sample) - request.rolling_window + 1),
            sources=sources,
            excluded=prepared.target.excluded,
        )

    def build(
        self,
        user_id: str,
        request: FactorAnalysisRequest,
        *,
        align_with: FactorAnalysisRequest | None = None,
    ) -> FactorAnalysisResult:
        prepared = self._prepare(user_id, request, align_with=align_with)
        target, sources, monetary = (
            prepared.target,
            prepared.sources,
            prepared.monetary,
        )
        selections, rf_id = prepared.selections, prepared.rf_id
        sample, excluded, messages = (
            prepared.sample,
            prepared.excluded,
            prepared.messages,
        )
        keys = [s.description.key for s in sources]
        fit, rolling, diagnostic, validation, comparison = analyze_sample(
            sample, keys, request.frequency, request.rolling_window
        )
        if comparison:
            comparison.name = f"Solo {sources[0].description.name}"
        if not rolling:
            messages.append(
                diagnostic_warning(
                    "factor_analysis.rolling_non_disponibile_osservazioni_finestra.f9890b",
                    f"Rolling non disponibile: {len(sample)} osservazioni, finestra richiesta {request.rolling_window}.",
                )
            )
        if any(value is not None and value > 5 for value in diagnostic.vif.values()):
            messages.append(
                diagnostic_warning(
                    "factor_analysis.vif_superiore_a_alcuni_fattori.cff0b7",
                    "VIF superiore a 5: alcuni fattori sono difficili da distinguere. I beta possono essere instabili anche con R² elevato.",
                )
            )
        if diagnostic.influential_count:
            messages.append(
                diagnostic_warning(
                    "factor_analysis.periodi_influenti_cook_n_o.32e44c",
                    f"{diagnostic.influential_count} periodi influenti (Cook > 4/n o residuo studentizzato oltre ±3); nessun dato rimosso automaticamente.",
                )
            )
        roles = {f.role for f in selections}
        if {"rates", "credit"}.issubset(roles):
            messages.append(
                diagnostic_warning(
                    "factor_analysis.un_etf_obbligazionario_societario_incorpora.86bc69",
                    "Un ETF obbligazionario societario incorpora sia tassi sia credito: verifica sovrapposizioni e VIF prima di leggere i beta come rischi separati.",
                )
            )
        if "fx" in roles:
            messages.append(
                diagnostic_warning(
                    "factor_analysis.i_proxy_convertiti_nella_valuta.c34169",
                    "I proxy convertiti nella valuta dell'analisi possono già contenere effetto cambio. Il beta FX è condizionato agli altri fattori, non una percentuale di esposizione valutaria.",
                )
            )
        if any(not s.levels for s in sources):
            messages.append(
                diagnostic_warning(
                    "factor_analysis.le_serie_periodiche_sono_allineate.89cc46",
                    "Le serie periodiche sono allineate per mese/settimana di calendario; i prezzi usano l'ultima data comune entro quattro giorni dalla chiusura. Mercati e orari di valorizzazione possono differire.",
                )
            )
        messages.extend(
            [
                diagnostic_warning(
                    "factor_analysis.beta_come_sensibilit_non_pesi.bd1d5c",
                    "Beta come sensibilità, non pesi o cause. R² descrive variabilità; l'intercetta dipende dai fattori scelti e non prova abilità.",
                ),
                diagnostic_warning(
                    "factor_analysis.verifica_cronologica_condizionale_ogni_stima.318c12",
                    "Verifica cronologica condizionale: ogni stima usa soltanto periodi precedenti, ma i fattori del periodo di verifica sono osservati. Non è una previsione dei mercati. Nelle simulazioni non corregge la selezione ex post degli strumenti.",
                ),
                diagnostic_warning(
                    "factor_analysis.la_verifica_usa_le_revisioni.387a4d",
                    "La verifica usa le revisioni delle fonti selezionate oggi, non un archivio delle pubblicazioni disponibili a ogni data storica.",
                ),
                diagnostic_warning(
                    "factor_analysis.diagnostica_esplorativa_vif_condizionamento_sui.b93776",
                    "Diagnostica esplorativa: VIF/condizionamento sui regressori standardizzati; test congiunto HAC. I test sui residui non sono corretti per confronti multipli e non certificano il modello.",
                ),
            ]
        )
        pinned = request.model_copy(
            update={
                "factors": [s.description.selection for s in sources],
                "risk_free_series_id": rf_id,
                "risk_free_revision_id": monetary.description.revision.id
                if monetary
                else None,
            }
        )
        return FactorAnalysisResult(
            configuration=pinned,
            generated_at=datetime.now(UTC).isoformat(),
            target=target,
            factors=[s.description for s in sources],
            monetary=monetary.description if monetary else None,
            return_basis="excess_returns" if monetary else "total_returns",
            fit=fit,
            rolling=rolling,
            diagnostics=diagnostic,
            validation=validation,
            comparison=comparison,
            attribution=attribute_sample(sample, fit, request.frequency),
            sample=sample,
            excluded_periods=excluded,
            warnings=messages,
        )

    def _prepare(
        self,
        user_id: str,
        request: FactorAnalysisRequest,
        *,
        align_with: FactorAnalysisRequest | None = None,
    ) -> PreparedSample:
        end = min(request.end or date.today(), date.today() - timedelta(days=1))
        start = request.start or date(1990, 1, 1)
        target, levels, invalid, messages = target_series(user_id, request, start, end)
        if not levels:
            raise RegressionError(
                "Nessuno storico utilizzabile nella valuta scelta. Verifica prezzi e cambi."
            )
        start = max(start, min(levels))
        selections, rf_id = _model_selections(request, messages)
        sources = [
            load_factor(f, request.currency, request.frequency, start, end)
            for f in selections
        ]
        monetary = (
            load_factor(
                AnalysisFactor(
                    source="series", id=rf_id, revision_id=request.risk_free_revision_id
                ),
                request.currency,
                request.frequency,
                start,
                end,
                monetary=True,
            )
            if rf_id
            else None
        )
        _check_risk_free(request, sources, monetary, messages)
        common = set(levels)
        if align_with is not None:
            _, other_levels, other_invalid, _ = target_series(
                user_id, align_with, request.start or date(1990, 1, 1), end
            )
            common &= set(other_levels)
            invalid = invalid | other_invalid
            messages.append(
                diagnostic_warning(
                    "factor_analysis.stima_ricalcolata_sulle_date_comuni.1de20b",
                    "Stima ricalcolata sulle date comuni al portafoglio e al modello obiettivo; può differire dall'analisi individuale.",
                )
            )
        for source in [*sources, *([monetary] if monetary else [])]:
            if source.levels:
                common &= {
                    d for d, v in source.values.items() if v is not None and v > 0
                }
        sampled, excluded = sample_returns(
            levels,
            {d: levels[d] for d in common},
            request.frequency,
            start,
            end,
            invalid,
        )
        sample = _factor_rows(sampled, sources, monetary, request.frequency)
        excluded += len(sampled) - len(sample)
        continuous = longest_continuous(sample)
        if len(sample) != len(continuous):
            messages.append(
                diagnostic_warning(
                    "factor_analysis.usato_il_tratto_continuo_pi.d91b70",
                    "Usato il tratto continuo più lungo, il più recente a parità: nessuna compressione dei periodi mancanti nei ritardi HAC.",
                )
            )
            excluded += len(sample) - len(continuous)
        return PreparedSample(
            target=target,
            levels=levels,
            sources=sources,
            monetary=monetary,
            selections=selections,
            rf_id=rf_id,
            sample=continuous,
            excluded=excluded,
            messages=messages,
        )
