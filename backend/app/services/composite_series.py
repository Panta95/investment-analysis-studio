"""Le serie dei portafogli confrontati nell'analisi, in euro.

Un modello o un benchmark e' un paniere di schede a pesi target (con il suo
ribilanciamento) o a quote; un portafoglio reale entra con il suo TWR. Le stesse
curve servono fuori dall'analisi: `composite_series_eur` per i benchmark dei
portafogli reali, `rebalanced_composite_values` per l'analisi fattoriale.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd

from app.db.cache import get_prices
from app.db.portfolios import enabled_positions
from app.schemas.market import InstrumentSummary, PositionContribution
from app.services.errors import MarketDataError
from app.services.fx import get_rate_series, normalize_currency
from app.services.instrument_labels import abbreviate_name


@dataclass(frozen=True)
class CompositeComponent:
    """Una posizione di un portafoglio, vista come serie a se' stante.

    `frame` e' il prezzo della scheda in euro (com'e' andata), `contribution_pct`
    quanti punti percentuali del rendimento del portafoglio vengono da lei (quanto
    ha contribuito). Sono due domande diverse e servono due numeri diversi: con il
    ribilanciamento una scheda puo' essere andata bene e aver contribuito poco.
    """

    name: str
    frame: pd.DataFrame
    weight_pct: float
    contribution_pct: float
    card_id: str | None = None


class CompositeSeries:
    """Le serie dei portafogli nel confronto: modelli e benchmark a pesi o a
    quote, e portafogli reali come indice TWR. Mixin di `AnalysisService`."""

    def _build_composite_series(
        self,
        portfolio: dict[str, Any],
        *,
        analysis_key: str,
        start_date: date,
        end_date: date,
    ) -> tuple[pd.DataFrame, InstrumentSummary, list[CompositeComponent]]:
        from app.services.listing_history import composite_history
        from app.services.model_allocation import require_complete

        require_complete(portfolio)
        preserved = composite_history(
            self, portfolio, start_date, end_date, analysis_key
        )
        if preserved is not None:
            return preserved
        name = str(portfolio.get("name") or "Portafoglio")
        kind = str(portfolio.get("kind") or "portfolio")
        mode = str(portfolio.get("allocation_mode") or "shares")
        positions = enabled_positions(portfolio)
        if not positions:
            raise MarketDataError(_no_active_positions_message(name, portfolio))

        merged, labels, amounts = self._position_prices(
            positions, mode=mode, name=name, start_date=start_date, end_date=end_date
        )
        price_matrix = merged[labels].to_numpy(dtype=float)
        if (price_matrix <= 0).any():
            raise MarketDataError(
                f"Rendimenti non calcolabili per '{name}': una posizione contiene prezzi zero."
            )
        if mode == "weight":
            prices, shares_before, weight_pcts = _weighted_values(
                portfolio, merged, labels, amounts, name
            )
        else:
            prices, shares_before, weight_pcts = _share_values(
                merged, labels, amounts, price_matrix
            )

        frame = pd.DataFrame(
            {"date": merged["date"].to_numpy(), "price": prices.to_numpy()}
        )
        contributions = _position_contributions(
            price_matrix, shares_before, float(prices.iloc[0])
        )
        components = [
            CompositeComponent(
                name=_position_name(position, index),
                # Il prezzo della posizione in euro, non il suo controvalore dentro
                # il portafoglio. Sono due domande diverse e qui si risponde alla
                # prima: "com'e' andata questa scheda". Il controvalore, con il
                # ribilanciamento giornaliero, sarebbe la curva del portafoglio
                # riscalata al peso -- direbbe del portafoglio, non della scheda.
                # A "quanto ha contribuito" risponde contribution_pct.
                frame=pd.DataFrame(
                    {
                        "date": merged["date"].to_numpy(),
                        "price": price_matrix[:, index],
                    }
                ),
                weight_pct=round(weight_pcts[index], 4),
                contribution_pct=contributions[index],
                card_id=str(position["card_id"]) if position.get("card_id") else None,
            )
            for index, position in enumerate(positions)
        ]

        summary = InstrumentSummary(
            symbol=analysis_key,
            provider="composite",
            analysis_key=analysis_key,
            display_name=name,
            # Un portafoglio non ha ticker: in legenda va il nome accorciato.
            label=abbreviate_name(name) or name,
            currency="EUR",
            quote_type="Benchmark" if kind == "benchmark" else "Portafoglio",
            exchange_name=None,
            first_date=frame["date"].min().date(),
            last_date=frame["date"].max().date(),
            last_fetched_at=None,
            observations=len(frame),
        )
        return frame, summary, components

    def _position_prices(
        self,
        positions: list[dict[str, Any]],
        *,
        mode: str,
        name: str,
        start_date: date,
        end_date: date,
    ) -> tuple[pd.DataFrame, list[str], list[float]]:
        """I prezzi in euro delle posizioni, una colonna per posizione, dalla prima
        data in cui tutte hanno prezzo e cambio; e la quota o il peso di ognuna."""
        merged: pd.DataFrame | None = None
        labels: list[str] = []
        amounts: list[float] = []
        currencies: list[str] = []
        for index, position in enumerate(positions):
            label = f"__pos_{index}"
            amount = (
                position.get("weight_pct")
                if mode == "weight"
                else position.get("shares")
            )
            if amount is None or float(amount) <= 0:
                field = "peso" if mode == "weight" else "quote"
                raise MarketDataError(
                    f"La posizione '{position.get('card_name') or position.get('card_id')}' di "
                    f"'{name}' non ha {field} impostate: completa il portafoglio prima dell'analisi."
                )
            rows = self._composite_position_prices(position, name, start_date, end_date)
            raw_frame = pd.DataFrame(rows)
            frame = pd.DataFrame(
                {
                    "date": pd.to_datetime(raw_frame["date"]).to_numpy(),
                    label: pd.to_numeric(
                        raw_frame["price"], errors="coerce"
                    ).to_numpy(),
                }
            ).dropna(subset=[label])
            labels.append(label)
            amounts.append(float(amount))
            currencies.append(normalize_currency(position.get("currency")) or "EUR")
            merged = (
                frame if merged is None else merged.merge(frame, on="date", how="outer")
            )

        assert merged is not None
        merged = merged.sort_values("date").reset_index(drop=True)
        # Le serie dei singoli strumenti possono avere buchi su date diverse:
        # il forward-fill mantiene l'ultimo prezzo noto, poi si parte dalla
        # prima data in cui tutte le posizioni hanno un prezzo.
        merged[labels] = merged[labels].ffill()
        _convert_to_eur(merged, labels, currencies, name, start_date, end_date)
        merged = merged.dropna(subset=labels).reset_index(drop=True)
        if merged.empty:
            raise MarketDataError(
                f"Le posizioni di '{name}' non hanno un periodo comune in cache nel range richiesto."
            )
        return merged, labels, amounts

    def _build_real_series(
        self,
        portfolio: dict[str, Any],
        *,
        analysis_key: str,
        user_id: str | None,
        start_date: date,
        end_date: date,
    ) -> tuple[pd.DataFrame, InstrumentSummary, list[str]]:
        """Un portafoglio reale nel confronto: il suo indice TWR in euro.

        Il TWR toglie l'effetto di versamenti e prelievi, quindi la curva si
        confronta con quella di uno strumento o di un modello. Parte dalla prima
        operazione: prima il portafoglio non c'era, e la base comune del
        confronto si sposta lì. Il contributo delle posizioni e' in euro, al
        netto del denaro messo dentro: in punti percentuali non sommerebbe al TWR.
        """
        from app.services.portfolio_history import PortfolioHistoryService
        from app.services.portfolio_series import (
            PortfolioHistoryError,
            list_transactions,
        )

        name = str(portfolio.get("name") or "Portafoglio")
        portfolio_id = str(portfolio["id"])
        service = PortfolioHistoryService()
        try:
            history = service.build(str(user_id), portfolio_id, start_date, end_date)
        except PortfolioHistoryError as exc:
            raise MarketDataError(f"'{name}': {exc}") from exc
        points = [
            (point.date, point.twr_index)
            for point in history.points
            if point.twr_index is not None
        ]
        if len(points) < 2:
            raise MarketDataError(
                f"'{name}' non ha un andamento nel periodo scelto: le sue operazioni "
                "cominciano dopo, oppure mancano i prezzi delle posizioni."
            )
        frame = pd.DataFrame(
            {
                "date": pd.to_datetime([day for day, _ in points]),
                "price": [float(value) for _, value in points],
            }
        )
        notes = [
            (
                f"'{name}' e' un portafoglio reale: la curva e' il suo rendimento "
                "ponderato nel tempo (TWR) in euro, che non risente di versamenti e "
                "prelievi, e parte dalla sua prima operazione nel periodo."
            )
        ]
        notes.extend(str(warning) for warning in history.warnings[:2])

        transactions = list_transactions(portfolio_id)
        trade_days = [
            date.fromisoformat(str(item["trade_date"])[:10])
            for item in transactions
            if item.get("trade_date")
        ]
        # Dalla prima operazione, se il periodo la comprende: il primo acquisto
        # entra nel conto invece di diventare il valore di partenza.
        contribution_start = (
            None if trade_days and start_date <= min(trade_days) else start_date
        )
        contributions: list[PositionContribution] = []
        try:
            report = service.contribution(
                str(user_id), portfolio_id, contribution_start, end_date
            )
            totals: dict[str, PositionContribution] = {}
            for period in report.periods:
                for item in period.positions:
                    current = totals.get(item.card_id)
                    if current is None:
                        totals[item.card_id] = PositionContribution(
                            name=item.card_name or item.card_id,
                            card_id=item.card_id,
                            contribution_eur=0.0,
                        )
                        current = totals[item.card_id]
                    current.contribution_eur = (
                        current.contribution_eur or 0.0
                    ) + float(item.pnl)
            contributions = [
                item.model_copy(
                    update={"contribution_eur": round(item.contribution_eur or 0.0, 2)}
                )
                for item in totals.values()
            ]
        except PortfolioHistoryError:
            contributions = []

        summary = InstrumentSummary(
            symbol=analysis_key,
            provider="composite",
            analysis_key=analysis_key,
            display_name=name,
            label=abbreviate_name(name) or name,
            currency="EUR",
            quote_type="Portafoglio reale",
            exchange_name=None,
            first_date=frame["date"].min().date(),
            last_date=frame["date"].max().date(),
            last_fetched_at=None,
            observations=len(frame),
            portfolio_id=portfolio_id,
            portfolio_kind="real",
            contributions=contributions,
        )
        return frame, summary, notes

    def _composite_position_prices(
        self,
        position: dict[str, Any],
        portfolio_name: str,
        start_date: date,
        end_date: date,
    ) -> list[dict[str, Any]]:
        from app.services.listing_history import frozen_series

        frozen = frozen_series(position, start_date, end_date, True)
        if frozen is not None:
            return [
                {"date": d.isoformat(), "price": price}
                for d, price in sorted(frozen.items())
            ]
        from app.services.return_series import total_return_routes

        candidates = [
            (route.provider, route.symbol)
            for route in total_return_routes(
                str(position["card_id"]), position, start_date, end_date
            )
        ]

        for provider_name, symbol in candidates:
            rows = get_prices(
                provider=provider_name,
                symbol=symbol,
                start_date=start_date,
                end_date=end_date,
            )
            if rows:
                return rows

        card_label = position.get("card_name") or position.get("card_id")
        raise MarketDataError(
            f"Nessun prezzo in cache per '{card_label}' (portafoglio '{portfolio_name}') "
            "nel periodo richiesto. Usa 'Aggiorna prezzi' sul portafoglio o sulla scheda."
        )

    def _composite_min_start(self, portfolio: dict[str, Any]) -> date:
        """Prima data in cui tutte le posizioni del portafoglio hanno prezzi in cache.

        Per un portafoglio reale e' la sua prima operazione: prima non c'era.
        """
        if str(portfolio.get("kind")) == "real":
            from app.services.portfolio_series import list_transactions

            days = [
                date.fromisoformat(str(item["trade_date"])[:10])
                for item in list_transactions(str(portfolio["id"]))
                if item.get("trade_date")
            ]
            if not days:
                raise MarketDataError(
                    f"'{portfolio.get('name')}' non ha ancora operazioni: non c'e' un "
                    "andamento da confrontare."
                )
            return min(days)
        from app.services.listing_history import preserved_model_start

        previous = preserved_model_start(portfolio)
        if previous is not None:
            return previous
        name = str(portfolio.get("name") or "Portafoglio")
        # Solo le accese: una posizione spenta senza copertura storica non deve
        # spostare in avanti la data di partenza di tutta l'analisi.
        positions = enabled_positions(portfolio)
        if not positions:
            raise MarketDataError(_no_active_positions_message(name, portfolio))

        position_starts: list[date] = []
        for position in positions:
            min_dates: list[date] = []
            from app.services.return_series import total_return_start

            chosen = total_return_start(
                str(position["card_id"]), position, date.today()
            )
            if chosen is not None:
                min_dates.append(chosen[1])
            if not min_dates:
                card_label = position.get("card_name") or position.get("card_id")
                raise MarketDataError(
                    f"Nessuna copertura storica in cache per '{card_label}' "
                    f"(portafoglio '{name}'). Aggiorna prima i prezzi."
                )
            position_starts.append(min(min_dates))

        return max(position_starts)


def composite_series_eur(
    portfolio: dict[str, Any],
    start_date: date,
    end_date: date,
) -> dict[date, float]:
    """Serie in euro di un portafoglio a pesi o a quote, per data.

    E' la stessa curva che l'analisi disegna, esposta anche fuori di qui: serve a
    usare un benchmark (un 60/40, un modello) come termine di paragone di un
    portafoglio reale, che invece di posizioni ha operazioni e quindi non puo'
    passare da _build_composite_series.
    """
    frame, _, _ = CompositeSeries()._build_composite_series(
        portfolio,
        analysis_key=str(portfolio.get("name") or portfolio.get("id")),
        start_date=start_date,
        end_date=end_date,
    )
    return {
        timestamp.date(): float(price)
        for timestamp, price in zip(frame["date"], frame["price"], strict=True)
        if pd.notna(price)
    }


def _position_name(position: dict[str, Any], index: int) -> str:
    return str(
        position.get("card_name") or position.get("card_id") or f"Posizione {index + 1}"
    )


def _convert_to_eur(
    merged: pd.DataFrame,
    labels: list[str],
    currencies: list[str],
    name: str,
    start_date: date,
    end_date: date,
) -> None:
    """Conversione in euro per data, sul posto.

    Ogni posizione e' quotata nella propria valuta, ma la composita (somma dei
    controvalori o indice a pesi) va espressa in euro come tutte le altre
    valorizzazioni. Riusa fx.get_rate_series (forward-fill sui giorni non quotati),
    lo stesso meccanismo dei portafogli reali. Le date senza cambio diventano NaN e
    cadono col dropna del chiamante: la composita parte da quando tutte le posizioni
    hanno prezzo E cambio.
    """
    rate_by_currency: dict[str, dict[date, float]] = {}
    trade_dates = merged["date"].dt.date
    for label, currency in zip(labels, currencies, strict=True):
        if currency == "EUR":
            continue
        if currency not in rate_by_currency:
            rates = get_rate_series(currency, start_date, end_date)
            if not rates:
                raise MarketDataError(
                    f"Nessun tasso {currency}/EUR in cache per '{name}': "
                    "aggiorna i cambi prima dell'analisi."
                )
            rate_by_currency[currency] = rates
        factors = trade_dates.map(rate_by_currency[currency]).to_numpy()
        merged.loc[:, label] = merged[label].to_numpy() * factors


def _weighted_values(portfolio, merged, labels, amounts, name):
    """A pesi target: base 100 con il ribilanciamento del portafoglio."""
    total = sum(amounts)
    weights = [amount / total for amount in amounts]
    prices, shares_before = rebalanced_composite_values(
        merged,
        labels=labels,
        weights=weights,
        rebalancing=str(portfolio.get("rebalancing") or "daily"),
        composite_name=name,
    )
    return prices, shares_before, [weight * 100.0 for weight in weights]


def _share_values(merged, labels, amounts, price_matrix):
    """A quote: la somma dei controvalori, con i pesi della prima data."""
    prices = sum(
        amount * merged[label] for amount, label in zip(amounts, labels, strict=True)
    )
    # A quote le quote non cambiano mai: la stessa riga per ogni data. Cosi'
    # il contributo si calcola con una formula sola per entrambe le modalita'.
    shares_before = [list(amounts) for _ in range(len(merged))]
    opening_values = [
        amount * float(price)
        for amount, price in zip(amounts, price_matrix[0], strict=True)
    ]
    opening_total = sum(opening_values) or 1.0
    weight_pcts = [value / opening_total * 100.0 for value in opening_values]
    return prices, shares_before, weight_pcts


def _no_active_positions_message(name: str, portfolio: dict[str, Any]) -> str:
    """Distingue il portafoglio vuoto da quello con tutte le posizioni spente:
    il rimedio non e' lo stesso, e il messaggio deve dire quale dei due e'."""
    if portfolio.get("positions"):
        return (
            f"'{name}' ha tutte le posizioni spente: riaccendine almeno una per "
            "usarlo nell'analisi."
        )
    return f"'{name}' non ha posizioni: aggiungi almeno una scheda."


def rebalanced_composite_values(
    merged: pd.DataFrame,
    *,
    labels: list[str],
    weights: list[float],
    rebalancing: str,
    composite_name: str,
) -> tuple[pd.Series, list[list[float]]]:
    """Valore (base 100) di un paniere a pesi target con ribilanciamento configurabile.

    Simula quote detenute per ogni posizione: alle date di ribilanciamento le quote
    vengono riportate ai pesi target sul valore corrente; tra una data e l'altra il
    paniere evolve buy-and-hold. 'daily' ribilancia ogni osservazione, 'none' mai.

    Restituisce anche le quote *in essere entrando in ciascuna riga* -- cioe' quelle
    fissate all'ultimo ribilanciamento precedente. Non e' un dettaglio interno esposto
    per comodita': e' l'unico modo di attribuire il risultato alle singole posizioni
    facendo tornare i conti. Con `quote(t-1) x (P(t) - P(t-1))` sommato su tutte le
    date, la somma dei contributi *e'* la variazione del valore del paniere, perche'
    al ribilanciamento il valore non cambia (cambia solo come e' ripartito). La
    formula facile -- peso x rendimento della posizione -- non torna appena si
    ribilancia, ed e' l'errore che questa funzione esiste per evitare.
    """
    price_matrix = merged[labels].to_numpy(dtype=float)
    if (price_matrix <= 0).any():
        raise MarketDataError(
            f"'{composite_name}' contiene prezzi nulli o negativi in cache: "
            "impossibile calcolare la serie composita."
        )
    period_keys = _rebalance_period_keys(pd.DatetimeIndex(merged["date"]), rebalancing)

    values: list[float] = []
    shares_before: list[list[float]] = []
    value = 100.0
    shares: list[float] | None = None
    previous_key: object = None
    for row_index in range(len(price_matrix)):
        row = price_matrix[row_index]
        if shares is not None:
            value = float(
                sum(share * price for share, price in zip(shares, row, strict=True))
            )
        # Alla prima riga non si entra con niente: le quote di apertura sono quelle
        # che si fissano qui sotto, e il contributo del primo giorno e' zero.
        shares_before.append(
            list(shares)
            if shares is not None
            else [
                value * weight / price
                for weight, price in zip(weights, row, strict=True)
            ]
        )
        key = period_keys[row_index] if period_keys is not None else None
        if shares is None or (period_keys is not None and key != previous_key):
            shares = [
                value * weight / price
                for weight, price in zip(weights, row, strict=True)
            ]
        previous_key = key
        values.append(value)

    return pd.Series(values), shares_before


def _position_contributions(
    price_matrix: list[list[float]] | Any,
    shares_before: list[list[float]],
    opening_value: float,
) -> list[float]:
    """Quanti punti percentuali del risultato vengono da ciascuna posizione.

    `contributo_i = somma su t di quote_i(t-1) x (P_i(t) - P_i(t-1))`, riportato in
    percentuale del valore iniziale. E' la stessa misura del pannello "Contributo al
    risultato" dei portafogli reali -- variazione di controvalore al netto di quel che
    e' stato spostato dentro o fuori -- con il ribilanciamento al posto dei
    versamenti. Per costruzione la somma dei contributi e' il rendimento totale del
    portafoglio: se un giorno non tornasse, uno dei due numeri sarebbe sbagliato.
    """
    if opening_value <= 0 or len(shares_before) < 2:
        return [0.0] * len(shares_before[0]) if shares_before else []

    totals = [0.0] * len(shares_before[0])
    for row_index in range(1, len(shares_before)):
        previous_prices = price_matrix[row_index - 1]
        current_prices = price_matrix[row_index]
        held = shares_before[row_index]
        for position in range(len(totals)):
            totals[position] += held[position] * (
                float(current_prices[position]) - float(previous_prices[position])
            )
    return [round(total / opening_value * 100.0, 4) for total in totals]


def _rebalance_period_keys(
    dates: pd.DatetimeIndex, rebalancing: str
) -> list[object] | None:
    if rebalancing == "none":
        return None
    if rebalancing == "monthly":
        return [(timestamp.year, timestamp.month) for timestamp in dates]
    if rebalancing == "quarterly":
        return [(timestamp.year, (timestamp.month - 1) // 3) for timestamp in dates]
    if rebalancing == "yearly":
        return [timestamp.year for timestamp in dates]
    # 'daily' (e fallback per valori sconosciuti): ribilancia a ogni osservazione.
    return list(range(len(dates)))


def rebalancing_label(rebalancing: str) -> str:
    labels = {
        "none": "senza ribilanciamento (buy-and-hold dai pesi iniziali)",
        "daily": "ribilanciamento giornaliero ai pesi target",
        "monthly": "ribilanciamento mensile ai pesi target",
        "quarterly": "ribilanciamento trimestrale ai pesi target",
        "yearly": "ribilanciamento annuale ai pesi target",
    }
    return labels.get(rebalancing, labels["daily"])
