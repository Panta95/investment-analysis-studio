"""Strict cache adapters and disclosed current-composition simulations."""

import itertools
import math
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from app.core.application_warnings import diagnostic_warning
from app.db.cache import get_prices
from app.db.factors import get_series
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import require_portfolio
from app.schemas.factor_analysis import (
    AnalysisFactor,
    CompositionWeight,
    FactorAnalysisRequest,
    FactorDescription,
    FactorTarget,
)
from app.services.composite_series import rebalanced_composite_values
from app.services.errors import NotFoundError
from app.services.factors.regression import RegressionError
from app.services.fx import get_rate_series
from app.services.portfolio_history import PortfolioHistoryService
from app.services.portfolios import PortfolioService
from app.services.real_portfolios import RealPortfolioService
from app.services.return_series import total_return_routes


@dataclass
class AnalysisSource:
    description: FactorDescription
    values: dict[date, float | None]
    levels: bool
    frequency: str
    subtract_rf: bool = False


def check_snapshot_fx(currencies: list[str | None]) -> None:
    for currency in set(currencies) - {None, "EUR"}:
        if not get_rate_series(currency, date.today(), date.today(), max_age_days=7):
            raise RegressionError(
                f"Per i pesi correnti aggiorna il cambio {currency}/EUR: serve un tasso degli ultimi sette giorni."
            )


def from_eur(
    values: dict[date, float], currency: str, start: date, end: date
) -> dict[date, float]:
    """Porta una serie in euro nella valuta dell'analisi (EUR o USD).

    Il tasso in cache vale euro per unita' di valuta estera: si divide.
    """
    if currency == "EUR":
        return values
    rates = get_rate_series(currency, start, end, max_age_days=7)
    if not rates:
        raise RegressionError(
            f"Per analizzare in {currency} servono i cambi storici {currency}/EUR in cache."
        )
    return {
        day: value / rates[day]
        for day, value in values.items()
        if day in rates and rates[day] > 0
    }


def card_levels(card_id: str, currency: str, start: date, end: date):
    card = get_instrument_card(card_id)
    if card is None:
        raise NotFoundError("Scheda del fattore o della composizione non trovata.")
    if card.get("instrument_type") not in {"etf", "fund", "stock", "index"}:
        raise RegressionError(
            "Le simulazioni e i proxy richiedono ETF, fondi, azioni o indici total return; obbligazioni dirette e certificati richiedono convenzioni dedicate."
        )
    if card.get("instrument_type") == "index" and card.get("total_return") is not True:
        raise RegressionError(
            f"{card.get('name')}: serve un indice total return verificato."
        )
    source_currency = card.get("currency")
    if not source_currency:
        raise RegressionError(f"{card.get('name')}: specifica la valuta della scheda.")
    for route in total_return_routes(card_id, card, start, end):
        rows = get_prices(route.provider, route.symbol, start, end)
        if not rows:
            continue
        if card.get("instrument_type") != "index" and any(
            r["adj_close"] is None for r in rows
        ):
            raise RegressionError(
                f"{card.get('name')}: la serie rettificata è incompleta. Aggiorna i prezzi."
            )
        quote_start = date.fromisoformat(str(rows[0]["date"]))
        quote_end = date.fromisoformat(str(rows[-1]["date"]))
        rates = get_rate_series(source_currency, quote_start, quote_end, max_age_days=7)
        eur = {
            date.fromisoformat(str(r["date"])): float(r["price"])
            * rates[date.fromisoformat(str(r["date"]))]
            for r in rows
            if r["price"] is not None
            and float(r["price"]) > 0
            and date.fromisoformat(str(r["date"])) in rates
        }
        return card, from_eur(eur, currency, quote_start, quote_end)
    raise RegressionError(f"{card.get('name')}: nessuno storico in cache.")


