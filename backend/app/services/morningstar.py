from __future__ import annotations

import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

import requests

from app.core.diagnostics import diagnostics as diagnostic_log
from app.core.diagnostics import traced
from app.services.holdings_normalization import normalize_holding_records
from app.services.instrument_metadata import normalize_currency
from app.services.isin import ISIN_SHAPE
from app.services.morningstar_parsing import (
    clean_morningstar_identifiers,
    dedupe_market_results,
    dedupe_search_results,
    equity_isin_from_results,
    escape_query,
    geography_exposure_payload,
    holding_records_from_position,
    identifiers_from_search_result,
    jsonable,
    listing_sort_key,
    listings_found_message,
    market_search_payload,
    morningstar_identifiers_match,
    normalize_search_result,
    portfolio_date,
    position_metadata,
    position_pages,
    price_records_from_nav,
    profile_fields_from_payloads,
    sector_exposure_payload,
    security_id_candidate,
    to_float,
)
from app.services.morningstar_session import (
    cached_session_class,
    morningstar_session_cache_info,
    session_cache_max_age_hours,
    session_cache_path,
)
from app.services.network_env import provider_network_env
from app.services.price_validation import (
    validate_identity,
    validate_window,
)
from app.services.provider_contract import ProviderFailure
from app.services.text import (
    clean_error_message as _clean_error_message,
)
from app.services.text import (
    clean_text as _clean_string,
)


class MorningstarDataError(ProviderFailure):
    pass


_MSTARPY_MODULE: Any | None = None
_MSTARPY_IMPORT_ERROR: BaseException | None = None


@dataclass(frozen=True)
class MorningstarHoldingsPayload:
    identifier: str
    item_range: int
    fund: dict[str, Any]
    as_of: str | None
    rows: list[dict[str, Any]]
    diagnostics: dict[str, Any]
    raw_metadata: dict[str, Any]
    # Ripartizione azionario/obbligazionario/liquidita', None se Morningstar non
    # la espone per questo strumento.
    asset_allocation: dict[str, Any] | None = None
    # Settori, paesi e regioni gia' aggregati da Morningstar. Sono indipendenti
    # dal numero di holdings visibili all'utente Free (spesso solo le prime 10).
    exposures: dict[str, Any] | None = None


@dataclass(frozen=True)
class MorningstarHistoryPayload:
    identifier: str
    item_range: int
    fund: dict[str, Any]
    rows: list[dict[str, str | float | None]]
    diagnostics: dict[str, Any]
    raw_metadata: dict[str, Any]


@dataclass(frozen=True)
class MorningstarProfilePayload:
    identifier: str
    item_range: int
    fund: dict[str, Any]
    fields: dict[str, Any]
    diagnostics: dict[str, Any]
    raw_metadata: dict[str, Any]


