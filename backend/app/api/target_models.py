from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import get_current_user, require_can_delete
from app.schemas.auth import UserPublic
from app.schemas.target_models import (
    TargetComparison,
    TargetModel,
    TargetModelUpdate,
    TargetModelValues,
    TargetProposal,
)
from app.services.target_comparison import get_comparison
from app.services.target_models import (
    delete_target_model,
    get_target_model,
    list_target_models,
    save_target_model,
)
from app.services.target_proposal import propose_target

router = APIRouter()


@router.get("/target-models", response_model=list[TargetModel])
def list_models(user: UserPublic = Depends(get_current_user)):
    return list_target_models(user.id)


@router.post("/target-models", response_model=TargetModel)
def create_model(
    payload: TargetModelValues, user: UserPublic = Depends(get_current_user)
):
    return save_target_model(user.id, payload)


@router.get("/target-models/{model_id}", response_model=TargetModel)
def get_model(model_id: str, user: UserPublic = Depends(get_current_user)):
    return get_target_model(user.id, model_id)


@router.put("/target-models/{model_id}", response_model=TargetModel)
def update_model(
    model_id: str,
    payload: TargetModelUpdate,
    user: UserPublic = Depends(get_current_user),
):
    return save_target_model(user.id, payload, model_id)


@router.delete("/target-models/{model_id}", status_code=204)
def delete_model(
    model_id: str,
    expected_revision: int = Query(ge=0),
    user: UserPublic = Depends(require_can_delete),
):
    delete_target_model(user.id, model_id, expected_revision)
    return Response(status_code=204)


@router.get(
    "/portfolios/{portfolio_id}/target-comparison", response_model=TargetComparison
)
def comparison(portfolio_id: str, user: UserPublic = Depends(get_current_user)):
    return get_comparison(user.id, portfolio_id)


@router.get("/portfolios/{portfolio_id}/target-proposal", response_model=TargetProposal)
def proposal(portfolio_id: str, user: UserPublic = Depends(get_current_user)):
    """Un obiettivo dalle posizioni di oggi: non si salva, lo si scrive poi."""
    return propose_target(user.id, portfolio_id)
