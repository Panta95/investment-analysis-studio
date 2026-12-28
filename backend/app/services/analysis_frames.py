"""I calcoli dell'analisi sulle serie gia' pronte: base 100, rolling, drawdown,
metriche e correlazioni, e la loro forma per la risposta.

Funzioni pure: ricevono le serie per chiave d'analisi (colonne `date` e `price`)
e non leggono il database.
"""

from __future__ import annotations

import math
from datetime import date

import pandas as pd

from app.schemas.market import InstrumentSummary
from app.services.errors import MarketDataError

# Giorni di borsa in un anno: annualizza volatilita' e rendimento medio.
_TRADING_DAYS = 252

# Quanto indietro puo' stare l'ancora di una finestra rolling rispetto alla data
# cercata: abbastanza da superare weekend e feste, non tanto da agganciare un
# prezzo di un'altra epoca quando la serie ha un buco.
_ROLLING_ANCHOR_TOLERANCE = pd.Timedelta(days=7)


def build_normalized_frame(
    series_by_symbol: dict[str, pd.DataFrame],
) -> tuple[pd.DataFrame, date | None]:
    common_dates: set[pd.Timestamp] | None = None
    for frame in series_by_symbol.values():
        current_dates = set(frame["date"])
        common_dates = (
            current_dates if common_dates is None else common_dates & current_dates
        )

    if not common_dates:
        raise MarketDataError(
            "Non esiste una data comune tra tutte le serie selezionate nel periodo richiesto."
        )

    base_timestamp = min(common_dates)
    merged: pd.DataFrame | None = None

    for symbol, frame in series_by_symbol.items():
        filtered = frame.loc[frame["date"] >= base_timestamp].copy()
        base_price = filtered.loc[filtered["date"] == base_timestamp, "price"].iloc[0]
        filtered = pd.DataFrame(
            {
                "date": filtered["date"].to_numpy(),
                symbol: ((filtered["price"] / base_price) * 100.0).to_numpy(),
            }
        )
        merged = (
            filtered
            if merged is None
            else merged.merge(filtered, on="date", how="outer")
        )

    assert merged is not None
    return merged.sort_values("date"), base_timestamp.date()


def build_rolling_frame(
    series_by_symbol: dict[str, pd.DataFrame],
    requested_start: date,
    requested_end: date,
    rolling_window_value: int,
    rolling_window_unit: str,
    rolling_window_position: str = "end",
) -> pd.DataFrame:
    merged: pd.DataFrame | None = None
    offset = _window_offset(rolling_window_value, rolling_window_unit)
    first_valid_timestamp = pd.Timestamp(requested_start) + offset

    for symbol, frame in series_by_symbol.items():
        current = frame.copy().sort_values("date")
        current = pd.DataFrame(
            {
                "date": current["date"].to_numpy(),
                "price": current["price"].to_numpy(),
                "target_date": pd.DatetimeIndex(
                    [current_date - offset for current_date in current["date"]]
                ).to_numpy(),
            }
        )

        anchors = current[["date", "price"]].rename(
            columns={"date": "anchor_date", "price": "anchor_price"}
        )
        # 'tolerance' limita quanto indietro puo' stare l'ancora rispetto alla
        # data cercata. Senza, attraverso un buco lungo nella serie (uno
        # strumento sospeso, una festivita' prolungata) merge_asof agganciava
        # il primo prezzo utile per quanto vecchio fosse, misurando una
        # finestra piu' larga di quella chiesta e spacciandola per quella.
        # Meglio nessun punto che un punto calcolato su un'altra finestra.
        current = pd.merge_asof(
            current.sort_values("target_date"),
            anchors.sort_values("anchor_date"),
            left_on="target_date",
            right_on="anchor_date",
            direction="backward",
            tolerance=_ROLLING_ANCHOR_TOLERANCE,
        )
        current = pd.DataFrame(
            {
                "window_end_date": current["date"].to_numpy(),
                symbol: (
                    ((current["price"] / current["anchor_price"]) - 1.0) * 100.0
                ).to_numpy(),
            }
        )
        current = current.dropna(subset=[symbol])
        current = current.loc[
            (current["window_end_date"] >= first_valid_timestamp)
            & (current["window_end_date"] <= pd.Timestamp(requested_end)),
            ["window_end_date", symbol],
        ]
        merged = (
            current
            if merged is None
            else merged.merge(current, on="window_end_date", how="outer")
        )

    if merged is None:
        return pd.DataFrame(columns=["date"])
    if rolling_window_position == "start":
        display_dates = pd.DatetimeIndex(
            [current_date - offset for current_date in merged["window_end_date"]]
        ).to_numpy()
    else:
        display_dates = merged["window_end_date"].to_numpy()
    merged.insert(0, "date", display_dates)
    return merged.drop(columns=["window_end_date"]).sort_values("date")


def build_drawdown_frame(series_by_symbol: dict[str, pd.DataFrame]) -> pd.DataFrame:
    merged: pd.DataFrame | None = None

    for symbol, frame in series_by_symbol.items():
        current = frame.copy().sort_values("date")
        current = pd.DataFrame(
            {
                "date": current["date"].to_numpy(),
                symbol: (
                    ((current["price"] / current["price"].cummax()) - 1.0) * 100.0
                ).to_numpy(),
            }
        )
        merged = (
            current if merged is None else merged.merge(current, on="date", how="outer")
        )

    if merged is None:
        return pd.DataFrame(columns=["date"])
    return merged.sort_values("date")


