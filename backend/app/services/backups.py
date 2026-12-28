"""Backup del database SQLite, su richiesta dell'utente principale.

Il meccanismo e' `VACUUM INTO`: SQLite scrive una copia integra e compattata
del database in un file nuovo, coerente anche mentre l'app lavora (la copia
avviene dentro il motore, non e' un cp del file che rischia di fotografare
uno stato a meta' con il WAL). Per default i backup finiscono in
`data/backups/`; l'amministratore puo' indicare un'altra cartella assoluta del
server, che in Docker deve corrispondere a un volume montato e scrivibile.

Il ripristino avviene in una directory nuova con codice compatibile; vedere
docs/backup-restore.md per identità dell'istanza, WAL e verifica dei totali.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from app.core.config import settings
from app.db.connection import get_connection
from app.services.errors import NotFoundError, ServiceError
from app.version import APP_VERSION

# I nomi sono generati qui e riverificati al download: cio' che non combacia
# (path traversal, file estranei finiti nella cartella) semplicemente non esiste.
_BACKUP_NAME = re.compile(
    r"^market_cache-\d{8}-\d{6}(?:-\d{6}-[0-9a-f]{32})?\.sqlite3$"
)

_KEEP_LAST = 14
KEEP_LAST = _KEEP_LAST

#: Dove si ricordano le impostazioni dei backup: nel database, cosi' valgono
#: per tutti e viaggiano con lui.
_SETTINGS_KEY = "backup_settings"

#: Accanto a ogni backup, un file con la versione dell'app e dello schema che
#: l'hanno scritto: per ripristinarlo serve una versione uguale o successiva.
_SIDECAR_SUFFIX = ".json"


@dataclass(frozen=True)
class BackupFile:
    filename: str
    size_bytes: int
    created_at: str
    directory: str
    app_version: str | None = None
    schema_version: int | None = None


@dataclass(frozen=True)
class BackupFolder:
    directory: str
    #: La cartella e' quella predefinita (data/backups) o una scelta.
    default: bool
    writable: bool
    problem: str | None
    free_bytes: int | None
    total_bytes: int | None


def _settings() -> dict:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT value FROM app_meta WHERE key = ?", (_SETTINGS_KEY,)
        ).fetchone()
    if row is None:
        return {}
    try:
        value = json.loads(row["value"])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _update_settings(**changes) -> None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT value FROM app_meta WHERE key = ?", (_SETTINGS_KEY,)
        ).fetchone()
        try:
            current = json.loads(row["value"]) if row else {}
        except ValueError:
            current = {}
        if not isinstance(current, dict):
            current = {}
        current.update(changes)
        connection.execute(
            "INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)",
            (_SETTINGS_KEY, json.dumps(current)),
        )


def stored_directory() -> str | None:
    """La cartella scelta dall'amministratore, o None per quella predefinita."""
    value = _settings().get("directory")
    return str(value) if value else None


def _store_directory(directory: str | None) -> None:
    _update_settings(directory=directory)


#: Il backup automatico parte spento: sul Raspberry c'e' gia' il timer di systemd.
AUTOMATIC_TIME = "03:00"


@dataclass(frozen=True)
class AutomaticBackup:
    enabled: bool
    #: Ora locale, nel fuso delle Automazioni.
    time: str
    #: Da quando e' acceso: i giri di prima non si recuperano.
    enabled_at: str | None


def automatic_settings() -> AutomaticBackup:
    current = _settings()
    return AutomaticBackup(
        enabled=bool(current.get("automatic")),
        time=str(current.get("time") or AUTOMATIC_TIME),
        enabled_at=current.get("enabled_at"),
    )


def store_automatic(enabled: bool, time: str, now: datetime) -> AutomaticBackup:
    """Accende, spegne o sposta il backup automatico."""
    previous = automatic_settings()
    enabled_at = previous.enabled_at if previous.enabled else None
    if enabled and not enabled_at:
        enabled_at = now.isoformat()
    _update_settings(
        automatic=enabled, time=time, enabled_at=enabled_at if enabled else None
    )
    return automatic_settings()


