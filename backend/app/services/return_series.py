"""Quale serie total return usare per misurare un rendimento.

La valorizzazione prende il prezzo piu' recente di qualunque fonte, e le curve
accodano una fonte dopo l'altra (portfolios._source_chain). Per un rendimento
no: due serie total return di fonti diverse hanno livelli diversi, e
incollarle inventerebbe un rendimento nel punto di giunzione. Se ne usa una
sola, e conviene che sia la piu' lunga fra quelle aggiornate: Analisi,
benchmark, regressioni e fattori misurano meglio con piu' storia.

La regola, in ordine:
- contano solo le rotte con prezzi nel periodo, il prezzo manuale per ultimo
  (e' una serie di punti sparsi, non uno storico);
- una rotta indietro di oltre PEER_LAG_DAYS rispetto alla piu' aggiornata e'
  ferma e passa in coda;
- fra le aggiornate vince quella con il primo prezzo piu' vecchio;
- a parita' decide la priorita' di read_routes (Morningstar, Yahoo, Borsa
  Italiana).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.db.cache import get_price_window
from app.services.price_freshness import PEER_LAG_DAYS
from app.services.price_routing import PriceRoute, read_routes


def _ranked(
    card_id: str, card: dict[str, Any], start_date: date, end_date: date
) -> tuple[list[PriceRoute], list[PriceRoute]]:
    """Le rotte con prezzi nel periodo, nell'ordine della regola, e quelle senza."""
    windows: list[tuple[int, PriceRoute, dict[str, str]]] = []
    empty: list[PriceRoute] = []
    for index, route in enumerate(read_routes(card_id, card)):
        window = get_price_window(route.provider, route.symbol, start_date, end_date)
        if window is None:
            empty.append(route)
        else:
            windows.append((index, route, window))
    series = [item for item in windows if item[1].provider != "manual"]
    manual = [item for item in windows if item[1].provider == "manual"]
    if not series:
        return [route for _, route, _ in manual], empty
    freshest = max(date.fromisoformat(item[2]["last_date"]) for item in series)

    def fresh(item: tuple[int, PriceRoute, dict[str, str]]) -> bool:
        last = date.fromisoformat(item[2]["last_date"])
        return (freshest - last).days <= PEER_LAG_DAYS

    current = sorted(
        (item for item in series if fresh(item)),
        key=lambda item: (item[2]["first_date"], item[0]),
    )
    stale = [item for item in series if not fresh(item)]
    return [route for _, route, _ in current + stale + manual], empty


def total_return_routes(
    card_id: str, card: dict[str, Any], start_date: date, end_date: date
) -> list[PriceRoute]:
    """Le rotte della scheda dalla migliore per misurare un rendimento in giu'.

    Sono tutte, nell'ordine in cui provarle: chi scorre l'elenco e prende la
    prima con righe ottiene la scelta della regola; le rotte senza prezzi nel
    periodo restano in fondo, nell'ordine di priorita'.
    """
    ranked, empty = _ranked(card_id, card, start_date, end_date)
    return ranked + empty


def total_return_route(
    card_id: str, card: dict[str, Any], start_date: date, end_date: date
) -> PriceRoute | None:
    """La rotta scelta, o None se nessuna ha prezzi nel periodo."""
    ranked, _ = _ranked(card_id, card, start_date, end_date)
    return ranked[0] if ranked else None


#: Dal primo giorno possibile: per sapere da quando una scheda ha storico.
ALL_HISTORY_START = date(1900, 1, 1)


def total_return_start(
    card_id: str, card: dict[str, Any], end_date: date
) -> tuple[PriceRoute, date] | None:
    """La rotta scelta su tutto lo storico fino a end_date e il suo primo giorno."""
    route = total_return_route(card_id, card, ALL_HISTORY_START, end_date)
    if route is None:
        return None
    window = get_price_window(route.provider, route.symbol, ALL_HISTORY_START, end_date)
    if window is None:
        return None
    return route, date.fromisoformat(window["first_date"])