def build_metrics(
    series_by_symbol: dict[str, pd.DataFrame],
    instrument_summaries: list[InstrumentSummary],
    rolling_frame: pd.DataFrame,
    risk_free=None,
) -> list[dict[str, object]]:
    # series_by_symbol e' indicizzato per analysis_key, non per symbol: lo
    # stesso ticker puo' comparire su due provider.
    instrument_map = {
        (instrument.analysis_key or instrument.symbol): instrument
        for instrument in instrument_summaries
    }
    metrics: list[dict[str, object]] = []

    for symbol, frame in series_by_symbol.items():
        ordered = frame.copy().sort_values("date")
        returns = ordered["price"].pct_change().dropna()
        total_return = _safe_pct(
            (ordered["price"].iloc[-1] / ordered["price"].iloc[0]) - 1.0
        )

        days_span = (ordered["date"].iloc[-1] - ordered["date"].iloc[0]).days
        cagr = None
        if days_span > 0 and ordered["price"].iloc[0] > 0:
            cagr = _safe_pct(
                (ordered["price"].iloc[-1] / ordered["price"].iloc[0])
                ** (365.25 / days_span)
                - 1.0
            )

        annualized_volatility = None
        sharpe_ratio = None
        if (
            len(returns) > 1
            and returns.std()
            and not math.isclose(float(returns.std()), 0.0)
        ):
            annualized_deviation = float(returns.std()) * math.sqrt(_TRADING_DAYS)
            annualized_volatility = round(annualized_deviation * 100.0, 4)
            rate = (
                risk_free(
                    ordered["date"].iloc[0].date(), ordered["date"].iloc[-1].date()
                )
                if risk_free
                else 0.0
            )
            excess_return = float(returns.mean()) * _TRADING_DAYS - rate
            sharpe_ratio = round(excess_return / annualized_deviation, 4)

        drawdown = ((ordered["price"] / ordered["price"].cummax()) - 1.0) * 100.0
        rolling_values = []
        if not rolling_frame.empty and symbol in rolling_frame.columns:
            rolling_values = rolling_frame[symbol].dropna().astype(float).tolist()

        positive_ratio = None
        if rolling_values:
            positive_ratio = round(
                100.0
                * sum(1 for value in rolling_values if value > 0)
                / len(rolling_values),
                2,
            )

        instrument = instrument_map[symbol]
        metrics.append(
            {
                "symbol": symbol,
                "display_name": instrument.display_name or symbol,
                "currency": instrument.currency,
                "last_price": round(float(ordered["price"].iloc[-1]), 4),
                "total_return_pct": total_return,
                "cagr_pct": cagr,
                "annualized_volatility_pct": annualized_volatility,
                "max_drawdown_pct": round(float(drawdown.min()), 4),
                "sharpe_ratio": sharpe_ratio,
                "best_rolling_return_pct": round(max(rolling_values), 4)
                if rolling_values
                else None,
                "worst_rolling_return_pct": round(min(rolling_values), 4)
                if rolling_values
                else None,
                "positive_rolling_ratio_pct": positive_ratio,
            }
        )

    return metrics


def build_correlation_matrix(
    series_by_symbol: dict[str, pd.DataFrame],
) -> list[dict[str, object]]:
    merged: pd.DataFrame | None = None

    for symbol, frame in series_by_symbol.items():
        current = frame.copy().sort_values("date")
        current = pd.DataFrame(
            {
                "date": current["date"].to_numpy(),
                symbol: current["price"].pct_change().to_numpy(),
            }
        )
        merged = (
            current if merged is None else merged.merge(current, on="date", how="outer")
        )

    if merged is None:
        return []

    returns = merged.set_index("date")
    correlation = returns.corr(min_periods=5)
    symbols = list(series_by_symbol.keys())
    payload: list[dict[str, object]] = []

    for row_symbol in symbols:
        row: dict[str, object] = {"symbol": row_symbol}
        for column_symbol in symbols:
            value = None
            if row_symbol in correlation.index and column_symbol in correlation.columns:
                current = correlation.loc[row_symbol, column_symbol]
                if pd.notna(current):
                    value = round(float(current), 4)
            row[column_symbol] = value
        payload.append(row)

    return payload


def frame_return_pct(frame: pd.DataFrame) -> float | None:
    """Il rendimento di una serie di prezzi dal primo all'ultimo giorno."""
    prices = frame["price"].dropna()
    if len(prices) < 2 or float(prices.iloc[0]) <= 0:
        return None
    return _safe_pct(float(prices.iloc[-1]) / float(prices.iloc[0]) - 1.0)


def frame_to_payload(frame: pd.DataFrame) -> list[dict[str, object]]:
    if frame.empty:
        return []

    prepared = frame.copy()
    prepared = pd.DataFrame(
        {
            "date": pd.to_datetime(prepared["date"]).dt.date.astype(str).to_numpy(),
            **{
                column: prepared[column].to_numpy()
                for column in prepared.columns
                if column != "date"
            },
        }
    )
    records = prepared.to_dict(orient="records")

    for record in records:
        for key, value in list(record.items()):
            if pd.isna(value):
                record[key] = None
            elif isinstance(value, float):
                record[key] = round(value, 4)

    return records


def _window_offset(window_value: int, window_unit: str) -> pd.DateOffset:
    if window_unit == "day":
        return pd.DateOffset(days=window_value)
    if window_unit == "month":
        return pd.DateOffset(months=window_value)
    return pd.DateOffset(years=window_value)


def window_label(window_value: int, window_unit: str) -> str:
    if window_unit == "day":
        suffix = "giorno" if window_value == 1 else "giorni"
    elif window_unit == "month":
        suffix = "mese" if window_value == 1 else "mesi"
    else:
        suffix = "anno" if window_value == 1 else "anni"
    return f"{window_value} {suffix}"


def _safe_pct(value: float) -> float | None:
    if pd.isna(value):
        return None
    return round(float(value * 100.0), 4)