class MorningstarDataService:
    provider_name = "morningstar"
    package_name = "mstarpy"

    @traced("morningstar")
    def search_instruments(
        self,
        query: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        cleaned = query.strip()
        if not cleaned:
            return []

        with provider_network_env():
            ms = load_mstarpy()
            session, cache_info = create_morningstar_session(ms)
            results = _run_search(session, cleaned, limit=limit)

        payload: list[dict[str, Any]] = []
        for item_range, result in enumerate(results):
            normalized = normalize_search_result(result)
            if not normalized:
                continue
            payload.append(
                market_search_payload(
                    normalized,
                    item_range=item_range,
                    cache_info=cache_info,
                    package_version=getattr(ms, "__version__", None),
                    raw_result=result,
                )
            )

        return dedupe_market_results(payload)[:limit]

    @traced("morningstar")
    def resolve_isin(
        self,
        isin: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        cleaned = isin.strip().upper()
        if not cleaned:
            return []

        with provider_network_env():
            ms = load_mstarpy()
            session, cache_info = create_morningstar_session(ms)
            # Finestra larga a prescindere dal limit richiesto: lo screener
            # ordina i listing a modo suo (e l'ordine cambia col pageSize),
            # quindi con una finestra stretta il listing di Borsa Italiana
            # puo' cadere fuori anche se esiste. Il costo e' identico: e'
            # sempre una sola chiamata.
            results = _run_search(session, cleaned, limit=max(limit, 50))

        payload: list[dict[str, Any]] = []
        for item_range, result in enumerate(results):
            normalized = normalize_search_result(result)
            if not normalized:
                continue
            if (normalized.get("isin") or "").upper() != cleaned:
                continue
            payload.append(
                market_search_payload(
                    normalized,
                    item_range=item_range,
                    cache_info=cache_info,
                    package_version=getattr(ms, "__version__", None),
                    raw_result=result,
                )
            )

        deduped = dedupe_market_results(payload)
        deduped.sort(key=listing_sort_key)
        return deduped[:limit]

    @traced("morningstar")
    def fetch_holdings(
        self,
        identifier: str,
        *,
        item_range: int = 0,
        limit: int = 10000,
        morningstar_identifiers: dict[str, Any] | None = None,
        refresh_session: bool = False,
    ) -> MorningstarHoldingsPayload:
        cleaned = identifier.strip()
        if not cleaned:
            raise MorningstarDataError(
                "Inserisci un identificativo Morningstar valido."
            )
        if item_range < 0:
            raise MorningstarDataError(
                "item_range Morningstar deve essere maggiore o uguale a 0."
            )

        with provider_network_env():
            ms = load_mstarpy()
            session, cache_info = create_morningstar_session(
                ms, refresh=refresh_session
            )
            fund, item_range, selected_search_result = _resolve_fund(
                ms,
                session,
                identifier=cleaned,
                morningstar_identifiers=morningstar_identifiers,
                fallback_item_range=item_range,
            )
            position = _fetch_position(fund)
            asset_allocation = _fetch_asset_allocation(fund)
            exposures = _fetch_portfolio_exposures(fund)

        records = holding_records_from_position(position)
        rows, diagnostics = normalize_holding_records(records, limit=limit)
        diagnostic_log.emit(
            "provider.normalized",
            level="DEBUG",
            provider="morningstar",
            count=len(records),
            rows_received=len(rows),
        )
        if not rows:
            raise MorningstarDataError(
                "Morningstar ha risposto, ma non contiene holdings normalizzabili.",
                code="empty_data",
            )

        metadata = position_metadata(position)
        pages = position_pages(position)
        diagnostics.update(
            {
                "provider": self.provider_name,
                "package": self.package_name,
                "session_cache": cache_info,
                "item_range": item_range,
                "fund_code": _clean_string(getattr(fund, "code", None)),
                "portfolio_date": portfolio_date(position),
                "portfolio_latest_date_footer": _clean_string(
                    position.get("portfolioLastestDateFooter")
                ),
                "morningstar_rows_total": len(records),
                "morningstar_equity_rows": pages["equityHoldingPage"]["rows"],
                "morningstar_bond_rows": pages["boldHoldingPage"]["rows"],
                "morningstar_other_rows": pages["otherHoldingPage"]["rows"],
                "morningstar_exposures_available": bool(exposures),
            }
        )

        return MorningstarHoldingsPayload(
            identifier=cleaned,
            item_range=item_range,
            fund={
                "code": _clean_string(getattr(fund, "code", None)),
                "name": _clean_string(getattr(fund, "name", None)),
                "isin": _clean_string(getattr(fund, "isin", None)),
                "asset_type": _clean_string(getattr(fund, "asset_type", None)),
            },
            as_of=portfolio_date(position),
            rows=rows,
            diagnostics=diagnostics,
            raw_metadata={
                "provider": self.provider_name,
                "package": self.package_name,
                "package_version": getattr(ms, "__version__", None),
                "identifier": cleaned,
                "item_range": item_range,
                "fund": {
                    "code": _clean_string(getattr(fund, "code", None)),
                    "name": _clean_string(getattr(fund, "name", None)),
                    "isin": _clean_string(getattr(fund, "isin", None)),
                    "asset_type": _clean_string(getattr(fund, "asset_type", None)),
                },
                "selected_search_result": selected_search_result,
                "position": {
                    "metadata": metadata,
                    "pages": pages,
                },
                "exposures": exposures,
                "session_cache": cache_info,
            },
            asset_allocation=asset_allocation,
            exposures=exposures,
        )

    @traced("morningstar")
    def fetch_history(
        self,
        identifier: str,
        *,
        start_date: date,
        end_date: date,
        item_range: int = 0,
        morningstar_identifiers: dict[str, Any] | None = None,
    ) -> MorningstarHistoryPayload:
        cleaned = identifier.strip()
        if not cleaned:
            raise MorningstarDataError(
                "Inserisci un identificativo Morningstar valido."
            )
        if end_date < start_date:
            raise MorningstarDataError(
                "La data finale deve essere successiva a quella iniziale."
            )

        with provider_network_env():
            ms = load_mstarpy()
            session, cache_info = create_morningstar_session(ms)
            fund, item_range, selected_search_result = _resolve_fund(
                ms,
                session,
                identifier=cleaned,
                morningstar_identifiers=morningstar_identifiers,
                fallback_item_range=item_range,
            )
            try:
                from app.services.morningstar_prices import fetch_nav

                raw_rows = fetch_nav(session, fund.code, start_date, end_date)
            except Exception as exc:
                raise MorningstarDataError(
                    f"Download NAV Morningstar fallito: {exc}"
                ) from exc

        from app.services.morningstar_prices import mark_validation_failed

        try:
            rows = price_records_from_nav(raw_rows, symbol=cleaned)
            validate_window(rows.validation, start_date, end_date)
        except Exception:
            mark_validation_failed()
            raise
        diagnostic_log.emit(
            "provider.normalized",
            level="DEBUG",
            provider="morningstar",
            count=len(raw_rows or []),
            rows_received=len(rows),
        )
        if not rows:
            mark_validation_failed("empty_data")
            raise MorningstarDataError(
                "Morningstar ha risposto, ma non contiene una serie storica NAV normalizzabile.",
                code="empty_data",
            )

        from app.services.morningstar_prices import mark_validated

        mark_validated()

        # Valuta e borsa del listing ottenuto: senza, chi valorizza non sa in che
        # valuta e' il NAV e finirebbe per trattarlo come euro.
        selected = normalize_search_result(selected_search_result or {}) or {}
        fund_payload = {
            "code": _clean_string(getattr(fund, "code", None)),
            "name": _clean_string(getattr(fund, "name", None)),
            "isin": _clean_string(getattr(fund, "isin", None)),
            "asset_type": _clean_string(getattr(fund, "asset_type", None)),
            "currency": normalize_currency(selected.get("currency")),
            "exchange": selected.get("exchange_display") or selected.get("exchange"),
        }
        validate_identity(
            rows.validation,
            {
                "security_id": fund_payload["code"],
                "isin": fund_payload["isin"],
                "currency": fund_payload["currency"],
            },
            {
                "security_id": (morningstar_identifiers or {}).get("security_id"),
                "isin": cleaned if ISIN_SHAPE.fullmatch(cleaned.upper()) else None,
            },
        )
        diagnostics = {
            "provider": self.provider_name,
            "package": self.package_name,
            "session_cache": cache_info,
            "item_range": item_range,
            "rows_total": len(raw_rows or []),
            "rows_normalized": len(rows),
            "price_field": "totalReturn when available, otherwise nav",
        }
        return MorningstarHistoryPayload(
            identifier=cleaned,
            item_range=item_range,
            fund=fund_payload,
            rows=rows,
            diagnostics=diagnostics,
            raw_metadata={
                "provider": self.provider_name,
                "package": self.package_name,
                "package_version": getattr(ms, "__version__", None),
                "identifier": cleaned,
                "item_range": item_range,
                "fund": fund_payload,
                "selected_search_result": selected_search_result,
                "session_cache": cache_info,
                "sample": jsonable((raw_rows or [])[:3]),
            },
        )

    @traced("morningstar")
    def fetch_profile(
        self,
        identifier: str,
        *,
        item_range: int = 0,
        morningstar_identifiers: dict[str, Any] | None = None,
        refresh_session: bool = False,
    ) -> MorningstarProfilePayload:
        cleaned = identifier.strip()
        if not cleaned:
            raise MorningstarDataError(
                "Inserisci un identificativo Morningstar valido."
            )
        if item_range < 0:
            raise MorningstarDataError(
                "item_range Morningstar deve essere maggiore o uguale a 0."
            )

        with provider_network_env():
            ms = load_mstarpy()
            session, cache_info = create_morningstar_session(
                ms, refresh=refresh_session
            )
            fund, item_range, selected_search_result = _resolve_fund(
                ms,
                session,
                identifier=cleaned,
                morningstar_identifiers=morningstar_identifiers,
                fallback_item_range=item_range,
            )
            raw_payloads = _fetch_profile_payloads(fund)

        fund_payload = {
            "code": _clean_string(getattr(fund, "code", None)),
            "name": _clean_string(getattr(fund, "name", None)),
            "isin": _clean_string(getattr(fund, "isin", None)),
            "asset_type": _clean_string(getattr(fund, "asset_type", None)),
        }
        fields = profile_fields_from_payloads(fund_payload, raw_payloads)
        search_identifiers = identifiers_from_search_result(selected_search_result)
        fields.update(
            {key: value for key, value in search_identifiers.items() if value}
        )
        fields["morningstar_security_id"] = fields.get(
            "morningstar_security_id"
        ) or fund_payload.get("code")
        diagnostics = {
            "provider": self.provider_name,
            "package": self.package_name,
            "session_cache": cache_info,
            "item_range": item_range,
            "profile_sources": list(raw_payloads.keys()),
            "profile_errors": {
                key: value["error"]
                for key, value in raw_payloads.items()
                if isinstance(value, dict) and value.get("error")
            },
        }
        return MorningstarProfilePayload(
            identifier=cleaned,
            item_range=item_range,
            fund=fund_payload,
            fields=fields,
            diagnostics=diagnostics,
            raw_metadata={
                "provider": self.provider_name,
                "package": self.package_name,
                "package_version": getattr(ms, "__version__", None),
                "identifier": cleaned,
                "item_range": item_range,
                "fund": fund_payload,
                "selected_search_result": selected_search_result,
                "profile": raw_payloads,
                "session_cache": cache_info,
            },
        )


@traced("morningstar")
def create_morningstar_session(
    mstarpy_module: Any,
    *,
    refresh: bool = False,
) -> tuple[requests.Session, dict[str, Any]]:
    cache_path = session_cache_path()
    max_age_hours = session_cache_max_age_hours()
    session_class = cached_session_class(mstarpy_module.MorningstarSession)
    try:
        session = session_class(
            cache_path, max_age_hours=max_age_hours, refresh=refresh
        )
    except Exception as exc:
        raise MorningstarDataError(
            f"Sessione Morningstar non inizializzabile: {_clean_error_message(exc)}"
        ) from exc
    diagnostic_log.emit(
        "session.ready",
        level="DEBUG",
        provider="morningstar",
        cache_status=session.cache_status,
    )
    return session, session.cache_info()


def load_mstarpy() -> Any:
    if _MSTARPY_MODULE is None and _MSTARPY_IMPORT_ERROR is None:
        preload_mstarpy()
    if _MSTARPY_MODULE is None:
        error = _MSTARPY_IMPORT_ERROR
        if isinstance(error, ModuleNotFoundError) and error.name == "mstarpy":
            raise MorningstarDataError(
                "mstarpy non e' installato. Installa le dipendenze del backend."
            ) from error
        raise MorningstarDataError(f"Import mstarpy fallito: {error}") from error
    return _MSTARPY_MODULE


def preload_mstarpy() -> None:
    global _MSTARPY_IMPORT_ERROR, _MSTARPY_MODULE
    if _MSTARPY_MODULE is not None:
        return
    # mstarpy registra al primo import un SIGTERM che pulisce i driver ma
    # non termina il server. Il ciclo di vita del processo appartiene a
    # Uvicorn; la libreria conserva comunque il proprio cleanup atexit.
    on_main_thread = threading.current_thread() is threading.main_thread()
    previous_sigterm = signal.getsignal(signal.SIGTERM) if on_main_thread else None
    try:
        import mstarpy as ms
    except BaseException as exc:  # noqa: BLE001 - l'import di mstarpy puo' sollevare di tutto
        diagnostic_log.emit(
            "provider.import_failed", level="ERROR", provider="morningstar", exc=exc
        )
        _MSTARPY_IMPORT_ERROR = exc
        return
    finally:
        if on_main_thread:
            signal.signal(signal.SIGTERM, previous_sigterm)
    _MSTARPY_MODULE = ms
    _MSTARPY_IMPORT_ERROR = None


@traced("morningstar")
def refresh_morningstar_session_cache() -> dict[str, Any]:
    ms = load_mstarpy()
    # Il lock di provider_network_env serializza anche questo refresh esplicito
    # con le richieste dati normali: senza, due scritture della cache di
    # sessione possono sovrapporsi.
    with provider_network_env():
        session, cache_info = create_morningstar_session(ms, refresh=True)
        session.close()
    return morningstar_session_cache_info() | {"status": cache_info.get("status")}


def _run_search(session: Any, query: str, limit: int) -> list[dict[str, Any]]:
    """Ricerca sullo screener Morningstar.

    Usa 'screener_universe' e non 'general_search': quest'ultimo e' un
    autocomplete fuzzy che ignora la query e risponde con settori e categorie.
    L'unico operatore accettato dallo screener e' '_ ~=' (match libero): filtrare
    per 'isin =' o per 'investmentType IN (...)' dentro la query azzera i
    risultati, quindi il tipo si filtra qui.
    """
    try:
        results = session.screener_universe(
            f"_ ~= '{escape_query(query)}'",
            pageSize=max(limit, 10),
        )
    except Exception as exc:
        raise MorningstarDataError(
            f"Ricerca Morningstar fallita: {_clean_error_message(exc)}"
        ) from exc

    if not isinstance(results, list):
        return []
    return dedupe_search_results(results)[:limit]


# Suffisso Yahoo -> MIC delle borse Morningstar corrispondenti. Serve a capire
# QUALE quotazione l'utente ha scelto: 'SAP' senza suffisso e' l'ADR americana
# (US80305...), 'SAP.DE' e' l'ordinaria su Xetra (DE00071...). Nessun suffisso
# significa listing USA.
_YAHOO_SUFFIX_EXCHANGES: dict[str, frozenset[str]] = {
    "": frozenset({"XNAS", "XNYS"}),
    "AS": frozenset({"XAMS"}),
    "AX": frozenset({"XASX"}),
    "BR": frozenset({"XBRU"}),
    "CO": frozenset({"XCSE"}),
    "DE": frozenset({"XETR"}),
    "DU": frozenset({"XDUS"}),
    "F": frozenset({"XFRA"}),
    "HA": frozenset({"XHAN"}),
    "HE": frozenset({"XHEL"}),
    "HK": frozenset({"XHKG"}),
    "HM": frozenset({"XHAM"}),
    "L": frozenset({"XLON"}),
    "LS": frozenset({"XLIS"}),
    "MC": frozenset({"XMAD"}),
    "MI": frozenset({"XMIL"}),
    "MU": frozenset({"XMUN"}),
    "MX": frozenset({"XMEX"}),
    "OL": frozenset({"XOSL"}),
    "PA": frozenset({"XPAR"}),
    "SG": frozenset({"XSTU"}),
    "ST": frozenset({"XSTO"}),
    "SW": frozenset({"XSWX"}),
    "T": frozenset({"XTKS"}),
    "TO": frozenset({"XTSE"}),
    "V": frozenset({"XTSX"}),
    "VI": frozenset({"XWBO"}),
}


def resolve_equity_isin(ticker: str, name: str | None = None) -> str | None:
    """ISIN di un'azione a partire dal ticker Yahoo, via screener Morningstar.

    Yahoo non espone l'ISIN nei risultati di ricerca, e l'alternativa yfinance
    (lookup Business Insider) restituisce ISIN sbagliati per i listing europei
    (ENEL.MI -> ISIN cileno). Lo screener Morningstar invece riporta l'ISIN
    corretto per ogni quotazione: si cerca il ticker base e si sceglie il
    listing della borsa indicata dal suffisso Yahoo. None su ambiguita' o
    assenza: meglio un campo vuoto di un ISIN plausibile ma sbagliato.
    """
    cleaned = _clean_string(ticker)
    if not cleaned:
        return None
    cleaned = cleaned.upper()
    base, _, suffix = cleaned.partition(".")
    if not base:
        return None

    with provider_network_env():
        ms_module = load_mstarpy()
        session, _cache_info = create_morningstar_session(ms_module)
        try:
            # pageSize largo: lo screener e' fuzzy e per i ticker piu' noti le
            # azioni arrivano dopo fondi e categorie dal nome simile.
            results = session.screener_universe(
                f"_ ~= '{escape_query(base)}'", pageSize=50
            )
        except Exception:  # noqa: BLE001 - ricerca facoltativa: senza risultati si ripiega
            return None

    if not isinstance(results, list):
        return None
    return equity_isin_from_results(
        results,
        ticker=base,
        name=name,
        exchanges=_YAHOO_SUFFIX_EXCHANGES.get(suffix),
    )


def _safe_search(session: Any, query: str, limit: int) -> list[dict[str, Any]]:
    """Ricerca tollerante, per i soli flussi che sanno proseguire senza risultati.

    Serve a '_resolve_item_range', che in mancanza di corrispondenze ricade
    sull'item_range salvato sulla scheda. Non usarla dove l'utente si aspetta di
    vedere l'esito della ricerca: mascherare un errore del provider come 'nessun
    risultato' rende invisibile un guasto totale.
    """
    try:
        return _run_search(session, query, limit)
    except MorningstarDataError as exc:
        diagnostic_log.emit(
            "provider.optional_failed",
            level="WARNING",
            provider="morningstar",
            operation="search",
            exc=exc,
        )
        return []


def _create_fund(
    mstarpy_module: Any,
    identifier: str,
    *,
    item_range: int,
    session: requests.Session,
) -> Any:
    try:
        return mstarpy_module.Funds(
            identifier,
            itemRange=item_range,
            pageSize=max(item_range + 1, 10),
            session=session,
        )
    except Exception as exc:
        # Niente consigli qui: chi chiama sa se c'era una ricerca con dei listing
        # da elencare (_resolve_fund), e un "prova un item_range diverso" secco
        # e' un indovinello, non una guida.
        raise MorningstarDataError(
            f"Creazione strumento Morningstar fallita per '{identifier}'."
        ) from exc


def _search_result_for_code(
    session: Any,
    code: str | None,
    results: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Il risultato di ricerca del listing che si e' davvero ottenuto."""
    if not code:
        return None
    for pool in (results or [], _safe_search(session, code, limit=10)):
        for result in pool:
            normalized = normalize_search_result(result)
            if (
                normalized
                and (normalized.get("security_id") or "").upper() == code.upper()
            ):
                return jsonable(result)
    return None


@traced("morningstar")
def _resolve_fund(
    mstarpy_module: Any,
    session: Any,
    *,
    identifier: str,
    morningstar_identifiers: dict[str, Any] | None,
    fallback_item_range: int,
) -> tuple[Any, int, dict[str, Any] | None]:
    """Crea il Fund del listing giusto, e verifica che sia davvero quello.

    Un ISIN non identifica un listing: la stessa ETF e' quotata piu' volte, in
    valute diverse, con securityID diversi (IE00B4L5Y983 -> 0P0000TSO8 in USD,
    0P0000N5XS in EUR). L'unico ancoraggio stabile e' il securityID, che lo
    screener risolve in un unico risultato.

    'item_range' non lo e': e' un indice nei risultati di ricerca, e il loro
    ordine dipende dal pageSize della singola chiamata, che qui e' diverso a
    ogni punto del codice. Lo stesso indice puo' quindi puntare a listing
    diversi a seconda di chi cerca, ed e' cosi' che la serie storica di un ETF
    finiva sovrascritta con quella della sua classe in un'altra valuta.

    Percio': dove esiste un securityID si cerca per securityID, e in ogni caso
    l'identita' del listing ottenuto si rilegge da 'fund.code' invece di darla
    per scontata. Resta la ricerca per ISIN, ma solo come ripiego per le schede
    che un securityID non ce l'hanno ancora.
    """
    target = clean_morningstar_identifiers(morningstar_identifiers or {})
    security_id = target.get("security_id") or security_id_candidate(identifier)

    if security_id:
        fund = _create_fund(mstarpy_module, security_id, item_range=0, session=session)
        code = _clean_string(getattr(fund, "code", None))
        if code and code.upper() == security_id.upper():
            return fund, 0, _search_result_for_code(session, code)

    item_range, search_results, selected = _resolve_item_range(
        session=session,
        identifier=identifier,
        morningstar_identifiers=morningstar_identifiers,
        fallback_item_range=fallback_item_range,
        limit=max(fallback_item_range + 1, 20),
    )

    # L'item_range e' un indice nei NOSTRI risultati di ricerca: se il risultato
    # scelto ha un securityID, si crea per securityID invece di rifare a mstarpy
    # la stessa ricerca sperando che il suo ordine interno coincida col nostro
    # (non deve: dipende dal pageSize). Cosi' l'indice che mostriamo all'utente
    # -- nel menu dei listing e nella pagina di creazione -- punta davvero al
    # listing che poi si ottiene. Il tentativo posizionale resta come ripiego
    # per i risultati senza securityID.
    fund = None
    selected_normalized = normalize_search_result(selected) if selected else None
    selected_id = (selected_normalized or {}).get("security_id")
    if selected_id:
        try:
            candidate = _create_fund(
                mstarpy_module, selected_id, item_range=0, session=session
            )
        except MorningstarDataError:
            candidate = None
        candidate_code = _clean_string(getattr(candidate, "code", None))
        if candidate_code and candidate_code.upper() == selected_id.upper():
            fund = candidate

    if fund is None:
        try:
            fund = _create_fund(
                mstarpy_module, identifier, item_range=item_range, session=session
            )
        except MorningstarDataError as exc:
            raise MorningstarDataError(
                listings_found_message(identifier, search_results)
            ) from exc
    code = _clean_string(getattr(fund, "code", None))

    expected_code = security_id or selected_id
    if expected_code and (not code or code.upper() != expected_code.upper()):
        raise MorningstarDataError(
            f"Morningstar ha restituito il listing {code or 'sconosciuto'} invece di "
            f"{expected_code} per '{identifier}'. La scheda e' ancorata a un listing "
            "preciso: aggiorna i metadati della scheda per riagganciarla.",
            code="invalid_data",
        )

    return (
        fund,
        item_range,
        _search_result_for_code(session, code, results=search_results),
    )


# L'endpoint holdings di Morningstar risponde 504 a intermittenza, anche piu'
# volte di fila, per poi servire la richiesta identica poco dopo.
_TRANSIENT_ATTEMPTS = 5
_TRANSIENT_BACKOFF_SECONDS = 3.0
_TRANSIENT_STATUS_CODES = ("500", "502", "503", "504", "429")


def _is_transient_error(exc: Exception) -> bool:
    message = str(exc)
    return any(f"Error {code}" in message for code in _TRANSIENT_STATUS_CODES)


def _with_retries(operation: Callable[[], Any], description: str) -> Any:
    """Riprova un'operazione Morningstar sui guasti temporanei del gateway."""
    last_error: Exception | None = None
    for attempt in range(_TRANSIENT_ATTEMPTS):
        try:
            return operation()
        except Exception as exc:
            if not _is_transient_error(exc):
                raise
            diagnostic_log.emit(
                "provider.retry",
                level="DEBUG",
                provider="morningstar",
                attempt=attempt + 1,
                exc=exc,
            )
            last_error = exc
            if attempt < _TRANSIENT_ATTEMPTS - 1:
                time.sleep(_TRANSIENT_BACKOFF_SECONDS * (attempt + 1))

    raise MorningstarDataError(
        f"{description}: Morningstar non risponde dopo {_TRANSIENT_ATTEMPTS} tentativi "
        f"({_clean_error_message(last_error) if last_error else 'errore sconosciuto'})."
    ) from last_error


def _fetch_position(fund: Any) -> dict[str, Any]:
    try:
        position = _with_retries(fund.position, "Download holdings Morningstar fallito")
    except MorningstarDataError:
        raise
    except Exception as exc:
        raise MorningstarDataError(
            f"Download holdings Morningstar fallito: {exc}"
        ) from exc
    if not isinstance(position, dict):
        raise MorningstarDataError(
            "Morningstar ha restituito una posizione non valida."
        )
    return position


# Morningstar espone la ripartizione con queste chiavi; azionario domestico ed
# estero vanno sommati perche' all'utente interessa la classe, non la geografia.
_ASSET_ALLOCATION_BUCKETS: dict[str, tuple[str, ...]] = {
    "equity": ("AssetAllocUSEquity", "AssetAllocNonUSEquity"),
    "bond": ("AssetAllocBond",),
    "cash": ("AssetAllocCash",),
    "other": ("AssetAllocOther",),
    "not_classified": ("AssetAllocNotClassified",),
}


def _fetch_asset_allocation(fund: Any) -> dict[str, Any] | None:
    """Ripartizione azionario/obbligazionario/liquidita' del fondo.

    Le righe delle holdings non bastano: Morningstar classifica la liquidita'
    come 'Other', quindi aggregandole si perderebbe. Ritorna None senza fallire
    se l'endpoint non risponde: l'asset allocation e' un di piu' rispetto alle
    holdings, e non deve far saltare il refresh.
    """
    try:
        payload = _with_retries(fund.allocationMap, "Asset allocation Morningstar")
    except Exception:  # noqa: BLE001 - asset allocation facoltativa
        return None
    if not isinstance(payload, dict):
        return None

    allocation_map = payload.get("allocationMap")
    if not isinstance(allocation_map, dict):
        return None

    buckets: dict[str, float] = {}
    for bucket, keys in _ASSET_ALLOCATION_BUCKETS.items():
        total = 0.0
        found = False
        for key in keys:
            entry = allocation_map.get(key)
            if not isinstance(entry, dict):
                continue
            value = to_float(entry.get("netAllocation"))
            if value is not None:
                total += value
                found = True
        if found:
            buckets[bucket] = round(total, 6)

    if not buckets or sum(buckets.values()) <= 0:
        return None

    return {
        "as_of": _clean_string(payload.get("portfolioDate")),
        "source": "morningstar",
        **buckets,
    }


def _fetch_portfolio_exposures(fund: Any) -> dict[str, Any] | None:
    """Esposizioni aggregate Morningstar, separate dalle righe holdings.

    L'utenza Free puo' ricevere solo dieci posizioni, ma questi endpoint
    restituiscono comunque la ripartizione completa del portafoglio. I due
    download sono accessori: se uno fallisce si conserva l'altro e il refresh
    holdings continua normalmente.
    """
    sector_payload = _optional_morningstar_payload(
        fund.sector, "Esposizione settoriale Morningstar"
    )
    geography_payload = _optional_morningstar_payload(
        fund.regionalSectorIncludeCountries,
        "Esposizione geografica Morningstar",
    )

    sectors, sector_as_of, sector_basis = sector_exposure_payload(sector_payload)
    countries, regions, geography_as_of, geography_basis = geography_exposure_payload(
        geography_payload
    )
    if not sectors and not countries and not regions:
        return None

    return {
        "source": "morningstar_aggregate",
        "basis": sector_basis or geography_basis,
        "sector_as_of": sector_as_of,
        "geography_as_of": geography_as_of,
        "sectors": sectors,
        "countries": countries,
        "regions": regions,
    }


def _optional_morningstar_payload(
    operation: Callable[[], Any], description: str
) -> dict[str, Any]:
    try:
        payload = _with_retries(operation, description)
    except Exception:  # noqa: BLE001 - dato facoltativo
        return {}
    return payload if isinstance(payload, dict) else {}


def _fetch_profile_payloads(fund: Any) -> dict[str, Any]:
    calls = {
        "quote": lambda: fund.quote(),
        "metadata": lambda: fund.metaData(),
        "snapshot": lambda: fund.snapshot(),
        "fee_level": lambda: fund.feeLevel(),
        "fee_mifid": lambda: fund.feeMifid("EUR"),
        "investment_fee": lambda: fund.investmentFee(),
        "historical_expenses": lambda: fund.historicalExpenses(),
        "investment_strategy": lambda: fund.investmentStrategy(),
        "parent_summary": lambda: fund.parentSummary(),
        "distribution_latest": lambda: fund.distribution("latest"),
    }
    payloads: dict[str, Any] = {}
    for name, callback in calls.items():
        try:
            payloads[name] = jsonable(callback())
        except Exception as exc:  # noqa: BLE001 - chiamata facoltativa: registrata e saltata
            diagnostic_log.emit(
                "provider.optional_failed",
                level="WARNING",
                provider="morningstar",
                operation=name,
                exc=exc,
            )
            payloads[name] = {"error": _clean_error_message(exc)}
    return payloads


def _resolve_item_range(
    *,
    session: Any,
    identifier: str,
    morningstar_identifiers: dict[str, Any] | None,
    fallback_item_range: int,
    limit: int,
) -> tuple[int, list[dict[str, Any]], dict[str, Any] | None]:
    search_results = _safe_search(session, identifier, limit=max(limit, 10))
    target = clean_morningstar_identifiers(morningstar_identifiers or {})
    if target:
        for index, result in enumerate(search_results):
            normalized = normalize_search_result(result)
            if normalized and morningstar_identifiers_match(normalized, target):
                return index, search_results, jsonable(result)

    selected = (
        jsonable(search_results[fallback_item_range])
        if 0 <= fallback_item_range < len(search_results)
        else None
    )
    return fallback_item_range, search_results, selected
