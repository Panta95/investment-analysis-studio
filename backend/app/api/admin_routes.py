"""Rotte riservate all'utente principale: oggi, i backup del database.

Il download restituisce il file cosi' com'e': serve sia al pulsante nella
pagina Utenti sia a un cron esterno (es. il NAS di notte) che chiama
POST /api/admin/backups con un cookie di sessione valido e porta via il file.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from app.api.deps import require_admin
from app.db import automation as automation_store
from app.schemas.admin import (
    AutomaticBackupInfo,
    AutomaticBackupRequest,
    BackupCreateRequest,
    BackupFolderInfo,
    BackupFolderRequest,
    BackupInfo,
    BackupListResponse,
)
from app.schemas.automation import (
    AutomationOverview,
    AutomationPolicy,
    AutomationRunList,
)
from app.services.automation import (
    BACKUP_KEY,
    automation,
    backup_overview,
    overview,
    utcnow,
)
from app.services.backups import (
    KEEP_LAST,
    BackupFile,
    BackupFolder,
    BackupService,
    database_size,
    store_automatic,
)

admin_router = APIRouter(dependencies=[Depends(require_admin)])
backup_service = BackupService()


@admin_router.post("/admin/backups", response_model=BackupInfo)
def create_backup_endpoint(payload: BackupCreateRequest | None = None) -> BackupInfo:
    return _backup_info(backup_service.create(payload.directory if payload else None))


@admin_router.get("/admin/backups", response_model=BackupListResponse)
def list_backups_endpoint(
    directory: str | None = Query(default=None, max_length=2048),
) -> BackupListResponse:
    resolved_directory = backup_service.directory_for(directory)
    return BackupListResponse(
        directory=str(resolved_directory),
        results=[_backup_info(backup) for backup in backup_service.list(directory)],
        folder=_folder_info(backup_service.folder(directory)),
        keep_last=KEEP_LAST,
        database_bytes=database_size(),
        automatic=_automatic_info(),
    )


@admin_router.put("/admin/backups/automatic", response_model=AutomaticBackupInfo)
def automatic_backup_endpoint(payload: AutomaticBackupRequest) -> AutomaticBackupInfo:
    """Accende, spegne o sposta il backup automatico (spento di default)."""
    store_automatic(payload.enabled, payload.time, utcnow())
    automation.wake()
    return _automatic_info()


def _automatic_info() -> AutomaticBackupInfo:
    return AutomaticBackupInfo(
        **backup_overview(
            utcnow(),
            automation_store.get_policy(),
            {
                key: value
                for key, value in automation_store.states().items()
                if key == BACKUP_KEY
            },
        )
    )


@admin_router.post("/admin/backups/folder/check", response_model=BackupFolderInfo)
def check_backup_folder_endpoint(payload: BackupFolderRequest) -> BackupFolderInfo:
    """Si puo' scrivere in quella cartella, e quanto spazio c'e'? Non la salva."""
    target = (payload.directory or "").strip() or backup_service.directory_for(
        backup_service.default_directory
    )
    return _folder_info(backup_service.folder(target))


@admin_router.put("/admin/backups/folder", response_model=BackupFolderInfo)
def choose_backup_folder_endpoint(payload: BackupFolderRequest) -> BackupFolderInfo:
    """La cartella dei backup per tutti, solo se ci si puo' scrivere."""
    return _folder_info(backup_service.choose_directory(payload.directory))


@admin_router.get("/admin/backups/{filename}")
def download_backup_endpoint(
    filename: str,
    directory: str | None = Query(default=None, max_length=2048),
) -> FileResponse:
    path = backup_service.path_for(filename, directory)
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=path.name,
    )


def _backup_info(backup: BackupFile) -> BackupInfo:
    return BackupInfo(
        filename=backup.filename,
        size_bytes=backup.size_bytes,
        created_at=backup.created_at,
        directory=backup.directory,
        app_version=backup.app_version,
        schema_version=backup.schema_version,
    )


def _folder_info(folder: BackupFolder) -> BackupFolderInfo:
    return BackupFolderInfo(
        directory=folder.directory,
        default=folder.default,
        writable=folder.writable,
        problem=folder.problem,
        free_bytes=folder.free_bytes,
        total_bytes=folder.total_bytes,
    )


# Tutte le letture e modifiche della policy ereditano require_admin dal router.


@admin_router.get("/admin/automation", response_model=AutomationOverview)
def automation_status() -> dict:
    return overview()


@admin_router.put("/admin/automation", response_model=AutomationOverview)
def update_automation(payload: AutomationPolicy) -> dict:
    automation.save(payload)
    return overview()


@admin_router.get("/admin/automation/runs", response_model=AutomationRunList)
def automation_runs(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    target: Literal["history", "quotes", "fx", "holdings", "backup"] | None = None,
    outcome: Literal["error", "pending", "updated", "unchanged"] | None = None,
    q: str | None = Query(default=None, max_length=200),
) -> dict:
    return {
        "results": automation_store.runs(
            limit, offset, target=target, outcome=outcome, query=q
        )
    }
