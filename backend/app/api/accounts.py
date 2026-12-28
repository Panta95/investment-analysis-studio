"""HTTP endpoints for accounts."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse

from app.api.deps import get_current_user, require_can_delete
from app.api.history import HistoryHeaders, history_headers, history_request_body
from app.api.response_headers import attachment_headers
from app.api.shared_services import (
    export_service,
    portfolio_history_service,
    real_portfolio_service,
)
from app.db.accounts import section_ids
from app.schemas.accounts import (
    AccountCreateRequest,
    AccountListResponse,
    AccountSummary,
    AccountUpdateRequest,
    BalanceHistoryResponse,
    CashflowOverview,
    CurrencyHoldingResponse,
    InterestDismissRequest,
    InterestSuggestionsResponse,
    Movement,
    MovementCategoryItem,
    MovementCategoryListResponse,
    MovementCreateRequest,
    MovementListResponse,
    MovementUpdateRequest,
    TransferRequest,
    TransferResponse,
    UpcomingChargesResponse,
)
from app.schemas.auth import UserPublic
from app.schemas.reminders import ReminderListResponse
from app.schemas.transactions import (
    PortfolioHistory,
    WealthOverview,
)
from app.services.accounts import AccountService
from app.services.cashflow import CashflowService
from app.services.categories import MOVEMENT_CATEGORIES
from app.services.currency_holding import currency_holding
from app.services.interest import InterestService
from app.services.reminders import ReminderService
from app.services.upcoming_charges import upcoming_charges

router = APIRouter(dependencies=[Depends(get_current_user)])
account_service = AccountService()
cashflow_service = CashflowService()
interest_service = InterestService()
reminder_service = ReminderService()


def movement_filters(
    query: str | None = Query(default=None, max_length=160),
    category: str | None = Query(default=None, max_length=80),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    origin: Literal["transaction", "tax", "transfer", "manual"] | None = Query(
        default=None
    ),
) -> dict[str, str | None]:
    return {
        "query": query,
        "category": category,
        "origin": origin,
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
    }


@router.post("/accounts", response_model=AccountSummary)
def create_account_endpoint(
    payload: AccountCreateRequest,
    user: UserPublic = Depends(get_current_user),
) -> AccountSummary:
    return account_service.create(user.id, payload)


@router.get("/accounts", response_model=AccountListResponse)
def list_accounts_endpoint(
    user: UserPublic = Depends(get_current_user),
) -> AccountListResponse:
    return account_service.list(user.id)


@router.get("/accounts/currency-holding", response_model=CurrencyHoldingResponse)
def currency_holding_endpoint(
    user: UserPublic = Depends(get_current_user),
) -> CurrencyHoldingResponse:
    """La giacenza in valuta anno per anno, contro la soglia dell'art. 67 TUIR."""
    return currency_holding(user.id)


@router.get("/cashflow", response_model=CashflowOverview)
def cashflow_endpoint(
    date_from: date = Query(),
    date_to: date = Query(),
    account_id: str | None = Query(default=None),
    user: UserPublic = Depends(get_current_user),
) -> CashflowOverview:
    # Un intervallo invertito produrrebbe un report tutto a zero che sembra
    # legittimo: meglio un errore esplicito che un dato falso.
    if date_from > date_to:
        raise HTTPException(
            status_code=422,
            detail="L'intervallo date non è valido: date_from deve precedere date_to.",
        )
    return cashflow_service.overview(user.id, date_from, date_to, account_id)


@router.get("/movement-categories", response_model=MovementCategoryListResponse)
def movement_categories_endpoint(
    _user: UserPublic = Depends(get_current_user),
) -> MovementCategoryListResponse:
    """Le categorie dei movimenti, con il loro verso.

    Il frontend le chiede invece di ricopiarle: erano due liste, una per parte, e
    nessuno le teneva allineate.
    """
    items = [
        MovementCategoryItem(value=c.value, label=c.label, kind=c.kind)
        for c in MOVEMENT_CATEGORIES
    ]
    return MovementCategoryListResponse(results=items, total=len(items))


@router.get("/accounts/{account_id}", response_model=AccountSummary)
def get_account_endpoint(
    account_id: str,
    user: UserPublic = Depends(get_current_user),
) -> AccountSummary:
    return account_service.get(user.id, account_id)


@router.get("/accounts/{account_id}/overview", response_model=WealthOverview)
def account_overview_endpoint(
    account_id: str,
    include_accounts: bool = True,
    user: UserPublic = Depends(get_current_user),
) -> WealthOverview:
    """Quanto hai presso questo intermediario: liquidita' del conto piu' i portafogli
    che ci stanno appoggiati. E' un gruppo implicito, i cui membri li decide il conto."""
    return real_portfolio_service.account_overview(
        user.id, account_id, include_accounts=include_accounts
    )


