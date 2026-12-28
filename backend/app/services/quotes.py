from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import yfinance as yf

from app.core.diagnostics import diagnostics
from app.schemas.market import QuoteResult, QuotesResponse
from app.services.network_env import provider_network_env
from app.services.price_validation import PriceValidationError, validate_quote
from app.services.text import clean_error_message
from app.services.text import clean_text as _clean


class QuoteService:
    """Prezzi correnti via Yahoo Finance (yfinance fast_info, niente browser)."""

    def get_quotes(self, symbols: list[str]) -> QuotesResponse:
        results: list[QuoteResult] = []
        with provider_network_env():
            for symbol in symbols:
                try:
                    results.append(_fetch_quote(symbol))
                except PriceValidationError as exc:
                    results.append(
                        QuoteResult(
                            symbol=symbol,
                            fetched_at=datetime.now(UTC).isoformat(),
                            error=str(exc),
                            error_code="invalid_data",
                            **exc.validation.public(),
                        )
                    )
        return QuotesResponse(provider="yahoo", results=results)


def fetch_yahoo_profile(symbol: str) -> dict[str, Any]:
    """Metadati Yahoo (nome, valuta, exchange, tipo) per arricchire una scheda.

    Restituisce un dizionario vuoto se Yahoo non risponde: la creazione della
    scheda non deve fallire per un problema di rete.
    """
    cleaned = symbol.strip()
    if not cleaned:
        return {}

    with provider_network_env():
        ticker = yf.Ticker(cleaned)
        info: dict[str, Any] = {}
        fast_info: Any = None
        try:
            info = ticker.info or {}
        except Exception:  # noqa: BLE001 - dato facoltativo di yfinance
            info = {}
        try:
            fast_info = ticker.fast_info
        except Exception:  # noqa: BLE001 - dato facoltativo di yfinance
            fast_info = None

    return {
        "name": _clean(info.get("longName") or info.get("shortName")),
        "currency": _clean(info.get("currency"))
        or _clean(_fast_value(fast_info, "currency")),
        "exchange": _clean(info.get("fullExchangeName") or info.get("exchange"))
        or _clean(_fast_value(fast_info, "exchange")),
        "quote_type": _clean(info.get("quoteType"))
        or _clean(_fast_value(fast_info, "quote_type", "quoteType")),
        # Disponibili per le azioni: usati per la classificazione della scheda.
        "sector": _clean(info.get("sector")),
        "country": _clean(info.get("country")),
        "raw": {
            key: info.get(key) for key in _PROFILE_RAW_KEYS if info.get(key) is not None
        },
    }


_PROFILE_RAW_KEYS = (
    "symbol",
    "longName",
    "shortName",
    "currency",
    "exchange",
    "fullExchangeName",
    "quoteType",
    "market",
    "region",
    "sector",
    "industry",
    "country",
)


def _fetch_quote(symbol: str) -> QuoteResult:
    fetched_at = datetime.now(UTC).isoformat()
    try:
        ticker = yf.Ticker(symbol)
        fast_info = ticker.fast_info
    except Exception as exc:  # noqa: BLE001 - yfinance solleva di tutto: errore nella quotazione
        diagnostics.emit(
            "provider.failed", level="ERROR", provider="yahoo", symbol=symbol, exc=exc
        )
        return QuoteResult(
            symbol=symbol, fetched_at=fetched_at, error=_clean_error(exc)
        )

    price = _fast_value(fast_info, "last_price", "lastPrice")
    previous_close = _fast_value(fast_info, "previous_close", "previousClose")
    validate_quote(
        "yahoo",
        symbol,
        {
            "price": price,
            "previous_close": previous_close,
            "currency": _fast_value(fast_info, "currency"),
            "symbol": _fast_value(fast_info, "symbol"),
        },
        {"symbol": symbol},
    )
    price = float(price)
    previous_close = float(previous_close) if previous_close is not None else None
    change_pct = None
    if price is not None and previous_close:
        change_pct = round((price / previous_close - 1.0) * 100.0, 4)

    if price is None:
        return QuoteResult(
            symbol=symbol,
            fetched_at=fetched_at,
            error="Nessun prezzo corrente disponibile su Yahoo Finance.",
        )

    return QuoteResult(
        symbol=symbol,
        price=price,
        currency=_clean(_fast_value(fast_info, "currency")),
        previous_close=previous_close,
        change_pct=change_pct,
        exchange=_clean(_fast_value(fast_info, "exchange")),
        quoted_at=_market_time(ticker),
        fetched_at=fetched_at,
    )


def _market_time(ticker: Any) -> str | None:
    """L'istante dell'ultimo prezzo, dai metadati della serie che lo ha fornito.

    fast_info.last_price e' l'ultima chiusura della serie annuale; i metadati
    della stessa richiesta portano regularMarketTime. Senza, si sa solo quando
    l'abbiamo letto: un prezzo fermo da mesi passerebbe per un prezzo di oggi.
    """
    try:
        value = (ticker.get_history_metadata() or {}).get("regularMarketTime")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        moment = datetime.fromtimestamp(value, UTC)
    except Exception:  # noqa: BLE001 - orario facoltativo di yfinance
        return None
    # Mai nel futuro: un orologio di borsa avanti non deve far scadere la validazione.
    return min(moment, datetime.now(UTC)).isoformat()


def _fast_value(fast_info: Any, *names: str) -> Any:
    if fast_info is None:
        return None
    for name in names:
        value = None
        try:
            value = getattr(fast_info, name)
        except Exception:  # noqa: BLE001 - campo facoltativo di yfinance
            value = None
        if value is None:
            try:
                value = fast_info[name]
            except Exception:  # noqa: BLE001 - campo facoltativo di yfinance
                value = None
        if value is not None:
            return value
    return None


def _clean_error(exc: Exception) -> str:
    # Nelle quotazioni il messaggio finisce in una cella della UI: piu' corto.
    return clean_error_message(exc, max_length=300)
