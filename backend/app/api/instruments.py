"""HTTP endpoints for instruments."""

from datetime import date

from fastapi import APIRouter, Depends, Header, Query, Response, status
from fastapi.responses import JSONResponse

from app.api.deps import get_current_user, require_admin
from app.db.instrument_cards import list_instrument_cards, require_instrument_card
from app.schemas.auth import UserPublic
from app.schemas.instrument_card import (
    EquityIsinResponse,
    ExposureOverrideRequest,
    HoldingRefreshRequest,
    HoldingSnapshot,
    HoldingSnapshotListResponse,
    InstrumentCardConflictCheckRequest,
    InstrumentCardConflictCheckResponse,
    InstrumentCardCreateRequest,
    InstrumentCardDetail,
    InstrumentCardListResponse,
    InstrumentCardOverviewItem,
    InstrumentCardOverviewResponse,
    InstrumentCardPreviewRequest,
    InstrumentCardPreviewResponse,
    InstrumentCardStatus,
    InstrumentCardUpdateRequest,
    InstrumentSearchResponse,
    InstrumentType,
    ListingReplacementPreviewRequest,
    ListingReplacementRequest,
    ManualPriceRequest,
    ManualPriceResponse,
    PriceExclusionRequest,
    PriceExclusionResponse,
    PriceSeriesResponse,
)
from app.schemas.market import (
    PriceRefreshResponse,
    QuoteResult,
)
from app.schemas.trade_timing import TradeTimingResponse
from app.services import exposure as exposure_service
from app.services.holding_snapshots import HoldingSnapshotService
from app.services.instrument_cards import InstrumentCardService
from app.services.instrument_search import InstrumentSearchService
from app.services.morningstar import (
    resolve_equity_isin,
)
from app.services.trade_timing import TradeTimingService

router = APIRouter(dependencies=[Depends(get_current_user)])
instrument_search_service = InstrumentSearchService()
instrument_card_service = InstrumentCardService()
holding_snapshot_service = HoldingSnapshotService()
trade_timing_service = TradeTimingService()


@router.get("/instruments/equity-isin", response_model=EquityIsinResponse)
def equity_isin(
    ticker: str = Query(min_length=1, max_length=40),
    name: str | None = Query(default=None, max_length=200),
) -> EquityIsinResponse:
    """ISIN di un'azione dal ticker Yahoo, risolto via screener Morningstar."""
    return EquityIsinResponse(ticker=ticker, isin=resolve_equity_isin(ticker, name))


@router.get("/cards/search", response_model=InstrumentSearchResponse)
def search_instrument_cards(
    q: str = Query(min_length=2, max_length=160),
    limit: int = Query(default=10, ge=1, le=20),
) -> InstrumentSearchResponse:
    return instrument_search_service.search(q, limit=limit)


@router.post(
    "/cards/preview",
    dependencies=[Depends(require_admin)],
    response_model=InstrumentCardPreviewResponse,
)
def preview_instrument_card(
    payload: InstrumentCardPreviewRequest,
) -> InstrumentCardPreviewResponse:
    return instrument_card_service.preview(payload)


@router.post(
    "/cards/conflict-check",
    dependencies=[Depends(require_admin)],
    response_model=InstrumentCardConflictCheckResponse,
)
def check_instrument_card_conflict(
    payload: InstrumentCardConflictCheckRequest,
) -> InstrumentCardConflictCheckResponse:
    return instrument_card_service.check_conflict(payload)


@router.post(
    "/cards", dependencies=[Depends(require_admin)], response_model=InstrumentCardDetail
)
def create_instrument_card(
    payload: InstrumentCardCreateRequest,
) -> InstrumentCardDetail:
    return instrument_card_service.create(payload)


@router.get("/cards", response_model=InstrumentCardListResponse)
def list_instrument_cards_endpoint(
    query: str | None = Query(default=None, max_length=160),
    issuer: str | None = Query(default=None, max_length=120),
    status: InstrumentCardStatus | None = Query(default=None),
    instrument_type: InstrumentType | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: UserPublic = Depends(get_current_user),
) -> InstrumentCardListResponse:
    result = instrument_card_service.list_cards(
        query=query,
        issuer=issuer,
        status=status,
        instrument_type=instrument_type,
        limit=limit,
        offset=offset,
    )
    from app.services.card_usage import inventory, public_usage

    index = inventory()
    for item in result.results:
        item.usage = public_usage(item.id, user.id, index)
    return result


@router.get("/cards/overview", response_model=InstrumentCardOverviewResponse)
def instrument_cards_overview_endpoint(
    user: UserPublic = Depends(get_current_user),
) -> InstrumentCardOverviewResponse:
    """Tutte le schede, archiviate comprese, con prezzo, un anno e le cose da
    controllare: l'elenco filtra e raggruppa nel browser, senza paginare."""
    from app.services.card_market import list_market
    from app.services.card_usage import inventory, public_usage

    rows, _ = list_instrument_cards(limit=100_000, offset=0)
    market = list_market(rows)
    index = inventory()
    results = [
        InstrumentCardOverviewItem(
            **row,
            usage=public_usage(row["id"], user.id, index),
            market=market[row["id"]],
        )
        for row in rows
    ]
    dates = [
        (item.market["price_date"], item.market.get("quoted_at") or "")
        for item in results
        if item.status != "archived" and item.market.get("price_date")
    ]
    latest = max(dates, default=None)
    return InstrumentCardOverviewResponse(
        results=results,
        prices_date=latest[0] if latest else None,
        prices_time=latest[1] or None if latest else None,
    )


