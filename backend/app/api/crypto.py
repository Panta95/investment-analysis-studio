"""HTTP della sezione Cripto: tutto dietro require_crypto.

Chi non ha le cripto abilitate riceve 403 da ogni rotta. Le modifiche
all'anagrafica condivisa (serie in uso, marcature, prezzi da CSV) chiedono in
piu' l'amministratore; la cancellazione di una venue il permesso di cancellare.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.api.deps import (
    ensure_browser_session,
    get_session_user,
    require_admin,
    require_browser_session,
    require_can_delete,
    require_crypto,
)
from app.api.response_headers import attachment_headers
from app.schemas.auth import UserPublic
from app.schemas.crypto import (
    AddressCreate,
    AddressUpdate,
    AliasInput,
    AssetCreate,
    AssetUpdate,
    BalancesUpdate,
    CompoundInput,
    ContainerChange,
    ExchangeKey,
    ExplainInput,
    ImportAsset,
    ImportChoices,
    ImportUpload,
    OperationInput,
    PriceCsvRequest,
    PriceRefreshRequest,
    ReadRequest,
    ReopenInput,
    TaxImpactInput,
    TokenIgnore,
    TokenKey,
    TokenLink,
    VenueCreate,
    VenueUpdate,
)
from app.services.crypto import assets as crypto_assets
from app.services.crypto import balances as crypto_balances
from app.services.crypto import (
    exchanges,
    operations,
    provider_check,
    reconcile,
    registry_export,
    registry_import,
    valuation,
    wallets,
)
from app.services.crypto import history as crypto_history
from app.services.crypto import prices as crypto_prices
from app.services.crypto import tax as crypto_tax
from app.services.crypto import venues as crypto_venues
from app.services.errors import NotFoundError

router = APIRouter(prefix="/crypto", dependencies=[Depends(require_crypto)])


@router.get("/overview")
def overview(user: UserPublic = Depends(require_crypto)) -> dict[str, Any]:
    return valuation.compute(user.id)


@router.get("/history")
def history(
    start: date | None = None,
    end: date | None = None,
    source: Literal["snapshots", "registry"] = "snapshots",
    user: UserPublic = Depends(require_crypto),
) -> dict[str, Any]:
    """L'andamento dalle fotografie (dal primo giorno letto) o dal registro."""
    if source == "registry":
        return crypto_history.build_from_registry(user.id, start, end)
    return {**crypto_history.build(user.id, start, end), "source": "snapshots"}


# ------------------------------------------------------------------ asset


@router.get("/assets")
def list_assets() -> dict[str, Any]:
    results = crypto_assets.list_described()
    return {"results": results, "total": len(results)}


@router.get("/assets/search")
def search_assets(q: str = "") -> dict[str, Any]:
    return crypto_assets.search(q)


