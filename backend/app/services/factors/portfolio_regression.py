"""Authenticated cache adapters for the pure regression engine."""

from datetime import UTC, date, datetime, timedelta

from app.core.application_warnings import diagnostic_warning
from app.db.cache import get_price_points, get_prices
from app.db.factors import get_series
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import get_portfolio
from app.schemas.factors import RegressionRiskFree
from app.schemas.regression import PortfolioRegression, RegressionRequest
from app.services.factors.regression import (
    RegressionError,
    fit_sample,
    longest_continuous,
    rolling_regression,
    sample_returns,
)
from app.services.portfolio_history import PortfolioHistoryService
from app.services.return_series import total_return_routes


class PortfolioRegressionService:
    def build(
        self, user_id: str, portfolio_id: str, request: RegressionRequest
    ) -> PortfolioRegression:
        history_service = PortfolioHistoryService()
        # Today's daily quote may still be intraday, including on a Friday or
        # month end. Only use calendar periods closed before today.
        last_closed_day = date.today() - timedelta(days=1)
        end = min(request.end or last_closed_day, last_closed_day)
        name, portfolio, invalid, warnings = history_service.regression_series(
            user_id, portfolio_id, request.start, end
        )
        if len(portfolio) < 2:
            raise RegressionError(
                "Nessuno storico TWR utilizzabile per questo portafoglio."
            )
        start = max(request.start or min(portfolio), min(portfolio))
        benchmark_name, benchmark = history_service.benchmark_series(
            user_id,
            start,
            end,
            card_id=request.benchmark_card_id,
            portfolio_id=request.benchmark_portfolio_id,
            context_portfolio_id=portfolio_id,
        )
        warnings = list(warnings)
        _check_total_return_benchmark(user_id, request, start, end)
        sample, excluded = sample_returns(
            portfolio, benchmark, request.frequency, start, end, invalid
        )
        monetary = None
        if request.risk_free_series_id:
            monetary, sample, missing = _excess_returns(request, sample)
            excluded += missing
            warnings.append(
                diagnostic_warning(
                    "portfolio_regression.rendimenti_in_eccesso_sottratto_a.791841",
                    "Rendimenti in eccesso: sottratto a portafoglio e benchmark il rendimento dell'indice monetario fra le stesse date. Nessun riporto dei valori mancanti; l'alfa è relativo al benchmark scelto.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            )
        # HAC lags must describe equally spaced observations. Select a continuous
        # segment rather than silently treating missing months as adjacent months.
        continuous = longest_continuous(sample)
        removed = len(sample) - len(continuous)
        if removed:
            excluded += removed
            warnings.append(
                diagnostic_warning(
                    "portfolio_regression.usato_il_tratto_continuo_pi.b77f93",
                    "Usato il tratto continuo più lungo (il più recente a parità di lunghezza): "
                    "i mesi o le settimane mancanti non vengono compressi per l'inferenza HAC.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            )
        sample = continuous
        fit = fit_sample(sample, request.frequency)
        rolling = rolling_regression(sample, request.frequency, request.rolling_window)
        if not rolling:
            warnings.append(
                diagnostic_warning(
                    "portfolio_regression.rolling_non_disponibile_servono_osservazioni.9f31ae",
                    f"Rolling non disponibile: servono {request.rolling_window} osservazioni; disponibili {len(sample)}.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            )
        if excluded:
            warnings.append(
                diagnostic_warning(
                    "portfolio_regression.periodi_esclusi_per_copertura_qualit.ab2c1f",
                    f"Periodi esclusi per copertura, qualità o continuità: {excluded}.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            )
        if monetary is None:
            warnings.append(
                diagnostic_warning(
                    "portfolio_regression.rendimenti_in_eur_senza_sottrazione.231842",
                    "Rendimenti in EUR senza sottrazione del tasso privo di rischio: "
                    "l'intercetta non è un alfa CAPM. I risultati descrivono associazioni storiche.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            )
        warnings.append(
            diagnostic_warning(
                "portfolio_regression.twr_ricostruito_dalle_operazioni_registrate.9d5ae2",
                "TWR ricostruito dalle operazioni registrate: completezza di dividendi, cedole e costi "
                "dipende dall'archivio. Il benchmark usa la serie total return disponibile in cache.",
                entity_type="portfolio",
                entity_id=portfolio_id,
            )
        )
        return PortfolioRegression(
            portfolio_id=portfolio_id,
            portfolio_name=name,
            benchmark_name=benchmark_name,
            configuration=request.model_copy(
                update={"risk_free_revision_id": monetary.revision.id}
            )
            if monetary
            else request,
            return_basis="excess_returns" if monetary else "total_returns_no_risk_free",
            risk_free=monetary,
            generated_at=datetime.now(UTC).isoformat(),
            fit=fit,
            rolling=rolling,
            sample=sample,
            excluded_periods=excluded,
            warnings=warnings,
        )


def _benchmark_cards(user_id: str, request: RegressionRequest) -> list:
    """Le schede del benchmark: quella scelta, o le posizioni accese del modello."""
    if request.benchmark_card_id:
        return [get_instrument_card(request.benchmark_card_id)]
    if request.benchmark_portfolio_id:
        model = get_portfolio(request.benchmark_portfolio_id, user_id=user_id)
        return [
            get_instrument_card(str(p["card_id"]))
            for p in (model or {}).get("positions", [])
            if p.get("enabled", True)
            and (p.get("weight_pct") or p.get("shares") or 0) > 0
        ]
    return []


def _check_adjusted_series(card: dict, start: date, end: date) -> None:
    """La prima fonte total return con prezzi deve averli tutti rettificati."""
    for route in total_return_routes(str(card["id"]), card, start, end):
        rows = get_prices(route.provider, route.symbol, start, end)
        if not rows:
            raw = get_price_points(route.provider, route.symbol, start, end)
            if any(
                r.get("close") is not None
                and r.get("adj_close") is None
                and not r.get("excluded")
                for r in raw
            ):
                raise RegressionError(
                    "Serie rettificata del benchmark incompleta: aggiorna i prezzi."
                )
            continue
        if any(row.get("adj_close") is None for row in rows):
            raise RegressionError(
                "Serie rettificata del benchmark incompleta: aggiorna i prezzi. "
                "Le sole chiusure non garantiscono un rendimento con dividendi reinvestiti."
            )
        return


def _check_total_return_benchmark(
    user_id: str, request: RegressionRequest, start: date, end: date
) -> None:
    """Il benchmark deve reinvestire i dividendi. Un indice price return resta tale
    anche se Yahoo fornisce un Adj Close."""
    for card in _benchmark_cards(user_id, request):
        if not card:
            continue
        if card.get("instrument_type") == "index":
            if card.get("total_return") is not True:
                raise RegressionError(
                    "Il benchmark contiene un indice price return o non classificato. "
                    "Scegli un indice total return verificato oppure un ETF con dividendi reinvestiti."
                )
            continue
        _check_adjusted_series(card, start, end)


def _excess_returns(request: RegressionRequest, sample: list):
    """Il campione meno il rendimento dell'indice monetario fra le stesse date.

    Restituisce il riferimento, le righe con entrambe le date e quante ne mancano.
    """
    series = get_series(request.risk_free_series_id, request.risk_free_revision_id)
    if (
        series.metadata.kind != "risk_free_index"
        or series.metadata.currency != "EUR"
        or series.metadata.frequency != "daily"
        or series.stored_unit != "index_points"
        or series.metadata.hedging not in {"not_applicable", "unhedged"}
    ):
        raise RegressionError(
            "Il riferimento monetario richiede un indice giornaliero in EUR, senza copertura valutaria. Le serie USD e i fattori long-short non sono convertiti automaticamente."
        )
    values = {p.date.isoformat(): p.value for p in series.observations}
    aligned = []
    for row in sample:
        left, right = values.get(row.start_date), values.get(row.end_date)
        if left is None or right is None:
            continue
        row.risk_free_return = right / left - 1
        row.portfolio_excess_return = row.portfolio_return - row.risk_free_return
        row.benchmark_excess_return = row.benchmark_return - row.risk_free_return
        aligned.append(row)
    monetary = RegressionRiskFree(
        series_id=series.id,
        metadata=series.metadata,
        revision=series.current_revision,
    )
    return monetary, aligned, len(sample) - len(aligned)
