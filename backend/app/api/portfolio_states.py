from datetime import date

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import get_current_user, require_can_delete
from app.schemas.auth import UserPublic
from app.schemas.portfolio_states import (
    MAX_PLAN_MONTHS,
    Cadence,
    PlanSchedule,
    PortfolioState,
    PortfolioStateUpdate,
    PortfolioStateValues,
    TransitionPlan,
)
from app.services import portfolio_states as service
from app.services.errors import AuthorizationError

router = APIRouter()


def managed_profile(user: UserPublic = Depends(get_current_user)) -> UserPublic:
    """Gli stati scritti a mano sono la gestione semplificata dei profili gestiti."""
    if not user.managed_by:
        raise AuthorizationError(
            "Gli stati del portafoglio si usano lavorando per un profilo gestito."
        )
    return user


@router.get("/portfolio-states", response_model=list[PortfolioState])
def list_states(user: UserPublic = Depends(managed_profile)):
    return service.list_states(user.id)


@router.post("/portfolio-states", response_model=PortfolioState)
def create_state(
    payload: PortfolioStateValues, user: UserPublic = Depends(managed_profile)
):
    return service.save_state(user.id, payload)


@router.put("/portfolio-states/{state_id}", response_model=PortfolioState)
def update_state(
    state_id: str,
    payload: PortfolioStateUpdate,
    user: UserPublic = Depends(managed_profile),
):
    return service.save_state(user.id, payload, state_id)


@router.delete("/portfolio-states/{state_id}", status_code=204)
def delete_state(
    state_id: str,
    expected_revision: int = Query(ge=0),
    user: UserPublic = Depends(require_can_delete),
):
    managed_profile(user)
    service.delete_state(user.id, state_id, expected_revision)
    return Response(status_code=204)


@router.get("/portfolio-states/{state_id}/plan", response_model=TransitionPlan)
def plan(
    state_id: str,
    target_model_id: str | None = Query(default=None, min_length=1),
    model_portfolio_id: str | None = Query(default=None, min_length=1),
    contribution: float = Query(default=0, ge=0, allow_inf_nan=False),
    start_date: date | None = None,
    buy_months: int = Query(default=6, ge=0, le=MAX_PLAN_MONTHS),
    buy_cadence: Cadence = "monthly",
    sell_months: int = Query(default=0, ge=0, le=MAX_PLAN_MONTHS),
    sell_cadence: Cadence = "monthly",
    # Per i gruppi di strumenti equivalenti: il membro da comprare e quello da cui
    # vendere per primo, uno per gruppo.
    buy_with: list[str] = Query(default=[], max_length=50),
    sell_with: list[str] = Query(default=[], max_length=50),
    user: UserPublic = Depends(managed_profile),
):
    return service.plan(
        user.id,
        state_id,
        target_model_id,
        model_portfolio_id=model_portfolio_id,
        contribution=contribution,
        start_date=start_date,
        buys=PlanSchedule(months=buy_months, cadence=buy_cadence),
        sells=PlanSchedule(months=sell_months, cadence=sell_cadence),
        buy_with=buy_with,
        sell_with=sell_with,
    )
