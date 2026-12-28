"""Mattoni delle curve di portafoglio: operazioni con gli effetti fiscali, serie con riporto, errori e metriche (rendimento, drawdown, volatilita', rischio relativo)."""

from __future__ import annotations

import itertools
import math
from bisect import bisect_right
from datetime import date, timedelta
from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.db.transactions import list_transactions as stored_transactions
from app.schemas.transactions import (
    PortfolioHistoryPoint,
)
from app.services.errors import ServiceError
from app.services.position_replay import (
    CASH_FLOW_TYPES,
    DIVIDEND_TYPES,
)

EPSILON = 1e-9


# Giorni di borsa in un anno: annualizza la volatilita', come nell'analisi.
TRADING_DAYS = 252


# Oltre un +-25% in un giorno l'indice non sta misurando il mercato: e' un prezzo
# sbagliato (cambio di fonte, pence al posto di sterline) o un'operazione che non
# torna. Lo si dice, indicando i giorni peggiori.
_ANOMALOUS_DAILY_RETURN = 0.25


_ANOMALIES_SHOWN = 3


def list_transactions(portfolio_id):
    from app.db.connection import get_connection
    from app.services.tax.accounting import portfolio_effects

    rows = stored_transactions(portfolio_id)
    with get_connection() as c:
        portfolio = c.execute(
            "SELECT user_id FROM portfolios WHERE id=?", (portfolio_id,)
        ).fetchone()
    if portfolio:
        rows.extend(portfolio_effects(portfolio[0], portfolio_id)[1])
    return sorted(
        rows, key=lambda r: (r["trade_date"], r.get("created_at", ""), r["id"])
    )


# Sotto un centesimo di punto di tracking error annuo le due curve coincidono:
# lo scostamento residuo e' arrotondamento, e l'information ratio (che ci
# divide per) sarebbe rumore diviso rumore.
_MIN_TRACKING_ERROR = 0.01


# Finestra della volatilita' rolling, in giorni di calendario, e minimo di
# osservazioni per calcolarla: sotto una ventina di rendimenti la deviazione
# standard e' un numero che balla, e mostrarlo sarebbe peggio che tacerlo.
VOLATILITY_WINDOW_DAYS = 90


_VOLATILITY_MIN_OBSERVATIONS = 20


class PortfolioHistoryError(ServiceError):
    pass


class BenchmarkUnavailable(ServiceError):
    """Il benchmark non e' calcolabile con i dati in cache (prezzi o cambi che
    mancano). Non e' un errore della richiesta: si perde il confronto, non
    l'andamento, e lo si dice con un avviso."""


class ForwardFilledSeries:
    """Valori per data con riporto in avanti dell'ultimo noto, mai all'indietro."""

    def __init__(self, values: dict[date, float]) -> None:
        self._days = sorted(values)
        self._values = values

    def at(self, day: date) -> float | None:
        index = bisect_right(self._days, day)
        if index == 0:
            return None
        return self._values[self._days[index - 1]]

    @property
    def days(self) -> list[date]:
        return self._days


def growth_pct(first: float, last: float) -> float | None:
    if first <= EPSILON:
        return None
    return round((last / first - 1.0) * 100.0, 2)


