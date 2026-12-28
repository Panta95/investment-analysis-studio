"""Il benchmark di un portafoglio: serie, conversione in euro e confronto di rischio."""

from __future__ import annotations

from bisect import bisect_right
from datetime import date

from app.core.application_warnings import diagnostic_warning
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import get_portfolio
from app.schemas.transactions import (
    PortfolioBenchmark,
    PortfolioHistoryPoint,
)
from app.services.composite_series import composite_series_eur
from app.services.errors import MarketDataError, NotFoundError
from app.services.fx import get_rate_series, normalize_currency
from app.services.portfolio_series import (
    EPSILON,
    BenchmarkUnavailable,
    ForwardFilledSeries,
    PortfolioHistoryError,
    annualized_volatility,
    growth_pct,
    relative_risk,
)
from app.services.portfolios import (
    resolve_price_series,
)


class BenchmarkCurves:
    """Benchmark di PortfolioHistoryService: una scheda o un portafoglio modello."""

    def benchmark_series(
        self,
        user_id: str,
        start: date,
        end: date,
        *,
        card_id: str | None,
        portfolio_id: str | None,
        context_portfolio_id: str | None = None,
    ) -> tuple[str, dict[date, float]]:
        """Cached EUR total-return series; models retain their ownership check."""
        if bool(card_id) == bool(portfolio_id):
            raise PortfolioHistoryError("Scegli un solo benchmark.")
        if card_id:
            _, _, name, series = self._benchmark_card(
                card_id, start, end, context_portfolio_id=context_portfolio_id
            )
            cards = [get_instrument_card(card_id)]
        else:
            _, _, name, series = self._benchmark_portfolio(
                user_id, str(portfolio_id), start, end
            )
            model = get_portfolio(str(portfolio_id), user_id=user_id)
            cards = [
                get_instrument_card(str(position["card_id"]))
                for position in (model or {}).get("positions", [])
                if position.get("enabled", True)
                and (position.get("weight_pct") or position.get("shares") or 0) > 0
            ]
        # Inference cannot inherit indefinitely carried prices or FX. For a
        # composite every active constituent needs a recent quote and rate.
        for card in cards:
            if card is None:
                continue
            prices = resolve_price_series(
                {**card, "card_id": card["id"]}, start, end, total_return=True
            )
            if card_id:
                from app.services.listing_history import preserved_benchmark

                prices = preserved_benchmark(
                    context_portfolio_id, card_id, start, end, prices
                )
            days = sorted(prices)
            rates = get_rate_series(card.get("currency"), start, end, max_age_days=7)
            valid = set()
            for day in series:
                index = bisect_right(days, day)
                if index and (day - days[index - 1]).days <= 7 and day in rates:
                    valid.add(day)
            series = {day: value for day, value in series.items() if day in valid}
        return name, series

    def _benchmark(
        self,
        user_id: str,
        points: list[PortfolioHistoryPoint],
        warnings: list[str],
        *,
        benchmark_card_id: str | None,
        benchmark_portfolio_id: str | None,
        context_portfolio_id: str | None = None,
    ) -> PortfolioBenchmark | None:
        """Sovrappone al portafoglio la curva di un termine di paragone.

        Il confronto e' fra l'indice TWR e il benchmark, non fra i valori: il
        valore lo muovono i versamenti, e un portafoglio che cresce solo perche'
        ci si versa dentro sembrerebbe battere qualsiasi mercato.

        Il benchmark viene riscalato per partire dallo stesso punto del
        portafoglio nel primo giorno in cui entrambi hanno un prezzo: da li' in
        poi la distanza fra le due curve e' l'extra-rendimento, e si legge senza
        fare conti.
        """
        if benchmark_card_id and benchmark_portfolio_id:
            raise PortfolioHistoryError(
                "Scegli un solo benchmark: una scheda oppure un portafoglio."
            )
        if not benchmark_card_id and not benchmark_portfolio_id:
            return None
        if not points:
            return None

        days = [date.fromisoformat(point.date) for point in points]
        try:
            if benchmark_card_id:
                kind, identifier, name, series = self._benchmark_card(
                    benchmark_card_id,
                    days[0],
                    days[-1],
                    context_portfolio_id=context_portfolio_id,
                )
            else:
                kind, identifier, name, series = self._benchmark_portfolio(
                    user_id, str(benchmark_portfolio_id), days[0], days[-1]
                )
        except (BenchmarkUnavailable, MarketDataError) as exc:
            # Manca un dato (prezzi, cambi): si perde il confronto, non tutto
            # l'andamento. Chi guarda deve pero' sapere perche' la curva non c'e'.
            # Una richiesta *sbagliata* (scheda inesistente, benchmark che non puo'
            # esserlo) e' un'altra cosa e resta un errore: non va nascosta in un
            # avviso, perche' nessun aggiornamento dei prezzi la risolverebbe.
            warnings.append(
                diagnostic_warning(
                    "portfolio_history.benchmark_non_disponibile.24cb5d",
                    f"Benchmark non disponibile: {exc}",
                )
            )
            return None

        if not series:
            warnings.append(
                diagnostic_warning(
                    "portfolio_history.benchmark_non_disponibile_nessun_prezzo.835be1",
                    "Benchmark non disponibile: nessun prezzo in cache nel periodo del "
                    "portafoglio. Aggiorna i prezzi della scheda o del portafoglio scelto.",
                )
            )
            return None

        benchmark_prices = ForwardFilledSeries(series)
        index_by_day: dict[date, float] = {}
        portfolio_by_day: dict[date, float] = {}
        scale: float | None = None

        for point, day in zip(points, days, strict=True):
            price = benchmark_prices.at(day)
            if price is None or price <= EPSILON or point.twr_index is None:
                continue
            if scale is None:
                # Prima data comune: il benchmark parte da dove sta il portafoglio.
                scale = point.twr_index / price
            value = round(price * scale, 4)
            point.benchmark_index = value
            index_by_day[day] = value
            portfolio_by_day[day] = point.twr_index

        if len(index_by_day) < 2:
            warnings.append(
                diagnostic_warning(
                    "portfolio_history.benchmark_non_disponibile_i_prezzi.136f44",
                    "Benchmark non disponibile: i prezzi in cache non coprono almeno due "
                    "date dell'andamento del portafoglio.",
                )
            )
            return None

        common = sorted(index_by_day)
        benchmark_warnings: list[str] = []
        if common[0] > days[0]:
            benchmark_warnings.append(
                diagnostic_warning(
                    "portfolio_history.il_benchmark_ha_prezzi_solo.ce7bf6",
                    f"Il benchmark ha prezzi solo dal {common[0].isoformat()}: il confronto "
                    "parte da li', non dall'inizio del portafoglio.",
                )
            )

        benchmark_return = growth_pct(index_by_day[common[0]], index_by_day[common[-1]])
        portfolio_return = growth_pct(
            portfolio_by_day[common[0]], portfolio_by_day[common[-1]]
        )
        excess = (
            round(portfolio_return - benchmark_return, 2)
            if benchmark_return is not None and portfolio_return is not None
            else None
        )
        beta, correlation, tracking_error, alpha, information_ratio = relative_risk(
            portfolio_by_day, index_by_day, common
        )

        return PortfolioBenchmark(
            kind=kind,
            id=identifier,
            name=name,
            start_date=common[0].isoformat(),
            end_date=common[-1].isoformat(),
            return_pct=benchmark_return,
            portfolio_return_pct=portfolio_return,
            excess_return_pct=excess,
            volatility_pct=annualized_volatility(index_by_day),
            beta=beta,
            correlation=correlation,
            tracking_error_pct=tracking_error,
            alpha_pct=alpha,
            information_ratio=information_ratio,
            warnings=benchmark_warnings,
        )

    def _benchmark_card(
        self,
        card_id: str,
        start: date,
        end: date,
        *,
        context_portfolio_id: str | None = None,
    ) -> tuple[str, str, str, dict[date, float]]:
        card = get_instrument_card(card_id)
        if card is None:
            raise NotFoundError("Scheda del benchmark non trovata.")

        state = {**card, "card_id": str(card["id"])}
        # total_return=True: l'indice TWR del portafoglio rimette dentro i
        # dividendi, quindi anche il benchmark deve essere total return. Con i
        # prezzi di chiusura un ETF a distribuzione sembrerebbe rendere meno di
        # quanto ha reso davvero, e il confronto sarebbe truccato a suo sfavore.
        prices = resolve_price_series(state, start, end, total_return=True)
        from app.services.listing_history import preserved_benchmark

        prices = preserved_benchmark(context_portfolio_id, card_id, start, end, prices)
        name = str(card.get("name") or card.get("isin") or card_id)
        if not prices:
            return "card", card_id, name, {}

        currency = normalize_currency(card.get("currency"))
        return "card", card_id, name, _to_eur(prices, currency, start, end, name)

    def _benchmark_portfolio(
        self,
        user_id: str,
        portfolio_id: str,
        start: date,
        end: date,
    ) -> tuple[str, str, str, dict[date, float]]:
        source = get_portfolio(portfolio_id, user_id=user_id)
        if source is None:
            raise NotFoundError("Portafoglio del benchmark non trovato.")
        if str(source.get("kind")) == "real":
            raise PortfolioHistoryError(
                "Un portafoglio reale non puo' fare da benchmark: e' fatto di "
                "operazioni, non di pesi. Usa un modello, un benchmark o una scheda."
            )

        name = str(source.get("name") or portfolio_id)
        return "portfolio", portfolio_id, name, composite_series_eur(source, start, end)


def _to_eur(
    prices: dict[date, float],
    currency: str | None,
    start: date,
    end: date,
    label: str,
) -> dict[date, float]:
    """Porta in euro la serie del benchmark: il portafoglio e' sempre in euro.

    I giorni senza cambio cadono, non si convertono a un tasso inventato.
    """
    if not currency or currency == "EUR":
        return prices

    rates = get_rate_series(currency, start, end)
    if not rates:
        raise BenchmarkUnavailable(
            f"nessun tasso {currency}/EUR in cache per '{label}'. Aggiorna i cambi."
        )
    return {day: price * rates[day] for day, price in prices.items() if day in rates}