@router.get("/cards/{card_id}/market")
def instrument_card_market_endpoint(
    card_id: str, user: UserPublic = Depends(get_current_user)
) -> dict:
    """Quotazione, rendimenti, rischio e cose da controllare per la Panoramica;
    per un'obbligazione anche rendimento a scadenza, rateo e cedole."""
    from app.services.card_market import bond_market, card_market, newest_price_date

    card = require_instrument_card(card_id)
    result = card_market(card, newest_price_date())
    if card.get("instrument_type") == "bond":
        result["bond"] = bond_market(card, result.get("price"), user.id)
    return result


@router.get("/cards/{card_id}/position")
def instrument_card_position_endpoint(
    card_id: str, user: UserPublic = Depends(get_current_user)
) -> dict:
    """La tua posizione nello strumento, sommata sui tuoi portafogli reali."""
    from app.services.card_position import card_position

    require_instrument_card(card_id)
    return card_position(user.id, card_id)


@router.get("/cards/{card_id}", response_model=InstrumentCardDetail)
def get_instrument_card_endpoint(
    card_id: str, user: UserPublic = Depends(get_current_user)
) -> InstrumentCardDetail:
    from app.services.card_usage import public_usage

    result = instrument_card_service.get(card_id)
    result.usage = public_usage(card_id, user.id)
    return result


@router.get("/cards/{card_id}/usage")
def card_usage_endpoint(card_id: str, user: UserPublic = Depends(get_current_user)):
    from app.services.card_usage import public_usage

    return public_usage(card_id, user.id)


@router.post("/cards/{card_id}/deletion-preview")
def card_deletion_preview(card_id: str, user: UserPublic = Depends(require_admin)):
    from app.services.card_lifecycle import deletion_preview

    return deletion_preview(user.id, card_id)


@router.post("/cards/{card_id}/replacement-preview")
def card_replacement_preview(
    card_id: str,
    payload: ListingReplacementPreviewRequest,
    user: UserPublic = Depends(get_current_user),
):
    from app.services.card_lifecycle import replacement_preview

    return replacement_preview(user.id, card_id, payload.target_id)


@router.post("/cards/{card_id}/replacement")
def card_replacement(
    card_id: str,
    payload: ListingReplacementRequest,
    idempotency_key: str = Header(
        alias="Idempotency-Key", min_length=1, max_length=200
    ),
    revision: int | None = Header(default=None, alias="X-History-Revision"),
    user: UserPublic = Depends(get_current_user),
):
    from app.services.card_lifecycle import replace

    result = replace(
        user.id,
        card_id,
        payload.preview_token,
        idempotency_key,
        revision,
    )
    return JSONResponse(result.response, status_code=result.status_code)


@router.post(
    "/cards/{card_id}/metadata/refresh",
    dependencies=[Depends(require_admin)],
    response_model=InstrumentCardDetail,
)
def refresh_instrument_card_metadata_endpoint(
    card_id: str, user: UserPublic = Depends(require_admin)
) -> InstrumentCardDetail:
    return instrument_card_service.refresh_metadata(card_id, updated_by=user.id)


@router.post("/cards/{card_id}/prices/refresh", response_model=PriceRefreshResponse)
def refresh_instrument_card_prices_endpoint(
    card_id: str,
    force: bool = Query(default=False),
) -> PriceRefreshResponse:
    return instrument_card_service.refresh_prices(card_id, force=force)


@router.get("/cards/{card_id}/quote", response_model=QuoteResult)
def instrument_card_quote_endpoint(card_id: str) -> QuoteResult:
    return instrument_card_service.quote(card_id)


@router.get("/cards/{card_id}/trade-history", response_model=TradeTimingResponse)
def card_trade_history_endpoint(
    card_id: str,
    # Senza portfolio_id il grafico aggrega gli acquisti fatti sulla stessa scheda
    # in tutti i portafogli dell'utente; con, si restringe a uno solo.
    portfolio_id: str | None = None,
    start: date | None = None,
    end: date | None = None,
    # La stessa storia convertita in euro: la distanza fra le due viste e' il cambio.
    in_eur: bool = False,
    # "Max": tutta la serie in cache, invece della finestra predefinita (dalla
    # prima operazione, o gli ultimi tre anni) che vale quando manca start.
    all_history: bool = False,
    user: UserPublic = Depends(get_current_user),
) -> TradeTimingResponse:
    return trade_timing_service.build(
        user.id,
        card_id,
        portfolio_id,
        start,
        end,
        in_eur=in_eur,
        all_history=all_history,
    )


