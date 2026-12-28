from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import get_current_user, require_can_delete
from app.schemas.auth import UserPublic
from app.schemas.equivalents import (
    EquivalentGroup,
    EquivalentGroupUpdate,
    EquivalentGroupValues,
)
from app.services.equivalents import (
    delete_group,
    get_group,
    list_groups,
    save_group,
)

router = APIRouter()


@router.get("/equivalent-groups", response_model=list[EquivalentGroup])
def list_equivalent_groups(user: UserPublic = Depends(get_current_user)):
    return list_groups(user.id)


@router.post("/equivalent-groups", response_model=EquivalentGroup)
def create_equivalent_group(
    payload: EquivalentGroupValues, user: UserPublic = Depends(get_current_user)
):
    return save_group(user.id, payload)


@router.get("/equivalent-groups/{group_id}", response_model=EquivalentGroup)
def get_equivalent_group(group_id: str, user: UserPublic = Depends(get_current_user)):
    return get_group(user.id, group_id)


@router.put("/equivalent-groups/{group_id}", response_model=EquivalentGroup)
def update_equivalent_group(
    group_id: str,
    payload: EquivalentGroupUpdate,
    user: UserPublic = Depends(get_current_user),
):
    return save_group(user.id, payload, group_id)


@router.delete("/equivalent-groups/{group_id}", status_code=204)
def delete_equivalent_group(
    group_id: str,
    expected_revision: int = Query(ge=0),
    user: UserPublic = Depends(require_can_delete),
):
    delete_group(user.id, group_id, expected_revision)
    return Response(status_code=204)
