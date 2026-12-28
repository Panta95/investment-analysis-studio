"""Ricerca degli strumenti e aggiornamento dello storico dai provider."""

from __future__ import annotations

import time
from datetime import date

from app.core.diagnostics import diagnostics
from app.db.cache import get_price_coverage
from app.schemas.market import (
    PriceRefreshRequest,
    PriceRefreshResponse,
    PriceRefreshResult,
)
from app.schemas.price_validation import with_validation
from app.services.errors import MarketDataError
from app.services.network_env import provider_network_env
from app.services.price_freshness import (
    days_since,
    refresh_result,
    skip_reason,
    skipped_result,
)
from app.services.price_ingestion import persist_history, price_attempt
from app.services.price_symbols import canonical_symbol
from app.services.price_validation import validation_details
from app.services.provider_contract import ProviderFailure, provider_error_code
from app.services.providers import DataProviderError, get_provider


class MarketDownloads:
    """Ricerca e download dello storico dai provider: le sole chiamate di rete
    di `AnalysisService`, che l'analisi non fa mai (legge solo la cache)."""

    def search_instruments(
        self, provider_name: str, query: str, limit: int = 8
    ) -> list[dict[str, str | None]]:
        provider = get_provider(provider_name)
        try:
            with provider_network_env():
                return provider.search_instruments(query, limit=limit)
        except DataProviderError as exc:
            raise MarketDataError(
                str(exc), error_code=provider_error_code(exc)
            ) from exc
        except Exception as exc:  # pragma: no cover - provider/runtime failure
            raise MarketDataError(
                f"Ricerca {provider_name} fallita: {_clean_provider_error(exc)}"
            ) from exc

    def refresh_history(self, payload: PriceRefreshRequest) -> PriceRefreshResponse:
        """Scarica lo storico di un simbolo; solleva MarketDataError se fallisce.

        La risposta ha un solo esito: anche un aggiornamento saltato o senza righe
        nuove ('unchanged', il piu' comune di lunedi' mattina) e' un esito valido.
        """
        started = time.monotonic()
        result = self._refresh_symbol(payload)
        diagnostics.emit(
            "refresh.history_completed",
            provider=payload.provider,
            total=1,
            errors=int(result.status == "error"),
            updated=int(result.status == "updated"),
            skipped=int(result.status == "skipped"),
            duration_ms=round((time.monotonic() - started) * 1000),
        )
        if result.status == "error":
            error = MarketDataError(
                f"{result.symbol}: {result.message}"
                if result.message
                else "Aggiornamento prezzi non riuscito.",
                error_code=result.error_code or "provider_error",
            )
            error.results = [result.model_dump()]
            raise error

        return PriceRefreshResponse(
            provider=payload.provider,
            start_date=payload.start_date,
            end_date=payload.end_date,
            results=[result],
        )

    def _refresh_symbol(self, payload: PriceRefreshRequest) -> PriceRefreshResult:
        symbol = payload.symbol
        cache_symbol = canonical_symbol(payload.provider, symbol)
        before = get_price_coverage(payload.provider, cache_symbol)
        # La chiamata piu' economica e' quella che non si fa. Se la serie
        # arriva gia' all'ultima seduta chiusa -- o se si e' chiesto pochi
        # minuti fa e la fonte non aveva niente -- scaricarla non puo'
        # portare niente: 'force' resta per quando si sospetta che il dato
        # in cache sia sbagliato, non solo vecchio.
        reason = None if payload.force else skip_reason(before)
        if reason is not None:
            return skipped_result(symbol, before, reason)
        try:
            validation = self._download_history(
                provider_name=payload.provider,
                symbol=cache_symbol,
                start_date=payload.start_date,
                end_date=payload.end_date,
                item_range=payload.item_range or 0,
                instrument_type=payload.instrument_type,
            )
        except MarketDataError as exc:
            diagnostics.emit(
                "provider.failed",
                level="ERROR",
                provider=payload.provider,
                symbol=symbol,
                exc=exc,
            )
            after = get_price_coverage(payload.provider, cache_symbol)
            failed = PriceRefreshResult(
                symbol=symbol,
                status="error",
                rows_received=0,
                new_rows=0,
                last_date=(str(after["max_date"]) if after.get("max_date") else None),
                stale_days=days_since(after.get("max_date")),
                before=before,
                after=after,
                message=str(exc),
                error_code=provider_error_code(exc),
            )
            return with_validation(failed, validation_details(exc))

        after = get_price_coverage(payload.provider, cache_symbol)
        return with_validation(
            refresh_result(symbol, validation.rows_received, before, after),
            validation.public(),
        )

    def _download_history(
        self,
        provider_name: str,
        symbol: str,
        start_date: date,
        end_date: date,
        item_range: int = 0,
        instrument_type: str | None = None,
    ):
        provider = get_provider(provider_name, instrument_type=instrument_type)
        start_date = _download_start_date(provider_name, symbol, start_date)

        try:
            with price_attempt(provider_name, symbol):
                with provider_network_env():
                    payload = provider.download_history(
                        symbol, start_date, end_date, item_range
                    )
                return persist_history(
                    provider_name,
                    symbol,
                    payload.metadata,
                    payload.prices,
                    instrument_type=instrument_type,
                )
        except ProviderFailure as exc:
            raise MarketDataError(
                str(exc), error_code=provider_error_code(exc)
            ) from exc