def relative_risk(
    portfolio: dict[date, float],
    benchmark: dict[date, float],
    days: list[date],
) -> tuple[float | None, float | None, float | None, float | None, float | None]:
    """Beta, correlazione, tracking error, alfa e information ratio.

    Le due serie stanno sullo stesso calendario per costruzione (il benchmark e'
    campionato sulle date del portafoglio), quindi i rendimenti sono presi sugli
    stessi intervalli: e' cio' che rende confrontabili le due sequenze.

    L'alfa e' di Jensen, sui rendimenti giornalieri e annualizzato: il
    rendimento oltre quello che il beta spiega. E' la misura che
    l'extra-rendimento non da': comprare il benchmark a leva due ha un
    extra-rendimento positivo ma alfa zero, perche' tutto il di piu' e' rischio
    di mercato preso in dose doppia. Qui non si sottrae un tasso privo di
    rischio: e' un confronto fra due strumenti, non un giudizio assoluto.

    L'information ratio e' l'extra-rendimento medio diviso per il suo
    scostamento (annualizzato): dice quanto il battere il benchmark e' stato
    *costante*, non quanto e' stato grande. None quando le due curve
    coincidono: senza scostamento il rapporto non esiste, e sotto un
    centesimo di punto di tracking error lo scostamento e' arrotondamento,
    non gestione -- rumore diviso rumore darebbe un numero qualsiasi.
    """
    portfolio_returns: list[float] = []
    benchmark_returns: list[float] = []
    for previous, current in itertools.pairwise(days):
        if portfolio[previous] <= EPSILON or benchmark[previous] <= EPSILON:
            continue
        portfolio_returns.append(portfolio[current] / portfolio[previous] - 1.0)
        benchmark_returns.append(benchmark[current] / benchmark[previous] - 1.0)

    count = len(portfolio_returns)
    if count < _VOLATILITY_MIN_OBSERVATIONS:
        return None, None, None, None, None

    portfolio_mean = sum(portfolio_returns) / count
    benchmark_mean = sum(benchmark_returns) / count
    covariance = sum(
        (p - portfolio_mean) * (b - benchmark_mean)
        for p, b in zip(portfolio_returns, benchmark_returns, strict=True)
    ) / (count - 1)
    portfolio_variance = sum((p - portfolio_mean) ** 2 for p in portfolio_returns) / (
        count - 1
    )
    benchmark_variance = sum((b - benchmark_mean) ** 2 for b in benchmark_returns) / (
        count - 1
    )

    beta = (
        round(covariance / benchmark_variance, 4)
        if benchmark_variance > EPSILON
        else None
    )
    deviation = math.sqrt(portfolio_variance) * math.sqrt(benchmark_variance)
    correlation = round(covariance / deviation, 4) if deviation > EPSILON else None

    differences = [
        p - b for p, b in zip(portfolio_returns, benchmark_returns, strict=True)
    ]
    difference_mean = sum(differences) / count
    difference_variance = sum((d - difference_mean) ** 2 for d in differences) / (
        count - 1
    )
    difference_deviation = math.sqrt(difference_variance)
    annualized_te = difference_deviation * math.sqrt(TRADING_DAYS) * 100.0
    tracking_error = round(annualized_te, 4)

    alpha = (
        round(
            (portfolio_mean - beta * benchmark_mean) * TRADING_DAYS * 100.0,
            2,
        )
        if beta is not None
        else None
    )
    information_ratio = (
        round(difference_mean / difference_deviation * math.sqrt(TRADING_DAYS), 2)
        if annualized_te >= _MIN_TRACKING_ERROR
        else None
    )

    return beta, correlation, tracking_error, alpha, information_ratio