def load_factor(
    selection: AnalysisFactor,
    currency: str,
    frequency: str,
    start: date,
    end: date,
    monetary=False,
) -> AnalysisSource:
    key = f"{selection.source}:{selection.id}"
    if selection.source == "card":
        if monetary:
            raise RegressionError(
                "Il riferimento monetario deve essere una serie del catalogo."
            )
        card, values = card_levels(selection.id, currency, start, end)
        return AnalysisSource(
            FactorDescription(
                key=key,
                name=str(card.get("name") or selection.id),
                selection=selection,
                kind="total_return_proxy",
                unit="decimal_return",
                transformation=f"Rendimenti total return in {currency}; proxy investibile, non fattore puro.",
            ),
            values,
            True,
            "daily",
            True,
        )
    series = get_series(selection.id, selection.revision_id)
    meta = series.metadata
    if meta.currency != currency:
        raise RegressionError(
            f"{meta.name}: valuta {meta.currency}, analisi {currency}. I fattori del catalogo non vengono convertiti come prezzi."
        )
    if monetary:
        if meta.kind not in {
            "risk_free_index",
            "risk_free_return",
        } or meta.hedging not in {"not_applicable", "unhedged"}:
            raise RegressionError(
                "Scegli un riferimento monetario senza copertura valutaria nella valuta dell'analisi."
            )
    elif meta.kind not in {
        "total_return_index",
        "etf_proxy",
        "long_short",
        "excess_return",
        "macro_change",
    }:
        raise RegressionError(
            f"{meta.name}: il tipo di serie non è adatto come regressore."
        )
    levels = meta.kind in {"total_return_index", "etf_proxy", "risk_free_index"}
    if levels and meta.frequency != "daily":
        raise RegressionError(
            "Gli indici devono essere giornalieri per allineare esattamente gli estremi."
        )
    if not levels and meta.frequency != frequency:
        raise RegressionError(
            f"{meta.name}: scegli frequenza {meta.frequency}; rendimenti e variazioni non vengono ricampionati implicitamente."
        )
    pinned = selection.model_copy(update={"revision_id": series.current_revision.id})
    transform = (
        "Rapporto dei livelli sulle stesse date"
        if levels
        else "Rendimento già in eccesso: nessuna seconda sottrazione RF"
        if meta.kind == "excess_return"
        else "Spread long-short senza sottrazione RF"
        if meta.kind == "long_short"
        else "Valore del periodo, senza capitalizzazione"
        if meta.kind == "macro_change"
        else "Rendimento monetario del periodo"
    )
    return AnalysisSource(
        FactorDescription(
            key=key,
            name=meta.name,
            selection=pinned,
            kind=meta.kind,
            unit=series.stored_unit
            if meta.kind == "macro_change"
            else "decimal_return",
            transformation=transform,
            metadata=meta,
            revision=series.current_revision,
        ),
        {p.date: p.value for p in series.observations},
        levels,
        meta.frequency,
        meta.kind in {"total_return_index", "etf_proxy"},
    )


SIMULABLE_TYPES = {"etf", "fund", "stock", "index"}


def simulable_weights(
    weights: list[CompositionWeight],
) -> tuple[list[CompositionWeight], list[CompositionWeight]]:
    """Toglie obbligazioni dirette e certificati e riproporziona gli altri a 100.

    Non hanno una serie di rendimenti total return adatta (cedole e rimborso
    vanno trattati a parte): restano fuori dalla simulazione, dichiarati.
    """
    kept, excluded = [], []
    for weight in weights:
        card = get_instrument_card(weight.card_id)
        kind = card.get("instrument_type") if card else None
        (kept if kind in SIMULABLE_TYPES else excluded).append(weight)
    if not excluded:
        return weights, []
    if not kept:
        raise RegressionError(
            "La composizione contiene solo obbligazioni dirette o certificati: la simulazione richiede ETF, fondi, azioni o indici."
        )
    total = sum(w.weight_pct for w in kept)
    return [
        w.model_copy(update={"weight_pct": 100 * w.weight_pct / total}) for w in kept
    ], excluded


def _actual_history_target(user_id, request, start, end, real):
    """Lo storico vero del portafoglio reale, dalle operazioni registrate."""
    if not real:
        raise RegressionError(
            "Un modello non ha uno storico di operazioni: scegli Simulazione modello."
        )
    name, values, invalid, warnings = PortfolioHistoryService().regression_series(
        user_id, request.portfolio_id, request.start, end
    )
    values = from_eur(values, request.currency, min(values) if values else start, end)
    return (
        FactorTarget(
            name=name,
            costs="Flussi, dividendi e costi secondo le operazioni registrate.",
        ),
        values,
        invalid,
        warnings,
    )


def _valued_weights(positions, message: str) -> list[CompositionWeight]:
    """I pesi dai controvalori: servono tutti, positivi."""
    check_snapshot_fx([p.currency for p in positions])
    if not positions or any(
        p.market_value is None or p.market_value <= 0 for p in positions
    ):
        raise RegressionError(message)
    total = sum(p.market_value for p in positions)
    return [
        CompositionWeight(
            card_id=p.card_id,
            name=p.card_name or p.card_id,
            weight_pct=100 * p.market_value / total,
            price_date=p.price_date,
        )
        for p in positions
    ]