#: I fornitori che correggono il passato. Per loro il download si riapre
#: dall'inizio; per gli altri basta la coda. Vedi _download_start_date.
_PROVIDERS_THAT_REVISE_THE_PAST = frozenset({"yahoo", "morningstar"})


def _download_start_date(provider_name: str, symbol: str, start_date: date) -> date:
    """Da quale data riscaricare, dato cio' che c'e' gia' in cache.

    Due regole opposte, e la differenza sta nel dato, non nel fornitore.

    **Chi rivede il passato si riscarica dall'inizio.** L'Adj Close di Yahoo e'
    ricalcolato all'indietro su tutta la serie a ogni nuovo dividendo:
    riscaricare le sole date recenti lascerebbe le righe vecchie con un fattore
    di aggiustamento precedente, e un salto artificiale nella serie proprio al
    confine fra i due download.

    **Chi non lo rivede si riscarica dalla coda.** Il prezzo di un'obbligazione
    non viene corretto a posteriori: non stacca dividendi, e il prezzo di
    riferimento del 3 marzo 2019 resta quello per sempre. Riaprire ogni volta
    dieci anni di storia per aggiungere una settimana sarebbe solo traffico.
    E' la stessa asimmetria gia' riconosciuta per i tassi di cambio in
    'fx._download_start', la cui docstring avverte di non uniformare le due
    regole: non e' una svista che siano diverse, e non vanno fatte convergere.

    Si riparte dall'ultimo giorno gia' coperto, non dal successivo: un giorno di
    sovrapposizione costa nulla (l'ON CONFLICT riscrive la riga identica) e
    recupera una quotazione pubblicata in ritardo.
    """
    coverage = get_price_coverage(provider_name, symbol)
    if provider_name in _PROVIDERS_THAT_REVISE_THE_PAST:
        min_date = coverage.get("min_date")
        if not min_date:
            return start_date
        return min(start_date, date.fromisoformat(str(min_date)))

    max_date = coverage.get("max_date")
    if not max_date:
        # Prima esecuzione: si prende tutto quello che il fornitore conserva.
        return start_date
    return max(start_date, date.fromisoformat(str(max_date)))


def _clean_provider_error(exc: Exception) -> str:
    message = str(exc).strip().replace("\n", " ")
    if "Unable to obtain driver for chrome" in message:
        return "driver Chrome/Selenium non disponibile. La ricerca prosegue con gli altri provider."
    return message or exc.__class__.__name__
