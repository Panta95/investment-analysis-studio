from datetime import time

from pydantic import Field, field_validator

from app.schemas.base import BaseModel


class BackupCreateRequest(BaseModel):
    directory: str | None = Field(default=None, max_length=2048)

    @field_validator("directory")
    @classmethod
    def normalize_directory(cls, value: str | None) -> str | None:
        cleaned = (value or "").strip()
        return cleaned or None


class BackupInfo(BaseModel):
    filename: str
    size_bytes: int
    created_at: str
    directory: str
    #: Versione dell'app e dello schema che l'hanno scritto; None per i backup
    #: fatti prima che si annotassero.
    app_version: str | None = None
    schema_version: int | None = None


class BackupFolderInfo(BaseModel):
    directory: str
    default: bool = True
    writable: bool = True
    problem: str | None = None
    free_bytes: int | None = None
    total_bytes: int | None = None


class BackupFolderRequest(BaseModel):
    #: None o vuota: la cartella predefinita, data/backups.
    directory: str | None = Field(default=None, max_length=2048)


class AutomaticBackupRequest(BaseModel):
    enabled: bool
    time: str = "03:00"

    @field_validator("time")
    @classmethod
    def valid_time(cls, value: str) -> str:
        parsed = time.fromisoformat(value)
        if parsed.tzinfo or len(value) != 5:
            raise ValueError("Usa un orario HH:MM senza fuso.")
        return parsed.strftime("%H:%M")


class AutomaticBackupInfo(BaseModel):
    """Il backup automatico, un appuntamento delle Automazioni."""

    enabled: bool = False
    time: str = "03:00"
    #: Fuso delle Automazioni, in cui si legge l'ora.
    timezone: str = "Europe/Rome"
    next_at: str | None = None
    last_at: str | None = None
    #: updated, error, running o interrupted; None se non e' mai partito.
    last_status: str | None = None
    last_message: str | None = None


class BackupListResponse(BaseModel):
    directory: str
    results: list[BackupInfo]
    folder: BackupFolderInfo | None = None
    #: Quanti backup si tengono per cartella: al successivo si elimina il piu' vecchio.
    keep_last: int = 14
    #: Quanto occupa oggi il database, senza le pagine libere.
    database_bytes: int | None = None
    automatic: AutomaticBackupInfo | None = None
