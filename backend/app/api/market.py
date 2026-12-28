"""HTTP endpoints for market."""

import json
from collections.abc import Iterator
from datetime import date

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse

from app.api.deps import get_current_user, require_admin, require_can_delete
from app.db.automation import latest_quotes_at
from app.db.cache import get_earliest_price_date, get_price_coverage
from app.db.instrument_cards import get_instrument_card
from app.db.transactions import get_earliest_trade_date
from app.schemas.auth import UserPublic
from app.schemas.comparison import HoldingsCompareRequest, HoldingsComparison
from app.schemas.fx import (
    FxRate,
    FxRatesResponse,
    FxRefreshRequest,
    FxRefreshResponse,
    FxRefreshResult,
)
from app.schemas.market import (
    AnalysisRequest,
    AnalysisResponse,
    CoverageProviderLiteral,
    DownloadActivityResponse,
    MaxStartRequest,
    MaxStartResponse,
    PresenceResponse,
    PriceCoverageResponse,
    ProviderLiteral,
    RunningDownloadItem,
    SearchResponse,
)
from app.schemas.refresh import RefreshRequest
from app.schemas.watchlist import Watchlist, WatchlistListResponse, WatchlistSaveRequest
from app.services import fx, refresh_orchestrator
from app.services.automation import automation, utcnow
from app.services.download_activity import download_activity
from app.services.holdings_comparison import HoldingsComparisonService
from app.services.market_data import AnalysisService
from app.services.morningstar import refresh_morningstar_session_cache
from app.services.morningstar_session import morningstar_session_cache_info
from app.services.presence import presence
from app.services.price_symbols import canonical_symbol
from app.services.return_series import ALL_HISTORY_START, total_return_route
from app.services.watchlists import WatchlistService
from app.version import APP_VERSION

router = APIRouter(dependencies=[Depends(get_current_user)])
analysis_service = AnalysisService()
watchlist_service = WatchlistService()
holdings_comparison_service = HoldingsComparisonService()


@router.post("/presence", response_model=PresenceResponse)
def presence_heartbeat() -> PresenceResponse:
    """Battito della pagina visibile: i prezzi correnti si leggono solo con qualcuno."""
    if presence.touch(utcnow()):
        automation.wake()
    return PresenceResponse(quotes_version=latest_quotes_at(), app_version=APP_VERSION)


@router.get("/activity", response_model=DownloadActivityResponse)
def download_activity_endpoint() -> DownloadActivityResponse:
    """I download in corso: le schede sono condivise, li vede chiunque sia entrato."""
    snapshot = download_activity.snapshot()
    names: dict[str, str] = {}
    running: list[RunningDownloadItem] = []
    for entry in snapshot["running"]:
        label = entry.label
        if label is None and entry.card_id:
            if entry.card_id not in names:
                card = get_instrument_card(entry.card_id)
                names[entry.card_id] = str((card or {}).get("name") or "scheda")
            label = names[entry.card_id]
        running.append(
            RunningDownloadItem(
                activity=entry.activity,
                card_id=entry.card_id,
                label=label or entry.activity,
                source=entry.source,
                started_at=entry.started_at.isoformat(),
            )
        )
    return DownloadActivityResponse(
        busy=snapshot["busy"],
        running=running,
        total=snapshot["total"],
        done=snapshot["done"],
        pending=snapshot["pending"],
    )


@router.get("/instruments/search", response_model=SearchResponse)
def search_instruments(
    q: str = Query(min_length=2, max_length=120),
    provider: ProviderLiteral = Query(default="yahoo"),
    limit: int = Query(default=8, ge=1, le=20),
) -> SearchResponse:
    results = analysis_service.search_instruments(provider, q, limit=limit)
    return SearchResponse(provider=provider, query=q, results=results)


@router.get("/watchlists", response_model=WatchlistListResponse)
def list_watchlists_endpoint(
    user: UserPublic = Depends(get_current_user),
) -> WatchlistListResponse:
    return watchlist_service.list(user.id)


@router.post("/watchlists", response_model=Watchlist)
def save_watchlist_endpoint(
    payload: WatchlistSaveRequest,
    user: UserPublic = Depends(get_current_user),
) -> Watchlist:
    return watchlist_service.save(user.id, payload)