@router.get("/accounts/{account_id}/history", response_model=PortfolioHistory)
def account_history_endpoint(
    account_id: str,
    start: date | None = None,
    end: date | None = None,
    benchmark_card_id: str | None = None,
    benchmark_portfolio_id: str | None = None,
    include_accounts: bool = True,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioHistory:
    portfolio_ids = real_portfolio_service.account_portfolio_ids(user.id, account_id)
    return portfolio_history_service.build_wealth(
        user.id,
        start,
        end,
        portfolio_ids=portfolio_ids,
        account_ids=[account_id, *section_ids(account_id)],
        benchmark_card_id=benchmark_card_id,
        benchmark_portfolio_id=benchmark_portfolio_id,
        include_accounts=include_accounts,
    )


@router.get(
    "/accounts/{account_id}/interest-suggestions",
    response_model=InterestSuggestionsResponse,
)
def interest_suggestions_endpoint(
    account_id: str,
    user: UserPublic = Depends(get_current_user),
) -> InterestSuggestionsResponse:
    return interest_service.suggestions(user.id, account_id)


@router.get(
    "/accounts/{account_id}/upcoming-charges",
    response_model=UpcomingChargesResponse,
)
def upcoming_charges_endpoint(
    account_id: str,
    user: UserPublic = Depends(get_current_user),
) -> UpcomingChargesResponse:
    """I prossimi addebiti del conto: imposte calcolate dallo zainetto e bollo
    stimato sul controvalore dei portafogli collegati, contro il saldo di oggi."""
    value = None
    account = account_service.get(user.id, account_id)
    if account.stamp_duty_period != "none":
        ids = real_portfolio_service.account_portfolio_ids(user.id, account_id)
        value = (
            real_portfolio_service.group_overview(
                user.id, ids, include_accounts=False, include_composition=False
            ).portfolios_total_value
            if ids
            else 0
        )
    return upcoming_charges(user.id, account_id, securities_value=value)


@router.post(
    "/accounts/{account_id}/interest-dismissals",
    status_code=status.HTTP_204_NO_CONTENT,
)
def dismiss_interest_endpoint(
    account_id: str,
    payload: InterestDismissRequest,
    user: UserPublic = Depends(get_current_user),
) -> Response:
    interest_service.dismiss(user.id, account_id, payload.period_end)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/accounts/{account_id}", response_model=AccountSummary)
def update_account_endpoint(
    account_id: str,
    payload: AccountUpdateRequest,
    user: UserPublic = Depends(get_current_user),
) -> AccountSummary:
    return account_service.update(user.id, account_id, payload)


@router.delete("/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account_endpoint(
    account_id: str,
    user: UserPublic = Depends(require_can_delete),
) -> Response:
    account_service.delete(user.id, account_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/accounts/{account_id}/movements", response_model=MovementListResponse)
def list_movements_endpoint(
    account_id: str,
    filters: dict = Depends(movement_filters),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: UserPublic = Depends(get_current_user),
) -> MovementListResponse:
    return account_service.list_movements(
        user.id,
        account_id,
        **filters,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/accounts/{account_id}/balance-history", response_model=BalanceHistoryResponse
)
def balance_history_endpoint(
    account_id: str,
    date_from: date | None = Query(default=None),
    user: UserPublic = Depends(get_current_user),
) -> BalanceHistoryResponse:
    """Il saldo del conto nel tempo, per il grafico sopra i movimenti."""
    return account_service.balance_history(
        user.id, account_id, date_from.isoformat() if date_from else None
    )


@router.get("/accounts/{account_id}/movements/export")
def export_movements_endpoint(
    account_id: str,
    filters: dict = Depends(movement_filters),
    user: UserPublic = Depends(get_current_user),
) -> Response:
    filename, text = export_service.movements_csv(user.id, account_id, **filters)
    return Response(
        content=text,
        media_type="text/csv; charset=utf-8",
        headers=attachment_headers(filename),
    )


@router.get("/export/json")
def export_json_endpoint(
    user: UserPublic = Depends(get_current_user),
) -> JSONResponse:
    """Il backup logico per-utente: tutto cio' che e' stato scritto a mano."""
    filename, payload = export_service.full_json(user.id, user.username)
    return JSONResponse(content=payload, headers=attachment_headers(filename))


@router.get("/reminders", response_model=ReminderListResponse)
def reminders_endpoint(
    user: UserPublic = Depends(get_current_user),
) -> ReminderListResponse:
    """Cosa c'e' da fare: cedole e interessi da registrare, prezzi fermi."""
    return reminder_service.list(user.id, admin=user.role == "admin")


@router.post("/accounts/{account_id}/movements", response_model=Movement)
def create_movement_endpoint(
    account_id: str,
    payload: MovementCreateRequest,
    user: UserPublic = Depends(get_current_user),
    history: HistoryHeaders = Depends(history_headers),
    request_body: dict = Depends(history_request_body),
) -> Movement:
    return account_service.create_movement(
        user.id,
        account_id,
        payload,
        **history,
        request_body=request_body,
    )


@router.patch(
    "/accounts/{account_id}/movements/{movement_id}",
    response_model=Movement,
)
def update_movement_endpoint(
    account_id: str,
    movement_id: str,
    payload: MovementUpdateRequest,
    user: UserPublic = Depends(get_current_user),
    history: HistoryHeaders = Depends(history_headers),
    request_body: dict = Depends(history_request_body),
) -> Movement:
    return account_service.update_movement(
        user.id,
        account_id,
        movement_id,
        payload,
        **history,
        request_body=request_body,
    )


@router.delete(
    "/accounts/{account_id}/movements/{movement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_movement_endpoint(
    account_id: str,
    movement_id: str,
    user: UserPublic = Depends(require_can_delete),
    history: HistoryHeaders = Depends(history_headers),
) -> Response:
    account_service.delete_movement(
        user.id,
        account_id,
        movement_id,
        **history,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/accounts/transfers", response_model=TransferResponse)
def create_transfer_endpoint(
    payload: TransferRequest,
    user: UserPublic = Depends(get_current_user),
    history: HistoryHeaders = Depends(history_headers),
    request_body: dict = Depends(history_request_body),
) -> TransferResponse:
    return account_service.transfer(
        user.id,
        payload,
        **history,
        request_body=request_body,
    )


@router.delete(
    "/accounts/transfers/{transfer_group}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_transfer_endpoint(
    transfer_group: str,
    user: UserPublic = Depends(require_can_delete),
    history: HistoryHeaders = Depends(history_headers),
) -> Response:
    account_service.delete_transfer(
        user.id,
        transfer_group,
        **history,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
