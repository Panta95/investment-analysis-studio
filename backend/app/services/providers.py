from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

from app.core.diagnostics import traced
from app.services.borsa_italiana import (
    BorsaItalianaCertificateService,
    BorsaItalianaDataError,
    BorsaItalianaDataService,
)
from app.services.morningstar import MorningstarDataError, MorningstarDataService
from app.services.price_freshness import SESSION_CLOSE_HOUR
from app.services.price_validation import (
    validate_identity,
    validate_window,
    validated_prices,
)
from app.services.provider_contract import ProviderCapabilities, ProviderFailure
from app.services.text import clean_text as _clean_string


class DataProviderError(ProviderFailure):
    pass


@dataclass
class ProviderPayload:
    metadata: dict[str, str | None]
    prices: list[dict[str, str | float | None]]


class MarketDataProvider(Protocol):
    provider_name: str
    capabilities: ProviderCapabilities

    def download_history(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        item_range: int = 0,
    ) -> ProviderPayload: ...

    def search_instruments(
        self, query: str, limit: int = 8
    ) -> list[dict[str, str | None]]: ...


_ROME = ZoneInfo("Europe/Rome")


def _provisional_day(zone: Any, now: datetime | None = None) -> str | None:
    """Il giorno di borsa la cui barra non e' ancora una chiusura, None se lo e'.

    Stessa regola di price_freshness: la seduta di oggi conta come chiusa dopo
    SESSION_CLOSE_HOUR, ma nell'ora della borsa (il fuso delle barre giornaliere),
    cosi' New York resta provvisoria fino a sera tarda in Italia.
    """
    local = (now or datetime.now(UTC)).astimezone(zone or _ROME)
    return local.date().isoformat() if local.hour < SESSION_CLOSE_HOUR else None


class YahooFinanceProvider:
    provider_name = "yahoo"
    capabilities = ProviderCapabilities(
        search=True, total_return=True, current_quote=True
    )

    @traced()
    def download_history(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        item_range: int = 0,
    ) -> ProviderPayload:
        ticker = yf.Ticker(symbol)
        try:
            history = ticker.history(
                start=start_date.isoformat(),
                end=(end_date + timedelta(days=1)).isoformat(),
                auto_adjust=False,
                actions=False,
            )
        except Exception as exc:  # pragma: no cover - network/provider failure
            raise DataProviderError(f"Download fallito per {symbol}: {exc}") from exc

        if history.empty:
            # An empty response does not establish a delisting: Yahoo can lack
            # a listing or suppress a transport error into an empty frame.
            raise DataProviderError(
                f"Nessuna quotazione disponibile per {symbol} nel periodo richiesto. "
                "Yahoo non ha restituito una serie: verifica il ticker e la copertura "
                "del listino oppure riprova. Questa risposta non dimostra che il "
                "titolo sia delistato o scaduto.",
                code="empty_data",
            )

        # Il fuso della borsa, prima che reset_index lo tolga dall'indice.
        exchange_zone = getattr(history.index, "tz", None)
        history = history.reset_index()
        timestamp_column = history.columns[0]
        fetched_at = datetime.now(UTC).isoformat()

        records = []
        for row in history.to_dict(orient="records"):
            try:
                current_date = pd.Timestamp(row[timestamp_column]).date().isoformat()
            except (TypeError, ValueError):
                current_date = None
            records.append(
                {
                    "trade_date": current_date,
                    "open": row.get("Open"),
                    "high": row.get("High"),
                    "low": row.get("Low"),
                    "close": row.get("Close"),
                    "adj_close": row.get("Adj Close"),
                    "volume": row.get("Volume"),
                    "fetched_at": fetched_at,
                }
            )
        # A seduta aperta Yahoo restituisce anche la barra di oggi, con il prezzo
        # del momento come 'Close'. Salvata fra le chiusure passerebbe per quella
        # del giorno, e la serie risulterebbe aggiornata fino a domani: la si
        # scarta finche' la seduta non e' finita, come fa Borsa Italiana.
        session = self._provisional_session(exchange_zone)
        provisional = [r for r in records if r["trade_date"] == session]
        records = [r for r in records if r not in provisional]
        records = validated_prices("yahoo", symbol, records, excluded=len(provisional))

        # 'fast_info' arriva con la stessa risposta dello storico; 'info' e' invece
        # uno scraping a parte, lento e con un limite di frequenza che scatta
        # facilmente quando si aggiornano piu' simboli di fila. Serve solo per il
        # nome esteso, quindi lo si chiede una volta sola e non lo si pretende:
        # senza, si ripiega sul simbolo.
        try:
            fast_info = dict(ticker.fast_info or {})
        except Exception:  # noqa: BLE001 - dato facoltativo di yfinance
            fast_info = {}

        try:
            info = ticker.info or {}
        except Exception:  # noqa: BLE001 - dato facoltativo di yfinance
            info = {}

        metadata = {
            "provider": self.provider_name,
            "symbol": symbol,
            "display_name": (
                info.get("longName")
                or info.get("shortName")
                or fast_info.get("longName")
                or symbol
            ),
            "currency": info.get("currency") or fast_info.get("currency"),
            "quote_type": info.get("quoteType") or fast_info.get("quote_type"),
            "exchange_name": info.get("exchange") or fast_info.get("exchange"),
            "last_synced_at": fetched_at,
        }

        validate_identity(records.validation, info, {"symbol": symbol})
        metadata["source_timezone"] = info.get("exchangeTimezoneName") or fast_info.get(
            "timezone"
        )
        records = validated_prices(
            "yahoo", symbol, records, source_timezone=metadata["source_timezone"]
        )
        validate_window(records.validation, start_date, end_date)
        return ProviderPayload(metadata=metadata, prices=records)

    def _provisional_session(self, zone: Any) -> str | None:
        return _provisional_day(zone)

    @traced()
    def search_instruments(
        self, query: str, limit: int = 8
    ) -> list[dict[str, str | None]]:
        cleaned = query.strip()
        if not cleaned:
            return []

        try:
            search = yf.Search(
                cleaned,
                max_results=limit,
                news_count=0,
                lists_count=0,
                recommended=0,
                raise_errors=True,
            )
        except Exception as exc:  # pragma: no cover - provider/network failure
            raise DataProviderError(f"Ricerca Yahoo Finance fallita: {exc}") from exc

        results: list[dict[str, str | None]] = []
        for quote in search.quotes[:limit]:
            symbol = _clean_string(quote.get("symbol"))
            display_name = _clean_string(quote.get("longname")) or _clean_string(
                quote.get("shortname")
            )
            if not symbol or not display_name:
                continue

            results.append(
                {
                    "provider": self.provider_name,
                    "symbol": symbol,
                    "display_name": display_name,
                    "secondary_identifier": _clean_string(quote.get("symbol")),
                    "exchange_name": _clean_string(quote.get("exchDisp"))
                    or _clean_string(quote.get("exchange")),
                    "quote_type": _clean_string(quote.get("quoteType"))
                    or _clean_string(quote.get("typeDisp")),
                    "currency": None,
                }
            )

        return _dedupe_results(results)