def _model_weights(portfolio) -> list[CompositionWeight]:
    """I pesi di un modello a pesi: quelli delle posizioni accese, positivi."""
    from app.db.portfolios import enabled_positions

    active = enabled_positions(portfolio)
    if any(not p.get("weight_pct") or p["weight_pct"] <= 0 for p in active):
        raise RegressionError(
            "Completa i pesi positivi delle posizioni attive del modello."
        )
    total = sum(p["weight_pct"] for p in active)
    return [
        CompositionWeight(
            card_id=p["card_id"],
            name=p.get("card_name") or p["card_id"],
            weight_pct=100 * p["weight_pct"] / total,
        )
        for p in active
    ]


def _composition_weights(user_id, request, portfolio, real):
    """I pesi di oggi del portafoglio o del modello, con gli avvisi da cui vengono."""
    if real:
        performance = RealPortfolioService().performance(user_id, request.portfolio_id)
        weights = _valued_weights(
            performance.positions,
            "Tutte le posizioni correnti devono essere valorizzate, senza escluderne nessuna.",
        )
        return weights, list(performance.warnings)
    if portfolio["allocation_mode"] == "weight":
        return _model_weights(portfolio), []
    composition = PortfolioService().composition(user_id, request.portfolio_id)
    weights = _valued_weights(
        composition.positions,
        "Servono quantità e valorizzazioni complete per il modello a quote.",
    )
    return weights, list(composition.warnings)


def _simulation_warnings(rebalancing) -> list[str]:
    return [
        diagnostic_warning(
            "factor_analysis_sources.simulazione_con_composizione_scelta_oggi.b0216f",
            "Simulazione con composizione scelta oggi: non rappresenta il rendimento effettivamente ottenuto e risente della selezione ex post degli strumenti. Nessuna estensione degli ETF con proxy nascosti.",
        ),
        diagnostic_warning(
            "factor_analysis_sources.ribilanciamento_alla_chiusura_della_prima.8be371",
            "Ribilanciamento alla chiusura della prima data comune del mese.",
        )
        if rebalancing == "monthly"
        else diagnostic_warning(
            "factor_analysis_sources.pesi_fissati_soltanto_all_inizio.d65895",
            "Pesi fissati soltanto all'inizio; successivamente evolvono con i prezzi (buy-and-hold).",
        ),
    ]


def target_series(user_id: str, request: FactorAnalysisRequest, start: date, end: date):
    portfolio = require_portfolio(request.portfolio_id, user_id=user_id)
    real = portfolio["kind"] == "real"
    if request.perspective == "actual_history":
        return _actual_history_target(user_id, request, start, end, real)
    if (request.perspective == "current_composition") != real:
        raise RegressionError(
            "La composizione corrente riguarda un portafoglio reale; per i modelli scegli Simulazione modello."
        )
    weights, warnings = _composition_weights(user_id, request, portfolio, real)
    if not weights:
        raise RegressionError("Composizione vuota: aggiungi posizioni attive.")
    weights, excluded = simulable_weights(weights)
    components = [card_levels(w.card_id, "EUR", start, end)[1] for w in weights]
    days = sorted(set.intersection(*(set(c) for c in components)))
    if len(days) < 2:
        raise RegressionError("Gli strumenti non hanno uno storico comune sufficiente.")
    labels = [f"p{i}" for i in range(len(components))]
    frame = pd.DataFrame(
        {
            "date": pd.to_datetime(days),
            **{
                label: [c[d] for d in days]
                for label, c in zip(labels, components, strict=True)
            },
        }
    )
    values, _ = rebalanced_composite_values(
        frame,
        labels=labels,
        weights=[w.weight_pct / 100 for w in weights],
        rebalancing=request.rebalancing,
        composite_name=portfolio["name"],
    )
    levels = from_eur(
        dict(zip(days, map(float, values), strict=True)), request.currency, start, end
    )
    invalid = set()
    for left, right in itertools.pairwise(days):
        if (right - left).days > 7:
            invalid.update(
                left + timedelta(days=i) for i in range(1, (right - left).days)
            )
    if not all(math.isfinite(value) and value > 0 for value in levels.values()):
        raise RegressionError("La simulazione contiene valori non validi.")
    warnings.extend(_simulation_warnings(request.rebalancing))
    return (
        FactorTarget(
            name=portfolio["name"],
            snapshot_date=date.today().isoformat(),
            simulation_start_date=days[0].isoformat(),
            weights=weights,
            excluded=excluded,
            rebalancing=request.rebalancing,
            costs="Costi di negoziazione, imposte e slippage esclusi; i costi interni già incorporati nei prezzi restano inclusi.",
        ),
        levels,
        invalid,
        warnings,
    )
