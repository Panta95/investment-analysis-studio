"""Dati di prova scritti direttamente nel database: schede e prezzi.

Senza l'app HTTP: servono sia ai test di servizio sia a quelli su ApiTestCase.
"""

from __future__ import annotations

from datetime import date, timedelta

from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card


def stock_card(symbol: str, **extra) -> str:
    """Un'azione in euro con prezzi Yahoo, chiamata «Azione SIMBOLO»."""
    return insert_instrument_card(
        {
            "primary_identifier": symbol,
            "primary_identifier_type": "ticker",
            "instrument_type": "stock",
            "yahoo_symbol": symbol,
            "name": f"Azione {symbol}",
            "currency": "EUR",
            "morningstar_item_range": 0,
            "status": "active",
            **extra,
        }
    )["id"]


def etf_card(isin: str, name: str, **extra) -> str:
    """Un ETF in euro identificato dall'ISIN."""
    return str(
        insert_instrument_card(
            {
                "primary_identifier": isin,
                "primary_identifier_type": "isin",
                "instrument_type": "etf",
                "isin": isin,
                "name": name,
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
                **extra,
            }
        )["id"]
    )


def daily_prices(
    symbol: str, start: date, closes: list[float], provider: str = "yahoo"
) -> None:
    """Una chiusura al giorno da `start`, weekend compresi."""
    upsert_prices(
        provider,
        symbol,
        [
            {
                "trade_date": (start + timedelta(days=i)).isoformat(),
                "close": close,
                "adj_close": close,
                "fetched_at": "2026-01-01T00:00:00Z",
            }
            for i, close in enumerate(closes)
        ],
    )


def dated_prices(provider: str, symbol: str, prices: dict[str, float]) -> None:
    """Chiusure nei giorni indicati, {"AAAA-MM-GG": prezzo}."""
    upsert_prices(
        provider,
        symbol,
        [
            {
                "trade_date": day,
                "close": price,
                "adj_close": price,
                "fetched_at": "2026-01-06T00:00:00+00:00",
            }
            for day, price in prices.items()
        ],
    )


def price_card(
    identifier: str, instrument_type: str = "stock", currency: str = "EUR"
) -> str:
    """Una scheda attiva da cui scaricare prezzi: ticker Yahoo per un'azione, ISIN altrimenti."""
    yahoo = instrument_type == "stock"
    return insert_instrument_card(
        {
            "primary_identifier": identifier,
            "primary_identifier_type": "ticker" if yahoo else "isin",
            "yahoo_symbol": identifier if yahoo else None,
            "isin": None if yahoo else identifier,
            "name": identifier,
            "instrument_type": instrument_type,
            "currency": currency,
            "status": "active",
            "morningstar_item_range": 0,
        }
    )["id"]