class YahooCryptoProvider(YahooFinanceProvider):
    """Yahoo per le cripto (BTC-USD): un mercato che non chiude mai.

    La barra di un giorno e' una chiusura solo quando il giorno UTC e' finito,
    alle 24:00: quella di oggi e' sempre il prezzo del momento, a qualunque
    ora. La regola delle borse (chiusa dopo SESSION_CLOSE_HOUR) la salverebbe
    nel pomeriggio come chiusura di oggi.
    """

    def _provisional_session(self, zone: Any) -> str | None:
        return datetime.now(UTC).date().isoformat()


class MorningstarProvider:
    provider_name = "morningstar"
    capabilities = ProviderCapabilities(
        search=True, total_return=True, holdings=True, browser_session=True
    )

    @traced()
    def download_history(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        item_range: int = 0,
    ) -> ProviderPayload:
        try:
            payload = MorningstarDataService().fetch_history(
                symbol,
                start_date=start_date,
                end_date=end_date,
                item_range=item_range,
            )
        except MorningstarDataError as exc:
            raise DataProviderError(str(exc)) from exc

        fetched_at = datetime.now(UTC).isoformat()
        metadata = {
            "provider": self.provider_name,
            "symbol": symbol,
            "security_id": payload.fund.get("code"),
            "isin": payload.fund.get("isin"),
            "display_name": payload.fund.get("name") or symbol,
            # La valuta del listing, non None: scriverla vuota faceva trattare il
            # NAV come se fosse gia' in euro.
            "currency": payload.fund.get("currency"),
            "quote_type": payload.fund.get("asset_type") or "fund",
            "exchange_name": payload.fund.get("exchange"),
            "last_synced_at": fetched_at,
        }
        return ProviderPayload(metadata=metadata, prices=payload.rows)

    @traced()
    def search_instruments(
        self, query: str, limit: int = 8
    ) -> list[dict[str, str | None]]:
        try:
            return MorningstarDataService().search_instruments(query, limit=limit)
        except MorningstarDataError as exc:
            raise DataProviderError(str(exc)) from exc