def twr_and_drawdown(
    days: list[date],
    values: dict[date, float],
    transactions: list[dict[str, Any]],
    anomalies: list[tuple[date, float]] | None = None,
    held: dict[date, float] | None = None,
) -> dict[date, tuple[float, float]]:
    """Indice time-weighted (base 100) e drawdown su di esso, per data.

    Il TWR misura il rendimento degli strumenti ripulito dal timing dei
    versamenti, concatenando geometricamente il rendimento di ogni giorno.

    Un giorno con operazioni si spezza in due, come vuole il TWR quando arriva
    un flusso: prima il mercato, poi l'operazione. 'held' dice quanto valgono
    ai prezzi di oggi le posizioni di ieri, e allora

        mercato    = (held + dividendi) / V_precedente
        operazione = (V + uscite) / (held + entrate)

    Il secondo fattore e' lo scarto fra quanto si e' pagato (o incassato) e
    quanto vale in chiusura cio' che si e' comprato (o venduto): commissioni,
    rateo, prezzo eseguito diverso dalla chiusura. Si divide per tutto il
    capitale dopo l'operazione. Prima il flusso stava tutto a fine giornata e
    lo scarto si divideva per il solo valore del giorno prima: con 1.000 euro
    investiti e un acquisto da 100.000, mezzo punto di scarto diventava un +50%
    in un giorno.

    Senza 'held' (un pagamento d'imposta, che non muove quantita', o una
    sostituzione di listing) il giorno resta intero:

        r = (V + uscite + dividendi - V_precedente - entrate)
            / max(V_precedente, entrate)

    con la base sulle entrate quando superano il capitale che c'era, per la
    stessa ragione.

    Ogni flusso conta nel primo giorno della curva da lui in poi, non solo se
    cade su un giorno della curva: un giorno senza il prezzo di una posizione
    manca dalla curva, e il suo acquisto, perso, sarebbe diventato rendimento
    il giorno in cui il prezzo arriva. I flussi fino al primo giorno sono la
    base di partenza.

    I dividendi rientrano come rendimento perche' il NAV cala allo stacco e
    'value_eur' non li contiene: senza, un ETF a distribuzione risulterebbe in
    perdita a ogni cedola.

    Il drawdown si calcola sull'indice, non sul valore: un prelievo abbassa il
    valore ma non e' una perdita, e sull'indice non appare.

    'anomalies', se passato, raccoglie i giorni con un rendimento oltre
    _ANOMALOUS_DAILY_RETURN: quasi sempre un prezzo sbagliato, non il mercato.
    """
    movements = _daily_movements(transactions)
    movement_days = sorted(movements)

    result: dict[date, tuple[float, float]] = {}
    index = 100.0
    peak = 100.0
    previous_day: date | None = None
    previous_value = 0.0

    for day in days:
        value = values[day]
        if previous_day is None:
            # Primo giorno: nessun rendimento ancora, l'indice parte a 100.
            result[day] = (round(index, 4), 0.0)
            previous_day, previous_value = day, value
            continue
        inflow = outflow = dividend = 0.0
        first = bisect_right(movement_days, previous_day)
        last = bisect_right(movement_days, day)
        for moved in movement_days[first:last]:
            day_in, day_out, day_dividend = movements[moved]
            inflow += day_in
            outflow += day_out
            dividend += day_dividend
        before = held.get(day) if held else None
        if before is not None and previous_value > EPSILON:
            market = (before + dividend) / previous_value
            after = before + inflow
            trade = (value + outflow) / after if after > EPSILON else 1.0
            daily = market * trade - 1
        else:
            base = max(previous_value, inflow)
            if base <= EPSILON:
                # Posizioni tutte chiuse: nessun rendimento calcolabile, il
                # flusso che arrivera' ristabilisce solo la base.
                previous_day, previous_value = day, value
                result[day] = (round(index, 4), round((index / peak - 1) * 100, 4))
                continue
            daily = (value + outflow + dividend - previous_value - inflow) / base
        previous_day, previous_value = day, value
        if anomalies is not None and abs(daily) > _ANOMALOUS_DAILY_RETURN:
            anomalies.append((day, daily))
        index *= 1 + daily
        peak = max(peak, index)
        drawdown = (index / peak - 1) * 100
        result[day] = (round(index, 4), round(drawdown, 4))

    return result


def _daily_movements(
    transactions: list[dict[str, Any]],
) -> dict[date, tuple[float, float, float]]:
    """Entrate, uscite e dividendi di ogni giorno, tutti positivi.

    Un acquisto e una vendita nello stesso giorno restano separati: solo le
    entrate decidono la base del giorno, e una vendita le compenserebbe.
    """
    totals: dict[date, tuple[float, float, float]] = {}
    for row in transactions:
        kind = str(row["type"])
        if kind not in CASH_FLOW_TYPES and kind not in DIVIDEND_TYPES:
            continue
        day = date.fromisoformat(str(row["trade_date"]))
        amount = float(row.get("amount_eur") or 0.0)
        inflow, outflow, dividend = totals.get(day, (0.0, 0.0, 0.0))
        if kind in DIVIDEND_TYPES:
            dividend += amount
        elif amount < 0:
            inflow -= amount
        else:
            outflow += amount
        totals[day] = (inflow, outflow, dividend)
    return totals


def anomaly_warnings(anomalies: list[tuple[date, float]]) -> list[str]:
    """I giorni peggiori, dal piu' lontano da zero: di solito bastano a trovare
    il prezzo sbagliato, e una lista lunga non la legge nessuno."""
    worst = sorted(anomalies, key=lambda item: abs(item[1]), reverse=True)
    return [
        diagnostic_warning(
            "portfolio_history.rendimento_giornaliero_anomalo",
            f"Rendimento giornaliero anomalo il {day.isoformat()} "
            f"({daily * 100:+.1f}%): quasi sempre e' un prezzo sbagliato o "
            "un'operazione che non torna, non il mercato. Controlla i prezzi e "
            "le operazioni di quel giorno: il TWR e il drawdown lo contano.",
            last_date=day.isoformat(),
        )
        for day, daily in worst[:_ANOMALIES_SHOWN]
    ]


