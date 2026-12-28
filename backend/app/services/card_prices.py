"""Le fonti dei prezzi di una scheda e i prezzi scritti a mano.

Serve alla linguetta Prezzi: al posto delle tessere Provider e Identificativo e
del pulsante "Leggi copertura", una tabella con ogni fonte in cui la scheda ha
(o potrebbe avere) una serie, nell'ordine in cui la app le legge, e quale vale.

Le regole sono quelle della lettura, non regole nuove:

- l'ordine e' `read_routes` (Morningstar, Yahoo, Borsa Italiana, poi il manuale);
- *in uso* e' la fonte che valorizza la scheda: quella dell'ultimo prezzo, se
  ha uno storico (`card_market.valuation_series`, la stessa dei rendimenti
  della Panoramica), altrimenti la prima rotta con dati;
- *per le analisi* e' la serie total return che usano Confronto, benchmark,
  regressioni e fattori (`return_series.total_return_route`): puo' essere
  un'altra, quella con piu' storia;
- il manuale non e' mai "in uso" per la serie: vale solo nei giorni che le
  altre fonti non coprono.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.db.cache import get_price_coverage
from app.db.connection import get_connection
from app.services.errors import NotFoundError
from app.services.price_routing import read_routes, write_route
from app.services.return_series import ALL_HISTORY_START, total_return_route


def _excluded_count(provider: str, symbol: str) -> int:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT COUNT(*) FROM price_exclusions WHERE provider=? AND symbol=?",
            (provider, symbol),
        ).fetchone()
    return int(row[0]) if row else 0


def price_sources(card: dict[str, Any]) -> dict[str, Any]:
    """Ogni fonte della scheda con copertura, ultimo tentativo e ruolo.

    Si mostrano le fonti che hanno prezzi o un tentativo registrato, piu' quella
    da cui si scarica (anche vuota: e' la prima da guardare se non arriva
    niente). Una rotta solo teorica, mai provata e vuota, sarebbe rumore.
    """
    from app.services.card_market import valuation_series
    from app.services.portfolios import resolve_latest_price

    card_id = card["id"]
    in_use, _ = valuation_series(
        card, resolve_latest_price({**card, "card_id": card_id})
    )
    analysis = total_return_route(card_id, card, ALL_HISTORY_START, date.today())
    primary = write_route(card_id, card)
    sources = []
    for route in read_routes(card_id, card):
        coverage = get_price_coverage(route.provider, route.symbol)
        is_primary = bool(
            primary
            and primary.provider == route.provider
            and primary.symbol == route.symbol
        )
        if not (coverage["row_count"] or coverage["last_attempt_at"] or is_primary):
            continue
        sources.append(
            dict(
                provider=route.provider,
                label=route.label,
                symbol=route.symbol,
                row_count=coverage["row_count"] or 0,
                min_date=coverage["min_date"],
                max_date=coverage["max_date"],
                last_attempt_at=coverage["last_attempt_at"],
                last_attempt_status=coverage["last_attempt_status"],
                last_success_at=coverage["last_success_at"],
                excluded_count=_excluded_count(route.provider, route.symbol),
                in_use=(
                    route.provider == in_use["provider"]
                    and route.symbol == in_use["symbol"]
                ),
                analysis=bool(
                    analysis
                    and route.provider == analysis.provider
                    and route.symbol == analysis.symbol
                ),
                primary=is_primary,
            )
        )
    return dict(card_id=card_id, in_use=in_use["provider"], sources=sources)


def delete_manual_price(card_id: str, trade_date: date) -> None:
    """Toglie un prezzo scritto a mano; un'esclusione sullo stesso giorno sparisce con lui."""
    day = trade_date.isoformat()
    with get_connection() as connection:
        deleted = connection.execute(
            "DELETE FROM prices WHERE provider='manual' AND symbol=? AND trade_date=?",
            (card_id, day),
        ).rowcount
        if not deleted:
            raise NotFoundError(f"Nessun prezzo manuale il {trade_date:%d/%m/%Y}.")
        connection.execute(
            "DELETE FROM price_exclusions WHERE provider='manual' AND symbol=? AND trade_date=?",
            (card_id, day),
        )
        connection.execute(
            "DELETE FROM manual_price_notes WHERE card_id=? AND trade_date=?",
            (card_id, day),
        )


def save_manual_price_note(
    card_id: str, trade_date: date, note: str | None
) -> str | None:
    """Scrive (o toglie, se vuota) la nota di un prezzo manuale."""
    text = " ".join((note or "").split()) or None
    day = trade_date.isoformat()
    with get_connection() as connection:
        if text:
            connection.execute(
                "INSERT INTO manual_price_notes (card_id, trade_date, note) VALUES (?, ?, ?)"
                " ON CONFLICT (card_id, trade_date) DO UPDATE SET note = excluded.note",
                (card_id, day, text),
            )
        else:
            connection.execute(
                "DELETE FROM manual_price_notes WHERE card_id=? AND trade_date=?",
                (card_id, day),
            )
    return text


def manual_price_notes(card_id: str) -> dict[str, str]:
    """Le note dei prezzi manuali di una scheda, per data."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT trade_date, note FROM manual_price_notes WHERE card_id=?",
            (card_id,),
        ).fetchall()
    return {str(row["trade_date"]): str(row["note"]) for row in rows}
