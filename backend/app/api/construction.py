import csv
import io

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import get_current_user, require_admin, require_can_delete
from app.db import construction as db
from app.db.connection import transaction
from app.schemas.auth import UserPublic
from app.schemas.construction import (
    CmaImport,
    ConstructionConfig,
    MappingInput,
    ModelFromAllocation,
    ProjectInput,
    RunInput,
)
from app.services import cma_import, construction
from app.services.construction_jobs import construction_jobs
from app.services.errors import ConflictError, ServiceError

cma_router = APIRouter(prefix="/cma", tags=["CMA"])
router = APIRouter(prefix="/construction", tags=["Construction"])


@cma_router.get("")
def catalog(user: UserPublic = Depends(get_current_user)):
    return db.catalog()


@cma_router.post("/import/inspect")
def inspect(payload: CmaImport, user: UserPublic = Depends(require_admin)):
    return cma_import.inspect_file(payload)


@cma_router.post("/import/preview")
def import_preview(payload: CmaImport, user: UserPublic = Depends(require_admin)):
    return cma_import.preview(payload)


@cma_router.post("/import")
def import_confirm(payload: CmaImport, user: UserPublic = Depends(require_admin)):
    return cma_import.confirm(payload)


@cma_router.get("/{identifier}")
def edition(identifier: str, user: UserPublic = Depends(get_current_user)):
    return db.edition(identifier)


@router.get("/defaults")
def defaults(edition_id: str, user: UserPublic = Depends(get_current_user)):
    db.edition(edition_id)
    return ConstructionConfig(**construction.defaults(edition_id))


@router.get("/mappings")
def mappings(edition_id: str, user: UserPublic = Depends(get_current_user)):
    return db.mappings(user.id, edition_id)


@router.post("/mappings")
def save_mapping(payload: MappingInput, user: UserPublic = Depends(get_current_user)):
    return construction.save_mapping(user.id, payload)


@router.get("/models/{identifier}")
def import_model(identifier: str, user: UserPublic = Depends(get_current_user)):
    return construction.import_model(user.id, identifier)


@router.post("/models")
def create_model(
    payload: ModelFromAllocation, user: UserPublic = Depends(get_current_user)
):
    return construction.create_model(user.id, payload)


@router.get("/projects")
def projects(user: UserPublic = Depends(get_current_user)):
    return db.projects(user.id)


@router.post("/projects")
def save_project(payload: ProjectInput, user: UserPublic = Depends(get_current_user)):
    construction.validate_project_references(user.id, payload.configuration)
    return db.save_project(user.id, payload)


@router.get("/projects/{identifier}")
def project(identifier: str, user: UserPublic = Depends(get_current_user)):
    return db.project(user.id, identifier)


@router.put("/projects/{identifier}")
def update_project(
    identifier: str, payload: ProjectInput, user: UserPublic = Depends(get_current_user)
):
    construction.validate_project_references(user.id, payload.configuration)
    return db.save_project(user.id, payload, identifier)


@router.delete("/projects/{identifier}", status_code=204)
def delete_project(
    identifier: str,
    expected_revision: int = Query(ge=1),
    user: UserPublic = Depends(require_can_delete),
):
    db.delete_project(user.id, identifier, expected_revision)
    return Response(status_code=204)


@router.post("/preview")
def preview(payload: ConstructionConfig, user: UserPublic = Depends(get_current_user)):
    return construction.prepare(user.id, payload)


@router.post("/runs", status_code=202)
def start(payload: RunInput, user: UserPublic = Depends(get_current_user)):
    return construction_jobs.start(user.id, payload)


@router.get("/runs")
def runs(user: UserPublic = Depends(get_current_user)):
    return db.runs(user.id)


@router.get("/runs/{identifier}")
def run(identifier: str, user: UserPublic = Depends(get_current_user)):
    return db.run(user.id, identifier)


@router.post("/runs/{identifier}/cancel")
def cancel(identifier: str, user: UserPublic = Depends(get_current_user)):
    return construction_jobs.cancel(user.id, identifier)


@router.delete("/runs/{identifier}", status_code=204)
def delete_run(identifier: str, user: UserPublic = Depends(require_can_delete)):
    with transaction() as c:
        if db.run(user.id, identifier)["status"] == "running":
            raise ConflictError(
                "Annulla il calcolo prima di eliminarlo.", code="construction_running"
            )
        c.execute(
            "DELETE FROM construction_runs WHERE id=? AND user_id=?",
            (identifier, user.id),
        )
    return Response(status_code=204)


@router.get("/runs/{identifier}/export")
def export(
    identifier: str, format: str = "json", user: UserPublic = Depends(get_current_user)
):
    current = db.run(user.id, identifier)
    if format == "json":
        return current
    if format != "csv" or current["status"] != "completed":
        raise ServiceError("Per il CSV serve una simulazione completata.")
    output = io.StringIO()
    fields = [
        k
        for k, v in current["result"]["results"][0].items()
        if isinstance(v, (str, int, float, bool))
    ]
    writer = csv.DictWriter(
        output, fieldnames=["edition", "as_of", "seed", "methodology", *fields]
    )
    writer.writeheader()
    for result in current["result"]["results"]:
        row = {k: result[k] for k in fields}
        row.update(
            edition=current["snapshot"]["edition"]["name"],
            as_of=current["snapshot"]["edition"]["as_of"],
            seed=current["snapshot"]["configuration"]["seed"],
            methodology=current["snapshot"]["methodology"],
        )
        writer.writerow(
            {
                k: "'" + v
                if isinstance(v, str) and v.startswith(("=", "+", "-", "@"))
                else v
                for k, v in row.items()
            }
        )
    return {"filename": f"cma-{identifier}.csv", "content": output.getvalue()}
