from datetime import date

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.deps import get_current_user, require_can_delete
from app.api.history import HistoryHeaders, history_headers
from app.schemas.auth import UserPublic
from app.schemas.tax import (
    InstrumentTaxProfile,
    ReconstructionRequest,
    ScenarioUpdate,
    ScenarioValues,
    SettlementUpdate,
    SimulationRequest,
    TaxActivation,
    TaxActivationPreview,
    TaxOperationPreview,
    TaxWalletUpdate,
    TaxWalletValues,
)
from app.services.tax import wallets as service


async def fiscal_command_context(
    request: Request,
    history: HistoryHeaders = Depends(history_headers),
):
    from app.services.tax.history import command_context

    body = await request.body()
    token = command_context.set(
        {
            "method": request.method,
            "path": request.url.path,
            "body": await request.json() if body else {},
            **history,
        }
    )
    try:
        yield
    finally:
        command_context.reset(token)


router = APIRouter(
    prefix="/tax-wallets",
    tags=["Fiscalità"],
    dependencies=[Depends(fiscal_command_context)],
)
instrument_tax_router = APIRouter(
    tags=["Fiscalità"], dependencies=[Depends(fiscal_command_context)]
)


@instrument_tax_router.post("/portfolios/{portfolio_id}/tax-preview")
def operation_preview(
    portfolio_id: str,
    payload: TaxOperationPreview,
    user: UserPublic = Depends(get_current_user),
):
    from app.services.tax.preview import preview

    return preview(
        user.id,
        portfolio_id,
        payload.transactions,
        payload.replace_ids,
        payload.fiscal_dates,
    )


@instrument_tax_router.get("/cards/{card_id}/tax-profile")
def instrument_profile(card_id: str, user: UserPublic = Depends(get_current_user)):
    from app.services.tax.profiles import get_profile

    return get_profile(user.id, card_id)


@instrument_tax_router.put("/cards/{card_id}/tax-profile")
def update_instrument_profile(
    card_id: str,
    payload: InstrumentTaxProfile,
    user: UserPublic = Depends(get_current_user),
):
    from app.services.tax.profiles import save_profile

    return save_profile(user.id, card_id, payload)


@router.post("/{wallet_id}/activation-preview")
def activation_preview(
    wallet_id: str,
    payload: TaxActivationPreview,
    user: UserPublic = Depends(get_current_user),
):
    from app.services.tax.accounting import projection

    return projection(
        user.id,
        wallet_id,
        from_origin=payload.from_origin,
        confirmed_zero=payload.confirmed_zero,
        account_id=payload.account_id,
    )


@router.post("/{wallet_id}/activate")
def activate(
    wallet_id: str, payload: TaxActivation, user: UserPublic = Depends(get_current_user)
):
    from app.services.tax.accounting import activate as apply

    return apply(user.id, wallet_id, payload)


@router.patch("/{wallet_id}/settlements/{settlement_id}")
def patch_settlement(
    wallet_id: str,
    settlement_id: str,
    payload: SettlementUpdate,
    user: UserPublic = Depends(get_current_user),
):
    from app.services.tax.accounting import update_settlement

    return update_settlement(user.id, wallet_id, settlement_id, payload)


@router.get("")
def list_wallets(user: UserPublic = Depends(get_current_user)):
    return service.list_wallets(user.id)


@router.post("")
def create_wallet(
    payload: TaxWalletValues, user: UserPublic = Depends(get_current_user)
):
    return service.save_wallet(user.id, payload)


@router.get("/{wallet_id}")
def get_wallet(
    wallet_id: str,
    as_of: date | None = None,
    user: UserPublic = Depends(get_current_user),
):
    return service.workspace(user.id, wallet_id, as_of.isoformat() if as_of else None)


@router.put("/{wallet_id}")
def update_wallet(
    wallet_id: str,
    payload: TaxWalletUpdate,
    user: UserPublic = Depends(get_current_user),
):
    return service.save_wallet(user.id, payload, wallet_id)


@router.delete("/{wallet_id}", status_code=204)
def delete_wallet(
    wallet_id: str,
    expected_revision: int = Query(ge=1),
    user: UserPublic = Depends(require_can_delete),
):
    service.delete_wallet(user.id, wallet_id, expected_revision)
    return Response(status_code=204)


@router.post("/{wallet_id}/reconstruct")
def reconstruct(
    wallet_id: str,
    payload: ReconstructionRequest,
    user: UserPublic = Depends(get_current_user),
):
    return service.reconstruct(user.id, wallet_id, payload)


@router.post("/{wallet_id}/simulate")
def simulate(
    wallet_id: str,
    payload: SimulationRequest,
    user: UserPublic = Depends(get_current_user),
):
    return service.simulate(user.id, wallet_id, payload)


@router.get("/{wallet_id}/scenarios")
def list_scenarios(wallet_id: str, user: UserPublic = Depends(get_current_user)):
    return service.list_scenarios(user.id, wallet_id)


@router.post("/{wallet_id}/scenarios")
def create_scenario(
    wallet_id: str,
    payload: ScenarioValues,
    user: UserPublic = Depends(get_current_user),
):
    return service.save_scenario(user.id, wallet_id, payload)


@router.put("/{wallet_id}/scenarios/{scenario_id}")
def update_scenario(
    wallet_id: str,
    scenario_id: str,
    payload: ScenarioUpdate,
    user: UserPublic = Depends(get_current_user),
):
    return service.save_scenario(user.id, wallet_id, payload, scenario_id)


@router.delete("/{wallet_id}/scenarios/{scenario_id}", status_code=204)
def delete_scenario(
    wallet_id: str,
    scenario_id: str,
    expected_revision: int = Query(ge=1),
    user: UserPublic = Depends(require_can_delete),
):
    service.delete_scenario(user.id, wallet_id, scenario_id, expected_revision)
    return Response(status_code=204)
