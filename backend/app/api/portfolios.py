"""HTTP endpoints for portfolios."""

from datetime import date

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import get_current_user, require_can_delete
from app.api.history import HistoryHeaders, history_headers, history_request_body
from app.api.response_headers import attachment_headers
from app.api.shared_services import (
    export_service,
    portfolio_history_service,
    real_portfolio_service,
)
from app.schemas.auth import UserPublic
from app.schemas.bonds import BondAnalysis, BondSalePreview, BondSaleRequest
from app.schemas.portfolio import (
    PortfolioComposition,
    PortfolioCreateRequest,
    PortfolioDetail,
    PortfolioKind,
    PortfolioListResponse,
    PortfolioPricesRefreshResponse,
    PortfolioUpdateRequest,
)
from app.schemas.portfolio_organization import OrganizationUpdate, PortfolioOrganization
from app.schemas.regression import PortfolioRegression, RegressionRequest
from app.schemas.transactions import (
    AccruedInterestPreview,
    CouponDismissRequest,
    CouponSuggestionsResponse,
    PortfolioAttribution,
    PortfolioContribution,
    PortfolioEntryPlan,
    PortfolioHistory,
    PortfolioPerformance,
    PortfolioRebalance,
    RebalanceMode,
    Transaction,
    TransactionCreateRequest,
    TransactionListResponse,
    TransactionType,
    TransactionUpdateRequest,
)
from app.services.bond_positions import BondPositionService
from app.services.factors.portfolio_regression import PortfolioRegressionService
from app.services.model_overview import model_backtest, model_usage, models_overview
from app.services.portfolio_organization import get_organization, update_organization
from app.services.portfolios import PortfolioService
from app.services.real_portfolio_overview import real_portfolios_overview
from app.services.rebalancing import RebalanceService

router = APIRouter(dependencies=[Depends(get_current_user)])
portfolio_service = PortfolioService()
rebalance_service = RebalanceService()
bond_position_service = BondPositionService()


def transaction_filters(
    query: str | None = Query(default=None, max_length=160),
    card_id: str | None = Query(default=None, max_length=160),
    transaction_type: TransactionType | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
) -> dict[str, str | None]:
    return {
        "query": query,
        "card_id": card_id,
        "transaction_type": transaction_type,
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
    }


