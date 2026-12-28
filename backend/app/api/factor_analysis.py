from fastapi import APIRouter, Depends, Response

from app.api.deps import get_current_user, require_can_delete
from app.db.factor_configurations import (
    delete_configuration,
    list_configurations,
    save_configuration,
    update_configuration,
)
from app.schemas.auth import UserPublic
from app.schemas.factor_analysis import (
    FactorAnalysisRequest,
    FactorAnalysisResult,
    FactorConfiguration,
    FactorConfigurationInput,
    FactorHistoryCheck,
)
from app.schemas.factor_scenarios import FactorScenarioRequest, FactorScenarioResult
from app.services.factors.analysis import FactorAnalysisService
from app.services.factors.scenarios import FactorScenarioService

factor_analysis_router = APIRouter(prefix="/factor-analysis", tags=["factor-analysis"])


@factor_analysis_router.post("/scenarios", response_model=FactorScenarioResult)
def factor_scenarios(
    payload: FactorScenarioRequest, user: UserPublic = Depends(get_current_user)
) -> FactorScenarioResult:
    return FactorScenarioService().build(user.id, payload)


@factor_analysis_router.post("", response_model=FactorAnalysisResult)
def analyze_factors(
    payload: FactorAnalysisRequest, user: UserPublic = Depends(get_current_user)
) -> FactorAnalysisResult:
    return FactorAnalysisService().build(user.id, payload)


@factor_analysis_router.post("/check", response_model=FactorHistoryCheck)
def check_history(
    payload: FactorAnalysisRequest, user: UserPublic = Depends(get_current_user)
) -> FactorHistoryCheck:
    """Storia disponibile per la configurazione, prima del calcolo."""
    return FactorAnalysisService().check(user.id, payload)


@factor_analysis_router.get("/configurations", response_model=list[FactorConfiguration])
def configurations(
    user: UserPublic = Depends(get_current_user),
) -> list[FactorConfiguration]:
    return list_configurations(user.id)


@factor_analysis_router.post("/configurations", response_model=FactorConfiguration)
def create_configuration(
    payload: FactorConfigurationInput, user: UserPublic = Depends(get_current_user)
) -> FactorConfiguration:
    return save_configuration(user.id, payload)


@factor_analysis_router.put(
    "/configurations/{identifier}", response_model=FactorConfiguration
)
def replace_configuration(
    identifier: str,
    payload: FactorConfigurationInput,
    user: UserPublic = Depends(get_current_user),
) -> FactorConfiguration:
    return update_configuration(user.id, identifier, payload)


@factor_analysis_router.delete("/configurations/{identifier}", status_code=204)
def remove_configuration(
    identifier: str, user: UserPublic = Depends(require_can_delete)
) -> Response:
    delete_configuration(user.id, identifier)
    return Response(status_code=204)