class BackupService:
    @property
    def _backups_dir(self) -> Path:
        # Proprieta', non attributo: i test (e la sandbox) spostano
        # settings.data_dir dopo che il servizio e' stato istanziato.
        return settings.data_dir / "backups"

    @property
    def default_directory(self) -> Path:
        return self._backups_dir

    def directory_for(self, directory: str | Path | None = None) -> Path:
        if directory is None or not str(directory).strip():
            directory = stored_directory()
        if directory is None or not str(directory).strip():
            return self._backups_dir.resolve()
        candidate = Path(str(directory).strip()).expanduser()
        if not candidate.is_absolute():
            raise ServiceError(
                "La cartella di backup deve essere un percorso assoluto."
            )
        try:
            return candidate.resolve(strict=False)
        except OSError as exc:
            raise ServiceError(f"Percorso di backup non valido: {exc}") from exc

    def create(self, directory: str | Path | None = None) -> BackupFile:
        backups_dir = self.directory_for(directory)

        now = datetime.now()
        filename = f"market_cache-{now:%Y%m%d-%H%M%S-%f}-{uuid4().hex}.sqlite3"
        target = backups_dir / filename
        # VACUUM INTO rifiuta un file gia' esistente: si scrive su un nome
        # temporaneo unico e si rinomina alla fine, cosi' un backup interrotto
        # a meta' non lascia mai un .sqlite3 monco spacciato per buono.
        temp_target = backups_dir / f".{filename}.{uuid4().hex}.tmp"
        try:
            backups_dir.mkdir(parents=True, exist_ok=True)
            with get_connection() as connection:
                schema_version = int(
                    connection.execute("PRAGMA user_version").fetchone()[0]
                )
                connection.execute("VACUUM INTO ?", (str(temp_target),))
            temp_target.replace(target)
        except Exception as exc:
            temp_target.unlink(missing_ok=True)
            raise ServiceError(f"Backup non riuscito: {exc}") from exc
        try:
            _sidecar(target).write_text(
                json.dumps(
                    {"app_version": APP_VERSION, "schema_version": schema_version}
                ),
                encoding="utf-8",
            )
        except OSError:
            # Il backup c'e' ed e' integro: senza la nota mostra solo meno.
            pass

        self._rotate(backups_dir)
        return _describe(target)

    def list(self, directory: str | Path | None = None) -> list[BackupFile]:
        backups_dir = self.directory_for(directory)
        if not backups_dir.is_dir():
            return []
        files = [
            path
            for path in backups_dir.iterdir()
            if path.is_file() and _BACKUP_NAME.match(path.name)
        ]
        # Il timestamp sta nel nome: ordinare per nome e' ordinare per data.
        files.sort(key=lambda path: path.name, reverse=True)
        return [_describe(path) for path in files]

    def path_for(self, filename: str, directory: str | Path | None = None) -> Path:
        if not _BACKUP_NAME.match(filename):
            raise NotFoundError("Backup non trovato.")
        path = self.directory_for(directory) / filename
        if not path.is_file():
            raise NotFoundError("Backup non trovato.")
        return path

    def _rotate(self, backups_dir: Path) -> None:
        files = sorted(
            (
                path
                for path in backups_dir.iterdir()
                if path.is_file() and _BACKUP_NAME.match(path.name)
            ),
            key=lambda path: path.name,
            reverse=True,
        )
        for stale in files[_KEEP_LAST:]:
            stale.unlink(missing_ok=True)
            _sidecar(stale).unlink(missing_ok=True)

    def folder(self, directory: str | Path | None = None) -> BackupFolder:
        """La cartella dei backup: si puo' scrivere? Quanto spazio resta?"""
        resolved = self.directory_for(directory)
        default = resolved == self._backups_dir.resolve()
        problem = _write_problem(resolved)
        free = total = None
        probe = resolved
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        try:
            usage = shutil.disk_usage(probe)
            free, total = usage.free, usage.total
        except OSError:
            pass
        return BackupFolder(
            directory=str(resolved),
            default=default,
            writable=problem is None,
            problem=problem,
            free_bytes=free,
            total_bytes=total,
        )

    def choose_directory(self, directory: str | None) -> BackupFolder:
        """Ricorda la cartella, solo se ci si puo' scrivere."""
        cleaned = (directory or "").strip()
        folder = self.folder(cleaned or self._backups_dir)
        if not folder.writable:
            raise ServiceError(
                f"Nella cartella {folder.directory} non si può scrivere: {folder.problem}"
            )
        _store_directory(None if folder.default else folder.directory)
        return folder


def database_size() -> int:
    """Quanto occupa oggi il database, pagine libere escluse: come un backup."""
    with get_connection() as connection:
        page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
        pages = int(connection.execute("PRAGMA page_count").fetchone()[0])
        free = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
    return page_size * (pages - free)


def _write_problem(directory: Path) -> str | None:
    """None se nella cartella si scrive davvero (la crea, se manca)."""
    probe = directory / f".scrittura-{uuid4().hex}.tmp"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        return exc.strerror or str(exc)
    return None


def _sidecar(path: Path) -> Path:
    return path.with_name(path.name + _SIDECAR_SUFFIX)


def _describe(path: Path) -> BackupFile:
    stat = path.stat()
    meta: dict = {}
    try:
        loaded = json.loads(_sidecar(path).read_text(encoding="utf-8"))
        meta = loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        pass
    schema = meta.get("schema_version")
    return BackupFile(
        filename=path.name,
        size_bytes=stat.st_size,
        created_at=datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        directory=str(path.parent),
        app_version=str(meta["app_version"]) if meta.get("app_version") else None,
        schema_version=int(schema) if isinstance(schema, int) else None,
    )