def annualized_twr(points: list[PortfolioHistoryPoint]) -> float | None:
    """Il TWR del periodo in ragione d'anno (ACT/365.25, come il TIR).

    Il TWR e' cumulato: 46% in due anni e mezzo e 7% annuo di TIR sembrano in
    contraddizione, e non lo sono. Solo dall'anno in su: sotto, l'annuo di un
    buon trimestre e' una proiezione, non un risultato.
    """
    indexed = [p for p in points if p.twr_index is not None]
    if len(indexed) < 2:
        return None
    days = (
        date.fromisoformat(indexed[-1].date) - date.fromisoformat(indexed[0].date)
    ).days
    growth = (indexed[-1].twr_index or 0) / (indexed[0].twr_index or 100)
    if days < 365 or growth <= 0:
        return None
    return round((growth ** (365.25 / days) - 1) * 100, 2)


def period_volatility(points: list[PortfolioHistoryPoint]) -> float | None:
    """Volatilita' annualizzata sull'intero periodo, sempre sull'indice TWR."""
    return annualized_volatility(
        {
            date.fromisoformat(point.date): point.twr_index
            for point in points
            if point.twr_index is not None
        }
    )


def annualized_volatility(index_by_day: dict[date, float]) -> float | None:
    """Volatilita' di un'intera serie base 100: portafoglio o benchmark, stessa
    misura, cosi' i due numeri sullo schermo sono confrontabili davvero."""
    if len(index_by_day) <= _VOLATILITY_MIN_OBSERVATIONS:
        return None
    # Una sola finestra, lunga quanto tutto il periodo: la stessa misura di
    # rolling_volatility nel suo ultimo giorno.
    values = [value for _, value in _index_returns(index_by_day)]
    if len(values) < _VOLATILITY_MIN_OBSERVATIONS:
        return None
    mean = sum(values) / len(values)
    return _annualized(sum((value - mean) ** 2 for value in values) / (len(values) - 1))


def _index_returns(index_by_day: dict[date, float]) -> list[tuple[date, float]]:
    days = sorted(index_by_day)
    returns: list[tuple[date, float]] = []
    for previous, current in itertools.pairwise(days):
        base = index_by_day[previous]
        if base <= EPSILON:
            continue
        returns.append((current, index_by_day[current] / base - 1.0))
    return returns


def _annualized(variance: float) -> float:
    # Deviazione standard campionaria (n-1), come 'std()' di pandas nell'analisi.
    return round(math.sqrt(max(variance, 0.0)) * math.sqrt(TRADING_DAYS) * 100.0, 4)


def rolling_volatility(
    index_by_day: dict[date, float],
    window_days: int = VOLATILITY_WINDOW_DAYS,
) -> dict[date, float]:
    """Volatilita' annualizzata su una finestra mobile, per data.

    Si calcola sui rendimenti dell'**indice TWR**, non su quelli del valore: il
    valore lo muovono anche i versamenti, e un bonifico verrebbe misurato come
    volatilita'. E' la stessa ragione per cui il drawdown sta sull'indice.

    La finestra e' in giorni di calendario, non in osservazioni: la curva ha un
    punto per ogni giorno quotato piu' le date delle operazioni, quindi contare
    le osservazioni darebbe finestre di durata diversa a seconda di quanto si e'
    movimentato il portafoglio. Scorre con somme e somme dei quadrati: un
    passaggio solo, invece di riscandire tutti i rendimenti per ogni giorno.
    """
    returns = _index_returns(index_by_day)
    volatility: dict[date, float] = {}
    total = squares = 0.0
    first = last = 0
    for day in sorted(index_by_day):
        while last < len(returns) and returns[last][0] <= day:
            total += returns[last][1]
            squares += returns[last][1] ** 2
            last += 1
        window_start = day - timedelta(days=window_days)
        while first < last and returns[first][0] <= window_start:
            total -= returns[first][1]
            squares -= returns[first][1] ** 2
            first += 1
        count = last - first
        if count < _VOLATILITY_MIN_OBSERVATIONS:
            continue
        volatility[day] = _annualized((squares - total * total / count) / (count - 1))

    return volatility


def cumulative(
    transactions: list[dict[str, Any]],
    types: set[str],
    sign: float,
) -> ForwardFilledSeries:
    totals: dict[date, float] = {}
    for row in transactions:
        if str(row["type"]) not in types:
            continue
        day = date.fromisoformat(str(row["trade_date"]))
        totals[day] = totals.get(day, 0.0) + sign * float(row.get("amount_eur") or 0.0)

    running = 0.0
    cumulative: dict[date, float] = {}
    for day in sorted(totals):
        running += totals[day]
        cumulative[day] = running
    return ForwardFilledSeries(cumulative)


def position_label(state: dict[str, Any]) -> str:
    return str(
        state.get("card_name") or state.get("canonical_symbol") or state["card_id"]
    )
