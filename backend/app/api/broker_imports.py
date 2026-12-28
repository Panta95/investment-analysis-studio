from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import FileResponse

from app.api.deps import get_current_user
from app.api.history import IdempotencyKey
from app.schemas.auth import UserPublic
from app.schemas.broker_imports import (
    ImportAggregate,
    ImportAggregateOrders,
    ImportCommit,
    ImportRowEdit,
    ImportSettings,
    ImportUpload,
)
from app.services.errors import NotFoundError
from app.services.imports.aggregation import aggregate_orders, aggregate_selected
from app.services.imports.service import BrokerImportService

import_router = APIRouter(tags=["imports"])
service = BrokerImportService()


@import_router.get("/portfolios/{portfolio_id}/imports")
def batches(portfolio_id: str, user: UserPublic = Depends(get_current_user)):
    return service.batches(user.id, portfolio_id)


@import_router.delete("/portfolios/{portfolio_id}/imports")
def clear_imports(portfolio_id: str, user: UserPublic = Depends(get_current_user)):
    return service.clear_imports(user.id, portfolio_id)


@import_router.get("/portfolios/{portfolio_id}/import-settings")
def import_settings(portfolio_id: str, user: UserPublic = Depends(get_current_user)):
    return service.settings(user.id, portfolio_id)


@import_router.put("/portfolios/{portfolio_id}/import-settings")
def update_import_settings(
    portfolio_id: str,
    payload: ImportSettings,
    user: UserPublic = Depends(get_current_user),
):
    return service.update_settings(user.id, portfolio_id, payload)


@import_router.post("/portfolios/{portfolio_id}/imports")
def upload(
    portfolio_id: str,
    payload: ImportUpload,
    user: UserPublic = Depends(get_current_user),
):
    return service.upload(user.id, portfolio_id, payload)


@import_router.get("/imports/{batch_id}")
def preview(batch_id: str, user: UserPublic = Depends(get_current_user)):
    return service.preview(user.id, batch_id)


@import_router.delete("/imports/{batch_id}")
def delete_batch(batch_id: str, user: UserPublic = Depends(get_current_user)):
    return service.delete_batch(user.id, batch_id)


@import_router.patch("/import-rows/{row_id}")
def edit(
    row_id: str, payload: ImportRowEdit, user: UserPublic = Depends(get_current_user)
):
    return service.edit(user.id, row_id, payload)


@import_router.delete("/import-rows/{row_id}")
def delete_row(
    row_id: str,
    version: int = Query(ge=0),
    user: UserPublic = Depends(get_current_user),
):
    return service.delete_row(user.id, row_id, version)


@import_router.post("/imports/{batch_id}/commit")
def commit(
    batch_id: str,
    payload: ImportCommit,
    idempotency_key: IdempotencyKey,
    revision: int = Header(alias="X-History-Revision", ge=0),
    user: UserPublic = Depends(get_current_user),
):
    return service.commit(user.id, batch_id, payload, idempotency_key, revision)


@import_router.post("/imports/{batch_id}/aggregate")
def aggregate(
    batch_id: str,
    payload: ImportAggregate,
    user: UserPublic = Depends(get_current_user),
):
    return aggregate_selected(service, user.id, batch_id, payload)


@import_router.post("/imports/{batch_id}/aggregate-orders")
def aggregate_all_orders(
    batch_id: str,
    payload: ImportAggregateOrders,
    user: UserPublic = Depends(get_current_user),
):
    """Somma tutti gli ordini sommabili della bozza, ognuno con le sue contabili."""
    return aggregate_orders(service, user.id, batch_id, payload)


@import_router.get("/import-documents/{document_id}")
def download(
    document_id: str, inline: bool = False, user: UserPublic = Depends(get_current_user)
):
    """L'originale da scaricare; con inline=true un PDF si apre nel visore.

    In linea solo un file che comincia davvero come un PDF: un altro tipo
    resta un download, qualunque sia il nome.
    """
    document, path = service.document(user.id, document_id)
    if not path.is_file():
        raise NotFoundError("File non più disponibile.")
    if inline:
        with path.open("rb") as stream:
            is_pdf = stream.read(5) == b"%PDF-"
        if is_pdf:
            return FileResponse(
                path,
                filename=document["filename"],
                media_type="application/pdf",
                content_disposition_type="inline",
                headers={
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "private, no-store",
                },
            )
    return FileResponse(
        path, filename=document["filename"], media_type="application/octet-stream"
    )


@import_router.delete("/import-documents/{document_id}", status_code=204)
def delete_document(document_id: str, user: UserPublic = Depends(get_current_user)):
    service.delete_document(user.id, document_id)


@import_router.delete("/import-documents")
def clear_documents(user: UserPublic = Depends(get_current_user)):
    return service.clear_documents(user.id)
