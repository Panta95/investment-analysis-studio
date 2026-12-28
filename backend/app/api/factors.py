from fastapi import APIRouter, Depends, Response

from app.api.deps import get_current_user, require_admin
from app.db.factors import get_series
from app.schemas.auth import UserPublic
from app.schemas.factors import (
    FactorDataOverview,
    FactorImportPreview,
    FactorImportRequest,
    FactorRefreshResult,
    FactorSeries,
    FactorSeriesDetail,
)
from app.services.factors.service import FactorService

factors_router = APIRouter(prefix="/factor-series", tags=["factor-series"])
service = FactorService()


@factors_router.get("", response_model=list[FactorSeries])
def list_factor_series(
    user: UserPublic = Depends(get_current_user),
) -> list[FactorSeries]:
    return service.catalog()


@factors_router.get("/overview", response_model=FactorDataOverview)
def factor_data_overview(
    user: UserPublic = Depends(get_current_user),
) -> FactorDataOverview:
    return service.overview(user.id)


@factors_router.post("/import/preview", response_model=FactorImportPreview)
def preview_factor_import(
    payload: FactorImportRequest, user: UserPublic = Depends(require_admin)
) -> FactorImportPreview:
    return service.preview(payload)


@factors_router.post("/import", response_model=FactorSeries)
def import_factor_csv(
    payload: FactorImportRequest, user: UserPublic = Depends(require_admin)
) -> FactorSeries:
    return service.import_csv(user.id, payload)


@factors_router.post(
    "/providers/{provider}/refresh", response_model=FactorRefreshResult
)
def refresh_factor_provider(
    provider: str, user: UserPublic = Depends(require_admin)
) -> FactorRefreshResult:
    return service.refresh(user.id, provider)


@factors_router.get("/{series_id}", response_model=FactorSeriesDetail)
def read_factor_series(
    series_id: str,
    revision_id: str | None = None,
    user: UserPublic = Depends(get_current_user),
) -> FactorSeriesDetail:
    return get_series(series_id, revision_id)


@factors_router.delete("/{series_id}", status_code=204)
def delete_factor_series(
    series_id: str, user: UserPublic = Depends(require_admin)
) -> Response:
    service.delete(series_id)
    return Response(status_code=204)