@router.delete("/watchlists/{watchlist_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_watchlist_endpoint(
    watchlist_id: str,
    user: UserPublic = Depends(require_can_delete),
) -> Response:
    watchlist_service.delete(user.id, watchlist_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/instruments/max-start", response_model=MaxStartResponse)
def resolve_max_start(
    payload: MaxStartRequest,
    user: UserPublic = Depends(get_current_user),
) -> MaxStartResponse:
    return analysis_service.resolve_max_start(payload, user_id=user.id)


@router.post("/instruments/holdings/compare", response_model=HoldingsComparison)
def compare_holdings_endpoint(
    payload: HoldingsCompareRequest,
    user: UserPublic = Depends(get_current_user),
) -> HoldingsComparison:
    return holdings_comparison_service.compare(payload.card_ids)


@router.post("/refresh")
def refresh_endpoint(
    payload: RefreshRequest,
    user: UserPublic = Depends(get_current_user),
) -> StreamingResponse:
    """Aggiorna cio' che lo scope descrive, raccontandolo mentre lo fa.

    NDJSON e non SSE: un oggetto JSON per riga, che si legge con `fetch` e uno
    split sui newline. SSE avrebbe portato un formato di trasporto in piu' da
    conoscere per ottenere la stessa cosa -- qui non serve ne' la riconnessione
    automatica ne' il multiplexing degli eventi, serve vedere a che punto si e'.

    Perche' in streaming e non una risposta sola: un portafoglio da dodici ETF
    puo' richiedere minuti, e un'attesa muta di quella durata e'
    indistinguibile da una app bloccata.

    Non ha response_model perche' il corpo non e' un oggetto: e' una sequenza.
    Le righe le descrive app.schemas.refresh, e l'ultima ('done') contiene
    l'esito completo per chi preferisce leggere solo quella.
    """

    def lines() -> Iterator[str]:
        for event in refresh_orchestrator.refresh(
            payload.scope,
            user_id=user.id,
            targets=frozenset(payload.targets),
            force=payload.force,
        ):
            yield json.dumps(event, ensure_ascii=False, default=str) + "\n"

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        # Un proxy che accumula la risposta per bufferizzarla annullerebbe
        # l'unico motivo per cui questo endpoint trasmette invece di rispondere.
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/instruments/prices/coverage", response_model=PriceCoverageResponse)
def price_coverage(
    symbol: str = Query(min_length=1, max_length=80),
    provider: CoverageProviderLiteral = Query(default="yahoo"),
    card_id: str | None = Query(default=None, max_length=80),
) -> PriceCoverageResponse:
    # Con la scheda la copertura e' quella della fonte che l'analisi usera'
    # (return_series), e 'provider' dice quale: puo' essere Yahoo per un ETF.
    card = get_instrument_card(card_id) if card_id else None
    if card is not None:
        chosen = total_return_route(
            str(card["id"]), card, ALL_HISTORY_START, date.today()
        )
        if chosen is not None:
            return PriceCoverageResponse(
                provider=chosen.provider,
                symbol=symbol,
                **get_price_coverage(chosen.provider, chosen.symbol),
            )
    return PriceCoverageResponse(
        provider=provider,
        symbol=symbol,
        # La copertura si legge sotto la chiave della cache (per Morningstar il
        # securityID), ma si risponde col simbolo che il chiamante ha chiesto.
        **get_price_coverage(provider, canonical_symbol(provider, symbol)),
    )


@router.post("/analysis/compare", response_model=AnalysisResponse)
def compare_analysis(
    payload: AnalysisRequest,
    user: UserPublic = Depends(get_current_user),
) -> AnalysisResponse:
    return analysis_service.build_analysis(payload, user_id=user.id)


@router.get("/fx/rates")
def fx_rates(user: UserPublic = Depends(get_current_user)) -> FxRatesResponse:
    currencies = fx.currencies_in_use(user.id)
    results = [FxRate(**row) for row in fx.list_rates(currencies)]
    return FxRatesResponse(
        base_currency=fx.BASE_CURRENCY,
        results=results,
        missing=[row.currency for row in results if row.rate is None],
    )


@router.post("/fx/rates/refresh")
def fx_rates_refresh(
    payload: FxRefreshRequest,
    user: UserPublic = Depends(get_current_user),
) -> FxRefreshResponse:
    currencies = payload.currencies or fx.currencies_in_use(user.id)
    # Lo storico dei cambi deve coprire tutto cio' che l'app converte in euro:
    # le operazioni (curva del valore dei portafogli reali) E la cache prezzi
    # (serie composite dei modelli nell'analisi, che risalgono ben piu' indietro
    # della prima operazione). Si parte quindi dalla piu' vecchia delle due date.
    # Il download e' incrementale: dalla seconda volta costa solo la coda.
    candidates = [
        value
        for value in (get_earliest_trade_date(user.id), get_earliest_price_date())
        if value
    ]
    start = date.fromisoformat(min(candidates)) if candidates else None
    results = fx.refresh_rates(currencies, start_date=start)
    return FxRefreshResponse(
        base_currency=fx.BASE_CURRENCY,
        results=[FxRefreshResult(**row) for row in results],
    )


@router.get("/morningstar/session")
def morningstar_session_status() -> dict[str, object]:
    return morningstar_session_cache_info()


@router.post("/morningstar/session/refresh", dependencies=[Depends(require_admin)])
def morningstar_session_refresh() -> dict[str, object]:
    # Apre Chrome visibile sulla macchina che esegue il backend: e' il flusso
    # previsto per rinnovare i cookie Morningstar (mstarpy non funziona headless).
    return refresh_morningstar_session_cache()