@router.post("/portfolios", response_model=PortfolioDetail)
def create_portfolio_endpoint(
    payload: PortfolioCreateRequest,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioDetail:
    return portfolio_service.create(user.id, payload)


@router.get("/portfolios", response_model=PortfolioListResponse)
def list_portfolios_endpoint(
    kind: PortfolioKind | None = Query(default=None),
    user: UserPublic = Depends(get_current_user),
) -> PortfolioListResponse:
    return portfolio_service.list(user.id, kind=kind)


@router.get("/real-portfolios/overview")
def real_portfolios_overview_endpoint(
    user: UserPublic = Depends(get_current_user),
) -> dict:
    """Le card dell'elenco dei portafogli: valore, un anno e le cose da fare."""
    return real_portfolios_overview(user.id)


@router.get("/real-portfolios/transactions/export")
def export_all_transactions_endpoint(
    user: UserPublic = Depends(get_current_user),
) -> Response:
    filename, text = export_service.all_transactions_csv(user.id)
    return Response(
        content=text,
        media_type="text/csv; charset=utf-8",
        headers=attachment_headers(filename),
    )


@router.get("/models/overview")
def models_overview_endpoint(user: UserPublic = Depends(get_current_user)) -> dict:
    """Obiettivi con lo stato dei portafogli collegati e modelli per l'analisi
    con categorie, un anno e usi: l'elenco della sezione Modelli."""
    return models_overview(user.id)


@router.get("/models/{portfolio_id}/usage")
def model_usage_endpoint(
    portfolio_id: str, user: UserPublic = Depends(get_current_user)
) -> dict:
    """Dove e' usato un modello: analisi, Laboratorio, benchmark, obiettivo."""
    return model_usage(user.id, portfolio_id)


@router.get("/portfolios/{portfolio_id}/backtest")
def model_backtest_endpoint(
    portfolio_id: str,
    years: int = Query(default=5, ge=1, le=30),
    user: UserPublic = Depends(get_current_user),
) -> dict:
    """Come sarebbe andato un modello negli ultimi anni, ricostruito con i prezzi."""
    return model_backtest(user.id, portfolio_id, years)


@router.get("/portfolios/{portfolio_id}", response_model=PortfolioDetail)
def get_portfolio_endpoint(
    portfolio_id: str,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioDetail:
    return portfolio_service.get(user.id, portfolio_id)


@router.get(
    "/portfolios/{portfolio_id}/organization", response_model=PortfolioOrganization
)
def portfolio_organization_endpoint(
    portfolio_id: str, user: UserPublic = Depends(get_current_user)
) -> PortfolioOrganization:
    return get_organization(user.id, portfolio_id)


@router.patch(
    "/portfolios/{portfolio_id}/organization", response_model=PortfolioOrganization
)
def update_portfolio_organization_endpoint(
    portfolio_id: str,
    payload: OrganizationUpdate,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioOrganization:
    return update_organization(user.id, portfolio_id, payload)


@router.patch("/portfolios/{portfolio_id}", response_model=PortfolioDetail)
def update_portfolio_endpoint(
    portfolio_id: str,
    payload: PortfolioUpdateRequest,
    user: UserPublic = Depends(get_current_user),
    request_body: dict = Depends(history_request_body),
    history: HistoryHeaders = Depends(history_headers),
) -> PortfolioDetail:
    return portfolio_service.update(
        user.id,
        portfolio_id,
        payload,
        request_body=request_body,
        **history,
    )


@router.delete("/portfolios/{portfolio_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_portfolio_endpoint(
    portfolio_id: str,
    user: UserPublic = Depends(require_can_delete),
) -> Response:
    portfolio_service.delete(user.id, portfolio_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/portfolios/{portfolio_id}/prices/refresh",
    response_model=PortfolioPricesRefreshResponse,
)
def refresh_portfolio_prices_endpoint(
    portfolio_id: str,
    force: bool = Query(default=False),
    user: UserPublic = Depends(get_current_user),
) -> PortfolioPricesRefreshResponse:
    return portfolio_service.refresh_prices(user.id, portfolio_id, force=force)


@router.get(
    "/portfolios/{portfolio_id}/composition", response_model=PortfolioComposition
)
def portfolio_composition_endpoint(
    portfolio_id: str,
    companies_limit: int = Query(default=100, ge=1, le=2000),
    user: UserPublic = Depends(get_current_user),
) -> PortfolioComposition:
    return portfolio_service.composition(
        user.id,
        portfolio_id,
        companies_limit=companies_limit,
    )


@router.get(
    "/portfolios/{portfolio_id}/transactions",
    response_model=TransactionListResponse,
)
def list_transactions_endpoint(
    portfolio_id: str,
    filters: dict = Depends(transaction_filters),
    user: UserPublic = Depends(get_current_user),
) -> TransactionListResponse:
    return real_portfolio_service.list_transactions(user.id, portfolio_id, **filters)


@router.get("/portfolios/{portfolio_id}/transactions/export")
def export_transactions_endpoint(
    portfolio_id: str,
    filters: dict = Depends(transaction_filters),
    user: UserPublic = Depends(get_current_user),
) -> Response:
    filename, text = export_service.transactions_csv(user.id, portfolio_id, **filters)
    return Response(
        content=text,
        media_type="text/csv; charset=utf-8",
        headers=attachment_headers(filename),
    )


@router.post(
    "/portfolios/{portfolio_id}/transactions",
    response_model=Transaction,
)
def create_transaction_endpoint(
    portfolio_id: str,
    payload: TransactionCreateRequest,
    user: UserPublic = Depends(get_current_user),
    request_body: dict = Depends(history_request_body),
    history: HistoryHeaders = Depends(history_headers),
) -> Transaction:
    return real_portfolio_service.create_transaction(
        user.id,
        portfolio_id,
        payload,
        **history,
        request_body=request_body,
    )


@router.patch(
    "/portfolios/{portfolio_id}/transactions/{transaction_id}",
    response_model=Transaction,
)
def update_transaction_endpoint(
    portfolio_id: str,
    transaction_id: str,
    payload: TransactionUpdateRequest,
    user: UserPublic = Depends(get_current_user),
    request_body: dict = Depends(history_request_body),
    history: HistoryHeaders = Depends(history_headers),
) -> Transaction:
    return real_portfolio_service.update_transaction(
        user.id,
        portfolio_id,
        transaction_id,
        payload,
        **history,
        request_body=request_body,
    )


@router.delete(
    "/portfolios/{portfolio_id}/transactions/{transaction_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_transaction_endpoint(
    portfolio_id: str,
    transaction_id: str,
    user: UserPublic = Depends(require_can_delete),
    history: HistoryHeaders = Depends(history_headers),
) -> Response:
    real_portfolio_service.delete_transaction(
        user.id,
        portfolio_id,
        transaction_id,
        **history,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/portfolios/{portfolio_id}/coupon-suggestions",
    response_model=CouponSuggestionsResponse,
)
def coupon_suggestions_endpoint(
    portfolio_id: str,
    user: UserPublic = Depends(get_current_user),
) -> CouponSuggestionsResponse:
    return real_portfolio_service.coupon_suggestions(user.id, portfolio_id)


@router.get(
    "/portfolios/{portfolio_id}/accrued-interest",
    response_model=AccruedInterestPreview | None,
)
def accrued_interest_preview_endpoint(
    portfolio_id: str,
    card_id: str,
    trade_date: date,
    quantity: float = Query(gt=0),
    user: UserPublic = Depends(get_current_user),
) -> AccruedInterestPreview | None:
    """Il rateo proposto per un'operazione che non e' ancora stata registrata.

    Sola lettura: precompila un campo, non scrive niente. None quando la scheda
    non dice abbastanza -- e allora il campo resta vuoto, che chiede di essere
    compilato invece di affermare che rateo non ce n'e'.
    """
    return real_portfolio_service.accrued_interest_preview(
        user.id, portfolio_id, card_id, trade_date, quantity
    )


@router.get(
    "/portfolios/{portfolio_id}/bonds/{card_id}",
    response_model=BondAnalysis,
)
def bond_analysis_endpoint(
    portfolio_id: str, card_id: str, user: UserPublic = Depends(get_current_user)
) -> dict:
    """Rendimento a scadenza di ogni acquisto e della posizione. Sola lettura."""
    return bond_position_service.analysis(user.id, portfolio_id, card_id)


@router.post(
    "/portfolios/{portfolio_id}/bonds/{card_id}/sale-preview",
    response_model=BondSalePreview,
)
def bond_sale_preview_endpoint(
    portfolio_id: str,
    card_id: str,
    payload: BondSaleRequest,
    user: UserPublic = Depends(get_current_user),
) -> dict:
    """Plus o minus di una vendita prima della scadenza. Non registra niente."""
    return bond_position_service.sale_preview(
        user.id,
        portfolio_id,
        card_id,
        quantity=payload.quantity,
        price=payload.price,
        trade_date=payload.trade_date,
        fees=payload.fees,
    )


@router.post(
    "/portfolios/{portfolio_id}/coupon-suggestions/dismiss",
    status_code=status.HTTP_204_NO_CONTENT,
)
def dismiss_coupon_endpoint(
    portfolio_id: str,
    payload: CouponDismissRequest,
    user: UserPublic = Depends(get_current_user),
) -> Response:
    real_portfolio_service.dismiss_coupon(user.id, portfolio_id, payload)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/portfolios/{portfolio_id}/performance",
    response_model=PortfolioPerformance,
)
def portfolio_performance_endpoint(
    portfolio_id: str,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioPerformance:
    return real_portfolio_service.performance(user.id, portfolio_id)


@router.get(
    "/portfolios/{portfolio_id}/attribution",
    response_model=PortfolioAttribution,
)
def portfolio_attribution_endpoint(
    portfolio_id: str,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioAttribution:
    return real_portfolio_service.attribution(user.id, portfolio_id)


@router.get("/portfolios/{portfolio_id}/rebalance", response_model=PortfolioRebalance)
def portfolio_rebalance_endpoint(
    portfolio_id: str,
    # Denaro nuovo da investire. Con 'buy_only' e' l'unica leva: non si vende nulla.
    contribution: float = 0.0,
    mode: RebalanceMode = "full",
    # Sotto questo scostamento non si tocca niente: ogni operazione costa. Vale come
    # innesco sull'intero portafoglio, e solo a versamento zero -- un versamento va
    # investito comunque.
    tolerance_pct: float = Query(default=0.0, ge=0, le=100),
    # Quote intere per scelta (modalita' PAC), anche dove il broker vende frazioni:
    # la rata e' fissa, e cio' che si investe davvero e' quel che le intere permettono.
    whole_quantities: bool = False,
    # L'innesco usa le bande del target (assolute e relative, riga per riga) invece
    # di tolerance_pct. Senza bande nel modello non ha effetto.
    model_bands: bool = False,
    # Per i gruppi di strumenti equivalenti: il membro da comprare e quello da cui
    # vendere per primo, uno per gruppo. Senza, l'ultimo acquistato e il meno tassato.
    buy_with: list[str] = Query(default=[], max_length=50),
    sell_with: list[str] = Query(default=[], max_length=50),
    user: UserPublic = Depends(get_current_user),
) -> PortfolioRebalance:
    return rebalance_service.build(
        user.id,
        portfolio_id,
        contribution=contribution,
        mode=mode,
        tolerance_pct=tolerance_pct,
        whole_quantities=whole_quantities,
        model_bands=model_bands,
        buy_with=buy_with,
        sell_with=sell_with,
    )


@router.get("/portfolios/{portfolio_id}/entry-plan", response_model=PortfolioEntryPlan)
def portfolio_entry_plan_endpoint(
    portfolio_id: str,
    # La somma da investire, in quanti acquisti spezzarla e in quanti mesi spalmarli.
    # Senza somma si investe la liquidita' del conto oltre la sua quota nel modello;
    # senza numero di acquisti, uno al mese.
    amount: float | None = None,
    instalments: int | None = None,
    months: int = 0,
    buy_with: list[str] = Query(default=[], max_length=50),
    user: UserPublic = Depends(get_current_user),
) -> PortfolioEntryPlan:
    return rebalance_service.entry_plan(
        user.id,
        portfolio_id,
        amount=amount,
        instalments=instalments if instalments is not None else max(months, 1),
        months=months,
        buy_with=buy_with,
    )


@router.get(
    "/portfolios/{portfolio_id}/contribution",
    response_model=PortfolioContribution,
)
def portfolio_contribution_endpoint(
    portfolio_id: str,
    start: date | None = None,
    end: date | None = None,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioContribution:
    return portfolio_history_service.contribution(user.id, portfolio_id, start, end)


@router.post(
    "/portfolios/{portfolio_id}/regression", response_model=PortfolioRegression
)
def portfolio_regression_endpoint(
    portfolio_id: str,
    payload: RegressionRequest,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioRegression:
    return PortfolioRegressionService().build(user.id, portfolio_id, payload)


@router.get("/portfolios/{portfolio_id}/history", response_model=PortfolioHistory)
def portfolio_history_endpoint(
    portfolio_id: str,
    start: date | None = None,
    end: date | None = None,
    # Termine di paragone, facoltativo e alternativo: una scheda (un ETF indice)
    # oppure un portafoglio a pesi (un modello, un 60/40).
    benchmark_card_id: str | None = None,
    benchmark_portfolio_id: str | None = None,
    user: UserPublic = Depends(get_current_user),
) -> PortfolioHistory:
    return portfolio_history_service.build(
        user.id,
        portfolio_id,
        start,
        end,
        benchmark_card_id=benchmark_card_id,
        benchmark_portfolio_id=benchmark_portfolio_id,
    )