class _BorsaItalianaHistory:
    """Lo storico di Borsa Italiana: cambiano solo il servizio e il tipo di titolo."""

    provider_name = "borsaitaliana"
    quote_type: str
    #: Il titolo nel messaggio della ricerca: "crea la scheda <noun> ...".
    noun: str

    def _service(self):
        raise NotImplementedError

    def _listing(self, payload) -> dict[str, object]:
        return {"exchange_name": payload.instrument.get("exchange")}

    @traced()
    def download_history(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        item_range: int = 0,
    ) -> ProviderPayload:
        try:
            payload = self._service().fetch_history(
                symbol, start_date=start_date, end_date=end_date
            )
        except BorsaItalianaDataError as exc:
            raise DataProviderError(str(exc)) from exc

        fetched_at = datetime.now(UTC).isoformat()
        instrument = payload.instrument
        metadata = {
            "provider": self.provider_name,
            "symbol": symbol,
            "isin": instrument.get("isin"),
            "source_timezone": "Europe/Rome",
            "display_name": instrument.get("name") or symbol,
            # Dalla scheda, non indovinata: un titolo dell'ExtraMOT puo' quotare
            # in valuta estera, e darlo per euro ne falserebbe il controvalore
            # senza che nulla lo segnali.
            "currency": instrument.get("currency"),
            "quote_type": self.quote_type,
            **self._listing(payload),
            "last_synced_at": fetched_at,
        }
        return ProviderPayload(metadata=metadata, prices=payload.rows)

    @traced()
    def search_instruments(
        self, query: str, limit: int = 8
    ) -> list[dict[str, str | None]]:
        # Una lista vuota si leggerebbe "nessun risultato", che e' un'altra cosa:
        # la ricerca su Borsa Italiana non esiste, e le schede nascono da un ISIN
        # che si ha gia' sotto mano.
        raise DataProviderError(
            "Borsa Italiana non offre una ricerca per nome: crea la scheda "
            f"{self.noun} partendo dall'ISIN.",
            code="unsupported",
        )


class BorsaItalianaProvider(_BorsaItalianaHistory):
    capabilities = ProviderCapabilities(search=False)
    quote_type = "bond"
    noun = "obbligazione"

    def _service(self):
        return BorsaItalianaDataService()


class BorsaItalianaCertificateProvider(_BorsaItalianaHistory):
    """Gemello del precedente per i certificati: stessa casa, altra porta.

    Borsa Italiana serve obbligazioni e certificati da due servizi diversi, e
    quello delle obbligazioni interrogato su un certificato risponde zero righe
    invece che un errore. Il nome del provider pero' e' lo stesso, perche' lo
    stesso e' la chiave in cache: ('borsaitaliana', ISIN). A distinguerli e' il
    tipo della scheda, che get_provider riceve apposta.
    """

    capabilities = ProviderCapabilities(search=False, current_quote=True)
    quote_type = "certificate"
    noun = "certificato"

    def _service(self):
        return BorsaItalianaCertificateService()

    def _listing(self, payload) -> dict[str, object]:
        return {
            "listing": payload.mic,
            "exchange_name": payload.instrument.get("exchange") or payload.mic,
        }


def get_provider(
    name: str, *, instrument_type: str | None = None
) -> MarketDataProvider:
    """Il provider che sa scaricare questo simbolo.

    `instrument_type` serve a un caso solo, e non e' un caso raro: sotto il nome
    'borsaitaliana' ci sono due servizi diversi, uno per il MOT e uno per SeDeX
    e Cert-X, e il simbolo da solo non basta a scegliere -- un ISIN e' un ISIN.
    Prima la scelta si prendeva fuori dal registro, ed e' il motivo per cui i
    certificati non avevano ne' l'incrementale ne' l'esito ricco.
    """
    if name == "yahoo":
        return YahooFinanceProvider()
    if name == "morningstar":
        return MorningstarProvider()
    if name == "borsaitaliana":
        if instrument_type == "certificate":
            return BorsaItalianaCertificateProvider()
        return BorsaItalianaProvider()
    raise DataProviderError(f"Provider non supportato: {name}", code="unsupported")


def _dedupe_results(
    results: list[dict[str, str | None]],
) -> list[dict[str, str | None]]:
    deduped: list[dict[str, str | None]] = []
    seen = set()
    for result in results:
        symbol = (result.get("symbol") or "").upper()
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        deduped.append(result)
    return deduped
