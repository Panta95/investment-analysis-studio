from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field

from app.schemas.base import BaseModel
from app.schemas.transactions import TransactionUpdateRequest


class ImportSettings(BaseModel):
    """Le scelte d'importazione di un portafoglio."""

    model_config = ConfigDict(extra="forbid")
    #: I giri interni fra depositi restano esclusi; accesi, non compaiono fra
    #: le escluse ma fra le «Ignorate».
    ignore_internal_transfers: bool


class ImportUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(max_length=14 * 1024 * 1024)
    batch_id: str | None = None
    as_new_part: bool = False
    upload_id: UUID | None = None


class ImportDocumentChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str
    locator: str


class ImportDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "use_document", "keep_existing", "distinct", "manual", "aggregate_parts"
    ]
    document_id: str | None = None
    locator: str | None = None
    comparison_row_id: str | None = None
    documents: list[ImportDocumentChoice] = Field(default_factory=list, max_length=2)


class ImportRowEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=0)
    fields: TransactionUpdateRequest = Field(default_factory=TransactionUpdateRequest)
    # None: non deciso; new: eseguito distinto; un ID: aggiornamento esplicito.
    target_id: str | None = None
    source_row_id: str | None = None
    source_version: int | None = Field(None, ge=0)
    resolution: Literal["pdf", "manual"] | None = None
    decision: ImportDecision | None = None
    preview_token: str | None = None


class ImportCommitRow(BaseModel):
    id: str
    version: int = Field(ge=0)


class ImportCommit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[ImportCommitRow] = Field(min_length=1, max_length=5000)
    preview_token: str = Field(min_length=1, max_length=64)


class ImportAggregate(ImportCommit):
    # One row can contain several original documents in an older draft.
    pass


class ImportAggregateOrders(BaseModel):
    """Tutti gli ordini della bozza che si possono sommare, ognuno per conto suo."""

    model_config = ConfigDict(extra="forbid")
    preview_token: str = Field(min_length=1, max_length=64)
