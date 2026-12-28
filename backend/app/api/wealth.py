"""HTTP endpoints for wealth."""

from datetime import date

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import get_current_user, require_can_delete
from app.api.shared_services import portfolio_history_service, real_portfolio_service
from app.schemas.auth import UserPublic
from app.schemas.portfolio_group import (
    PortfolioGroup,
    PortfolioGroupCreate,
    PortfolioGroupListResponse,
    PortfolioGroupUpdate,
)
from app.schemas.transactions import (
    PortfolioHistory,
    WealthOverview,
)
from app.services.crypto import wealth as crypto_wealth
from app.services.portfolio_groups import PortfolioGroupService

router = APIRouter(dependencies=[Depends(get_current_user)])
portfolio_group_service = PortfolioGroupService()


@router.get("/wealth/overview", response_model=WealthOverview)
def wealth_overview_endpoint(
    include_accounts: bool = True,
    # Conta solo per chi ha le cripto abilitate, nella vista con la liquidita'.
    include_crypto: bool = True,
    # Le pagine che usano solo totali, portafogli e conti (Conti, Gruppi) la
    # saltano: il look-through delle composizioni e' la parte piu' lenta.
    include_composition: bool = True,
    user: UserPublic = Depends(get_current_user),
) -> WealthOverview:
    overview = real_portfolio_service.overview(
        user.id,
        include_accounts=include_accounts,
        include_composition=include_composition,
    )
    return crypto_wealth.add_to_overview(overview, user, include_crypto=include_crypto)


@router.get("/wealth/history", response_model=PortfolioHistory)
def wealth_history_endpoint(
    start: date | None = None,
    end: date | None = None,
    # Come sul singolo portafoglio: il confronto e' con l'indice TWR, che qui
    # e' quello della sola componente investita (la liquidita' non c'entra).
    benchmark_card_id: str | None = None,
    benchmark_portfolio_id: str | None = None,
    include_accounts: bool = True,
    include_crypto: bool = True,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioHistory:
    history = portfolio_history_service.build_wealth(
        user.id,
        start,
        end,
        benchmark_card_id=benchmark_card_id,
        benchmark_portfolio_id=benchmark_portfolio_id,
        include_accounts=include_accounts,
    )
    if include_crypto and crypto_wealth.applies(user, include_accounts):
        crypto_wealth.add_to_history(history, user.id)
    return history


@router.get("/portfolio-groups", response_model=PortfolioGroupListResponse)
def list_portfolio_groups_endpoint(
    user: UserPublic = Depends(get_current_user),
) -> PortfolioGroupListResponse:
    return portfolio_group_service.list(user.id)


@router.post("/portfolio-groups", response_model=PortfolioGroup)
def create_portfolio_group_endpoint(
    payload: PortfolioGroupCreate,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioGroup:
    return portfolio_group_service.create(user.id, payload)


@router.get("/portfolio-groups/{group_id}", response_model=PortfolioGroup)
def get_portfolio_group_endpoint(
    group_id: str,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioGroup:
    return portfolio_group_service.get(user.id, group_id)


@router.patch("/portfolio-groups/{group_id}", response_model=PortfolioGroup)
def update_portfolio_group_endpoint(
    group_id: str,
    payload: PortfolioGroupUpdate,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioGroup:
    return portfolio_group_service.update(user.id, group_id, payload)


@router.delete(
    "/portfolio-groups/{group_id}", dependencies=[Depends(require_can_delete)]
)
def delete_portfolio_group_endpoint(
    group_id: str,
    user: UserPublic = Depends(get_current_user),
) -> Response:
    portfolio_group_service.delete(user.id, group_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/portfolio-groups/{group_id}/overview", response_model=WealthOverview)
def portfolio_group_overview_endpoint(
    group_id: str,
    include_accounts: bool = True,
    user: UserPublic = Depends(get_current_user),
) -> WealthOverview:
    return portfolio_group_service.overview(
        user.id, group_id, include_accounts=include_accounts
    )


@router.get("/portfolio-groups/{group_id}/history", response_model=PortfolioHistory)
def portfolio_group_history_endpoint(
    group_id: str,
    start: date | None = None,
    end: date | None = None,
    benchmark_card_id: str | None = None,
    benchmark_portfolio_id: str | None = None,
    include_accounts: bool = True,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioHistory:
    return portfolio_group_service.history(
        user.id,
        group_id,
        start,
        end,
        benchmark_card_id=benchmark_card_id,
        benchmark_portfolio_id=benchmark_portfolio_id,
        include_accounts=include_accounts,
    )