@router.post(
    "/cards/{card_id}/prices/manual",
    dependencies=[Depends(require_admin)],
    response_model=ManualPriceResponse,
)
def add_manual_price_endpoint(
    card_id: str, payload: ManualPriceRequest
) -> ManualPriceResponse:
    return instrument_card_service.add_manual_price(card_id, payload)


@router.get("/cards/{card_id}/prices/series", response_model=PriceSeriesResponse)
def card_price_series_endpoint(
    card_id: str, provider: str | None = None
) -> PriceSeriesResponse:
    return instrument_card_service.get_price_series(card_id, provider)


@router.get("/cards/{card_id}/prices/sources")
def card_price_sources_endpoint(card_id: str) -> dict:
    """Le fonti dei prezzi della scheda nell'ordine di lettura, con quella in uso."""
    from app.services.card_prices import price_sources

    return price_sources(require_instrument_card(card_id))


@router.delete(
    "/cards/{card_id}/prices/manual/{trade_date}",
    dependencies=[Depends(require_admin)],
    status_code=204,
)
def delete_manual_price_endpoint(card_id: str, trade_date: date) -> None:
    from app.services.card_prices import delete_manual_price

    require_instrument_card(card_id)
    delete_manual_price(card_id, trade_date)


@router.post(
    "/cards/{card_id}/prices/exclusions",
    dependencies=[Depends(require_admin)],
    response_model=PriceExclusionResponse,
)
def add_price_exclusion_endpoint(
    card_id: str,
    payload: PriceExclusionRequest,
    user: UserPublic = Depends(require_admin),
) -> PriceExclusionResponse:
    return instrument_card_service.exclude_price(
        card_id, payload, created_by=user.username
    )


@router.delete(
    "/cards/{card_id}/prices/exclusions/{provider}/{trade_date}",
    dependencies=[Depends(require_admin)],
    response_model=PriceExclusionResponse,
)
def remove_price_exclusion_endpoint(
    card_id: str,
    provider: str,
    trade_date: str,
    user: UserPublic = Depends(get_current_user),
) -> PriceExclusionResponse:
    return instrument_card_service.restore_price(card_id, provider, trade_date)


@router.patch(
    "/cards/{card_id}",
    dependencies=[Depends(require_admin)],
    response_model=InstrumentCardDetail,
)
def update_instrument_card_endpoint(
    card_id: str,
    payload: InstrumentCardUpdateRequest,
    user: UserPublic = Depends(require_admin),
) -> InstrumentCardDetail:
    return instrument_card_service.update(card_id, payload, updated_by=user.id)


@router.put(
    "/cards/{card_id}/exposure",
    dependencies=[Depends(require_admin)],
    response_model=InstrumentCardDetail,
)
def save_exposure_override_endpoint(
    card_id: str,
    payload: ExposureOverrideRequest,
    user: UserPublic = Depends(require_admin),
) -> InstrumentCardDetail:
    shares = payload.model_dump(exclude={"notes"})
    exposure_service.save_override(card_id, shares, payload.notes, user.id)
    return instrument_card_service.get(card_id)


@router.delete(
    "/cards/{card_id}/exposure",
    dependencies=[Depends(require_admin)],
    response_model=InstrumentCardDetail,
)
def clear_exposure_override_endpoint(
    card_id: str, user: UserPublic = Depends(require_admin)
) -> InstrumentCardDetail:
    exposure_service.clear_override(card_id)
    return instrument_card_service.get(card_id)


@router.delete(
    "/cards/{card_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
def delete_instrument_card_endpoint(
    card_id: str,
    preview_token: str | None = Header(default=None, alias="X-Card-Preview-Token"),
    user: UserPublic = Depends(require_admin),
) -> Response:
    from app.services.card_lifecycle import delete

    delete(user.id, card_id, preview_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/cards/{card_id}/holdings/refresh",
    dependencies=[Depends(require_admin)],
    response_model=HoldingSnapshot,
)
def refresh_holdings_endpoint(
    card_id: str,
    payload: HoldingRefreshRequest,
) -> HoldingSnapshot:
    return holding_snapshot_service.refresh(card_id, payload)


@router.get(
    "/cards/{card_id}/holdings/snapshots",
    response_model=HoldingSnapshotListResponse,
)
def list_holding_snapshots_endpoint(card_id: str) -> HoldingSnapshotListResponse:
    return holding_snapshot_service.list(card_id)


@router.get(
    "/cards/{card_id}/holdings/snapshots/{snapshot_id}",
    response_model=HoldingSnapshot,
)
def get_holding_snapshot_endpoint(card_id: str, snapshot_id: str) -> HoldingSnapshot:
    return holding_snapshot_service.get(card_id, snapshot_id)


@router.post(
    "/cards/{card_id}/holdings/snapshots/{snapshot_id}/select",
    dependencies=[Depends(require_admin)],
    response_model=HoldingSnapshot,
)
def select_holding_snapshot_endpoint(card_id: str, snapshot_id: str) -> HoldingSnapshot:
    return holding_snapshot_service.select(card_id, snapshot_id)