@router.post("/assets")
def add_asset(
    payload: AssetCreate, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    outcome = crypto_assets.add(
        user.id, coingecko_id=payload.coingecko_id, fiat_currency=payload.fiat_currency
    )
    return {**outcome, "asset": crypto_assets.describe(outcome["asset"])}


@router.get("/assets/{asset_id}")
def asset_detail(asset_id: str) -> dict[str, Any]:
    return crypto_assets.describe(crypto_assets.require(asset_id), detail=True)


@router.patch("/assets/{asset_id}", dependencies=[Depends(require_admin)])
def update_asset(asset_id: str, payload: AssetUpdate) -> dict[str, Any]:
    changes = payload.model_dump(exclude_unset=True)
    return crypto_assets.describe(crypto_assets.update(asset_id, changes))


@router.delete(
    "/assets/{asset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
def delete_asset(asset_id: str) -> Response:
    crypto_assets.delete(asset_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/assets/{asset_id}/review", dependencies=[Depends(require_admin)])
def review_asset(asset_id: str) -> dict[str, Any]:
    return crypto_assets.describe(crypto_assets.review(asset_id))


@router.post("/assets/{asset_id}/prices/csv", dependencies=[Depends(require_admin)])
def import_prices_csv(asset_id: str, payload: PriceCsvRequest) -> dict[str, Any]:
    return crypto_prices.import_csv(asset_id, payload.content, apply=payload.apply)


@router.get("/assets/{asset_id}/logo")
def asset_logo(asset_id: str) -> Response:
    from app.db.crypto import get_logo

    logo = get_logo(asset_id)
    if logo is None:
        raise NotFoundError("Logo non disponibile.")
    content_type, data = logo
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.post("/prices/refresh")
def refresh_prices(payload: PriceRefreshRequest) -> dict[str, Any]:
    return crypto_prices.refresh(
        payload.asset_ids, full=payload.full, force=payload.force
    )


# ------------------------------------------------------------------ venue


@router.get("/venues")
def list_venues(user: UserPublic = Depends(require_crypto)) -> dict[str, Any]:
    computed = valuation.compute(user.id)
    return {
        "results": computed["venues"],
        "total": len(computed["venues"]),
        "custody": computed["custody"],
        "usd_rate": computed["usd_rate"],
    }


@router.post("/venues")
def create_venue(
    payload: VenueCreate, request: Request, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    if payload.kind == "exchange" or payload.credentials is not None:
        ensure_browser_session(request)
    return crypto_venues.create(user.id, payload.model_dump())


@router.patch("/venues/{venue_id}")
def update_venue(
    venue_id: str, payload: VenueUpdate, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return crypto_venues.update(
        user.id, venue_id, payload.model_dump(exclude_unset=True)
    )


@router.delete("/venues/{venue_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_venue(
    venue_id: str,
    user: UserPublic = Depends(require_crypto),
    _: UserPublic = Depends(require_can_delete),
) -> Response:
    crypto_venues.delete(user.id, venue_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/venues/{venue_id}/containers")
def set_container_from(
    venue_id: str, payload: ContainerChange, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    """Il contenitore della dichiarazione dal 1° gennaio di un anno."""
    crypto_venues.set_container_from(
        user.id, venue_id, payload.from_year, payload.container
    )
    return _venue_view(user.id, venue_id)


@router.delete("/venues/{venue_id}/containers/{from_year}")
def remove_container_from(
    venue_id: str, from_year: int, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    crypto_venues.remove_container_from(user.id, venue_id, from_year)
    return _venue_view(user.id, venue_id)


@router.put("/venues/{venue_id}/balances")
def set_balances(
    venue_id: str, payload: BalancesUpdate, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    crypto_venues.set_balances(
        user.id, venue_id, [row.model_dump() for row in payload.balances]
    )
    return _venue_view(user.id, venue_id)


@router.put(
    "/venues/{venue_id}/credentials", dependencies=[Depends(require_browser_session)]
)
def replace_key(
    venue_id: str, payload: ExchangeKey, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    """Una chiave nuova per un exchange: si controlla come la prima."""
    exchanges.replace_key(user.id, venue_id, payload.model_dump())
    return _venue_view(user.id, venue_id)


def _venue_view(user_id: str, venue_id: str) -> dict[str, Any]:
    venue = next(
        (v for v in valuation.compute(user_id)["venues"] if v["id"] == venue_id), None
    )
    if venue is None:  # pragma: no cover - difesa
        raise NotFoundError("Venue non trovata.")
    return venue


# ------------------------------------------------------------------ wallet


@router.post("/venues/{venue_id}/addresses")
def add_address(
    venue_id: str, payload: AddressCreate, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    venue = crypto_venues.require(user.id, venue_id)
    return wallets.describe(wallets.add_address(user.id, venue, payload.model_dump()))


@router.post("/venues/{venue_id}/link")
def link_address(
    venue_id: str, payload: AddressCreate, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    """Collega un indirizzo a una venue manuale: la venue diventa un wallet."""
    venue = crypto_venues.require(user.id, venue_id)
    return wallets.describe(wallets.link_venue(user.id, venue, payload.model_dump()))


@router.get("/cosmos/siblings")
def cosmos_siblings(
    address: str = Query(min_length=8, max_length=120),
    user: UserPublic = Depends(require_crypto),
) -> dict[str, Any]:
    """Lo stesso indirizzo sulle altre catene Cosmos, con la venue da proporre."""
    return wallets.cosmos_siblings(user.id, address)


@router.patch("/addresses/{address_id}")
def update_address(
    address_id: str, payload: AddressUpdate, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    changes = payload.model_dump(exclude_unset=True)
    return wallets.describe(wallets.update_address(user.id, address_id, changes))


@router.delete("/addresses/{address_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_address(
    address_id: str,
    user: UserPublic = Depends(require_crypto),
    _: UserPublic = Depends(require_can_delete),
) -> Response:
    wallets.delete_address(user.id, address_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/balances/read")
def read_balances(
    payload: ReadRequest, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return crypto_balances.read(user.id, payload.venue_id)


# ------------------------------------------------------------------ verifiche


@router.get("/checks")
def checks(user: UserPublic = Depends(require_crypto)) -> dict[str, Any]:
    return crypto_balances.checks(user.id)


@router.post("/tokens/ignore", status_code=status.HTTP_204_NO_CONTENT)
def ignore_token(
    payload: TokenIgnore, user: UserPublic = Depends(require_crypto)
) -> Response:
    crypto_balances.set_ignored(
        user.id, payload.network, payload.contract, payload.ignored
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/tokens/recognize")
def recognize_token(
    payload: TokenKey, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    outcome = crypto_balances.recognize(user.id, payload.network, payload.contract)
    return {**outcome, "asset": crypto_assets.describe(outcome["asset"])}


@router.post("/aliases", status_code=status.HTTP_204_NO_CONTENT)
def set_alias(
    payload: AliasInput,
    user: UserPublic = Depends(require_crypto),
    session: UserPublic = Depends(get_session_user),
) -> Response:
    exchanges.set_alias(
        user.id,
        payload.source,
        payload.ticker,
        payload.asset_id,
        admin=session.role == "admin",
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/tokens/link", dependencies=[Depends(require_admin)])
def link_token(payload: TokenLink) -> dict[str, Any]:
    return crypto_balances.link(payload.network, payload.contract, payload.asset_id)


@router.post("/providers/check", dependencies=[Depends(require_admin)])
def check_providers() -> dict[str, Any]:
    return provider_check.run()


# ------------------------------------------------------------------ registro


@router.get("/operations")
def list_operations(
    q: str = "",
    kind: str | None = None,
    asset_id: str | None = None,
    venue_id: str | None = None,
    year: int | None = None,
    source: str | None = None,
    attention: bool = False,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    user: UserPublic = Depends(require_crypto),
) -> dict[str, Any]:
    return operations.list_view(
        user.id,
        query=q,
        kind=kind,
        asset_id=asset_id,
        venue_id=venue_id,
        year=year,
        source=source,
        attention=attention,
        offset=offset,
        limit=limit,
    )


@router.get("/operations/options")
def operation_options(user: UserPublic = Depends(require_crypto)) -> dict[str, Any]:
    """Venue e asset per il modulo delle operazioni."""
    return operations.options(user.id)


@router.get("/operations/price")
def operation_price(asset_id: str, at: str) -> dict[str, Any]:
    """Il prezzo del giorno di un asset: i controlli e le proposte del modulo."""
    return operations.price_hint(asset_id, at)


@router.post("/operations")
def create_operation(
    payload: OperationInput, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return operations.create(user.id, payload.model_dump())


@router.get("/operations/{operation_id}")
def operation_detail(
    operation_id: str, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return operations.describe_one(user.id, operation_id)


@router.put("/operations/{operation_id}")
def update_operation(
    operation_id: str,
    payload: OperationInput,
    user: UserPublic = Depends(require_crypto),
) -> dict[str, Any]:
    return operations.update(user.id, operation_id, payload.model_dump())


@router.delete("/operations/{operation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_operation(
    operation_id: str,
    user: UserPublic = Depends(require_crypto),
    _: UserPublic = Depends(require_can_delete),
) -> Response:
    operations.delete(user.id, operation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ import ed export


@router.get("/imports")
def list_imports(user: UserPublic = Depends(require_crypto)) -> dict[str, Any]:
    results = registry_import.list_batches(user.id)
    return {"results": results, "total": len(results)}


@router.post("/imports")
def upload_import(
    payload: ImportUpload, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return registry_import.upload(user.id, payload.filename, payload.content)


@router.get("/imports/{batch_id}")
def import_preview(
    batch_id: str, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return registry_import.preview(user.id, batch_id)


@router.patch("/imports/{batch_id}")
def import_choices(
    batch_id: str, payload: ImportChoices, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return registry_import.choose(user.id, batch_id, payload.model_dump())


@router.post("/imports/{batch_id}/assets")
def import_add_asset(
    batch_id: str, payload: ImportAsset, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return registry_import.add_asset(
        user.id, batch_id, payload.key, payload.coingecko_id
    )


@router.post("/imports/{batch_id}/commit")
def commit_import(
    batch_id: str,
    user: UserPublic = Depends(require_crypto),
    session: UserPublic = Depends(get_session_user),
) -> dict[str, Any]:
    # I prezzi del file vanno nella cache condivisa: solo per l'amministratore.
    return registry_import.commit(user.id, batch_id, admin=session.role == "admin")


@router.post("/imports/{batch_id}/undo")
def undo_import(
    batch_id: str,
    user: UserPublic = Depends(require_crypto),
    _: UserPublic = Depends(require_can_delete),
) -> dict[str, Any]:
    return registry_import.undo(user.id, batch_id)


@router.delete("/imports/{batch_id}", status_code=status.HTTP_204_NO_CONTENT)
def discard_import(
    batch_id: str, user: UserPublic = Depends(require_crypto)
) -> Response:
    registry_import.discard(user.id, batch_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/export")
def export_registry(
    kind: Literal["registry", "report"] = "registry",
    year: int | None = None,
    notes: bool = True,
    user: UserPublic = Depends(require_crypto),
) -> Response:
    """Il registro nel formato di scambio, o il rapporto di controllo."""
    today = date.today().isoformat()
    if kind == "report":
        body = registry_export.control_report(user.id)
        filename = f"cripto-controllo-{today}.json"
    else:
        body = registry_export.export_registry(user.id, year=year, notes=notes)
        filename = f"cripto-registro-{year or 'completo'}-{today}.json"
    return Response(
        content=json.dumps(body, ensure_ascii=False, indent=1),
        media_type="application/json",
        headers=attachment_headers(filename),
    )


# ------------------------------------------------------------------ letto e atteso


@router.get("/reconcile")
def reconcile_view(user: UserPublic = Depends(require_crypto)) -> dict[str, Any]:
    return reconcile.compare(user.id, timeline=True)


@router.post("/reconcile/explain")
def explain_difference(
    payload: ExplainInput, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return reconcile.explain(
        user.id, payload.venue_id, payload.network, payload.asset_id, payload.note
    )


@router.post("/reconcile/reopen")
def reopen_difference(
    payload: ReopenInput, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return reconcile.reopen(
        user.id, payload.venue_id, payload.network, payload.asset_id
    )


@router.post("/reconcile/compound")
def compound_adjustment(
    payload: CompoundInput, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return reconcile.compound(
        user.id,
        payload.venue_id,
        [row.model_dump() for row in payload.rows],
        payload.at,
        payload.reason,
    )


# ------------------------------------------------------------------ fisco (giro C7)


@router.get("/tax")
def tax_overview(user: UserPublic = Depends(require_crypto)) -> dict[str, Any]:
    """Strati aperti per asset, conti per anno e controllo del costo."""
    return crypto_tax.overview(user.id)


@router.get("/tax/assets/{asset_id}")
def tax_asset_lots(
    asset_id: str, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    return crypto_tax.asset_lots(user.id, asset_id)


@router.get("/tax/cost")
def tax_asset_cost(
    asset_id: str,
    at: str,
    without: str | None = None,
    user: UserPublic = Depends(require_crypto),
) -> dict[str, Any]:
    """Il costo degli strati di un asset a un istante: il modulo della rettifica."""
    return crypto_tax.asset_cost(user.id, asset_id, at, without)


@router.get("/tax/years/{year}")
def tax_year(year: int, user: UserPublic = Depends(require_crypto)) -> dict[str, Any]:
    return crypto_tax.year_detail(user.id, year)


@router.post("/tax/years/{year}/close")
def close_tax_year(
    year: int, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    """Congela i numeri di un anno finito (giro C8)."""
    return crypto_tax.close_year(user.id, year)


@router.post("/tax/years/{year}/reopen")
def reopen_tax_year(
    year: int,
    user: UserPublic = Depends(require_crypto),
    _: UserPublic = Depends(require_can_delete),
) -> dict[str, Any]:
    return crypto_tax.reopen_year(user.id, year)


@router.get("/tax/years/{year}/export")
def export_tax_year(year: int, user: UserPublic = Depends(require_crypto)) -> Response:
    filename, text = crypto_tax.export_year_csv(user.id, year)
    return Response(
        content=text,
        media_type="text/csv; charset=utf-8",
        headers=attachment_headers(filename),
    )


@router.post("/tax/impact")
def tax_impact(
    payload: TaxImpactInput, user: UserPublic = Depends(require_crypto)
) -> dict[str, Any]:
    """Cosa cambia negli anni chiusi se si salva o si toglie un'operazione."""
    operation = payload.operation.model_dump() if payload.operation else None
    return crypto_tax.impact(user.id, operation, operation_id=payload.operation_id)
