"""Guardia dell'archivio e backup notturno sul Raspberry (unità in deploy/systemd).

Solo libreria standard, nessun import dell'app: gira anche se il backend non parte.

    archive.py guard  <stato>             prima dell'avvio dell'app (ExecStartPre)
    archive.py backup <stato> <backup>    timer notturno: copia solo se il DB è cambiato

<stato> è la cartella di stato (/var/lib/analisi-investimenti): contiene data/ (DATA_DIR)
e la sentinella `initialized`. <backup> è /var/backups/analisi-investimenti.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

DB_NAME = "market_cache.sqlite3"
DAILY_KEEP = 14
#: Il codice installato da hl: checkout su un commit preciso.
CODE_DIR = Path(__file__).resolve().parents[1]


def database_digest(connection: sqlite3.Connection) -> str:
    """Confronto del contenuto SQL: comprende tutte le tabelle, schema e sequenze.

    Non usa mtime, dimensione del file o data_version (che è locale alla connessione).
    Un checkpoint del WAL non cambia il digest. Il chiamante mantiene una transazione
    di lettura aperta, usata anche dall'API backup per ottenere lo stesso snapshot.
    """
    digest = hashlib.sha256()
    for pragma in ("user_version", "application_id", "encoding"):
        digest.update(repr(connection.execute(f"PRAGMA {pragma}").fetchone()).encode())
    for statement in connection.iterdump():
        digest.update(statement.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def verify_database(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise RuntimeError("Backup SQLite non integro")
    if connection.execute("PRAGMA foreign_key_check").fetchall():
        raise RuntimeError("Backup con riferimenti non validi")


def managed_backups(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        (
            p
            for p in directory.glob("*")
            if not p.is_symlink()
            and p.is_dir()
            and re.fullmatch(r"[0-9]{8}T[0-9]{12}Z-[0-9a-f]{12}", p.name)
            and (p / "database.json").is_file()
        ),
        reverse=True,
    )


def latest_matches(root: Path, fingerprint: str) -> bool:
    # pre-update/ contiene le copie dei vecchi script di deploy: valgono ancora
    # come ultima copia valida. Le copie di hl (file singoli) non sono di questo formato.
    candidates = sorted(
        managed_backups(root / "daily") + managed_backups(root / "pre-update"),
        key=lambda p: p.name,
        reverse=True,
    )
    if not candidates:
        return False
    latest = candidates[0]
    try:
        metadata = json.loads((latest / "database.json").read_text())
        if metadata["sha256_sql"] != fingerprint:
            return False
        # Non fidarsi del solo manifest: una copia cancellata/corrotta va sostituita.
        with closing(
            sqlite3.connect((latest / "data" / DB_NAME).as_uri() + "?mode=ro", uri=True)
        ) as connection:
            verify_database(connection)
            return database_digest(connection) == fingerprint
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        sqlite3.Error,
        RuntimeError,
    ) as error:
        print(
            f"Backup precedente non verificabile: {error}. Creo una nuova copia.",
            file=sys.stderr,
        )
        return False


def code_commit(code: Path = CODE_DIR) -> str | None:
    """Commit del checkout di hl (HEAD staccato: .git/HEAD contiene l'hash)."""
    try:
        head = (code / ".git" / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            head = (code / ".git" / head[5:]).read_text().strip()
    except OSError:
        return None
    return head if re.fullmatch(r"[0-9a-f]{40}", head) else None


def backup(
    data: Path,
    destination: Path,
    *,
    commit: str | None = None,
    skip_unchanged: bool = False,
    archive_root: Path | None = None,
) -> bool:
    """Pubblica solo snapshot completi, anche con l'app in esecuzione.

    Solo il database e la sentinella instance-id: niente WAL, log, cache Selenium,
    configurazione (contiene la chiave maestra delle cripto) o altri backup. Il codice
    si ritrova dal commit annotato in database.json.
    """
    db = data / DB_NAME
    if not db.exists():
        if (data / "instance-id").exists():
            raise RuntimeError("Database mancante in un archivio già inizializzato")
        print("Database non ancora inizializzato: nessun backup creato.")
        return False
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with closing(
        sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    ) as source:
        source.execute("BEGIN")
        fingerprint = database_digest(source)
        if (
            skip_unchanged
            and archive_root
            and latest_matches(archive_root, fingerprint)
        ):
            print("Database invariato: nessun nuovo backup e nessuna eliminazione.")
            return False
        # page_count comprende anche le pagine visibili nel WAL dello snapshot.
        snapshot_bytes = (
            source.execute("PRAGMA page_count").fetchone()[0]
            * source.execute("PRAGMA page_size").fetchone()[0]
        )
        if (
            shutil.disk_usage(destination.parent).free
            < snapshot_bytes * 2 + 128 * 1024**2
        ):
            raise RuntimeError(
                "Spazio insufficiente per un backup sicuro; copie esistenti conservate"
            )
        temporary = Path(tempfile.mkdtemp(prefix=".pending-", dir=destination.parent))
        try:
            snapshot = temporary / "data"
            snapshot.mkdir()
            deadline = time.monotonic() + 180

            def progress(_status: int, _remaining: int, _total: int) -> None:
                if time.monotonic() > deadline:
                    raise TimeoutError("Backup SQLite oltre il limite di 180 secondi")

            with closing(sqlite3.connect(snapshot / db.name)) as target:
                source.backup(target, pages=1024, progress=progress)
                verify_database(target)
                if database_digest(target) != fingerprint:
                    raise RuntimeError(
                        "Il contenuto del backup non coincide con lo snapshot"
                    )
                # Rendere il backup un singolo file chiuso, indipendente dal WAL.
                target.execute("PRAGMA journal_mode=DELETE")
                schema = target.execute("PRAGMA user_version").fetchone()[0]
            identity = data / "instance-id"
            if identity.is_file():
                shutil.copy2(identity, snapshot / identity.name)
            metadata = {
                "schema_version": schema,
                "sha256_sql": fingerprint,
                "created_utc": datetime.now(UTC).isoformat(),
                "commit": commit,
            }
            (temporary / "database.json").write_text(
                json.dumps(metadata, indent=2) + "\n"
            )
            # Chiudere e sincronizzare tutti gli artefatti prima di pubblicarli.
            for path in temporary.rglob("*"):
                if path.is_file():
                    with path.open("rb") as stream:
                        os.fsync(stream.fileno())
            for path in [p for p in temporary.rglob("*") if p.is_dir()] + [temporary]:
                with closing_directory(path) as fd:
                    os.fsync(fd)
            temporary.rename(destination)
            with closing_directory(destination.parent) as fd:
                os.fsync(fd)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
    print(f"Backup verificato: {destination}")
    return True


@contextmanager
def closing_directory(path: Path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield fd
    finally:
        os.close(fd)


def rotate_backups(directory: Path, keep: int) -> None:
    for old in managed_backups(directory)[keep:]:
        shutil.rmtree(old)


def scheduled_backup(state: Path, root: Path, commit: str | None = None) -> None:
    require_data(state)
    name = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ-") + uuid4().hex[:12]
    if backup(
        state / "data",
        root / "daily" / name,
        commit=commit,
        skip_unchanged=True,
        archive_root=root,
    ):
        rotate_backups(root / "daily", DAILY_KEEP)


def require_data(state: Path) -> None:
    """Dopo il primo avvio, dati scomparsi non devono diventare un archivio nuovo."""
    marker = state / "initialized"
    if marker.exists():
        db = state / "data" / DB_NAME
        identity = state / "data" / "instance-id"
        if (
            not db.is_file()
            or not identity.is_file()
            or identity.read_bytes() != marker.read_bytes()
        ):
            raise RuntimeError(
                "Archivio già inizializzato ma dati/identità mancanti o diversi: "
                "ripristinare il backup, non creare un DB vuoto"
            )
        try:
            with closing(
                sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
            ) as connection:
                row = connection.execute(
                    "SELECT value FROM app_meta WHERE key='instance_id'"
                ).fetchone()
            if row is None or str(row[0]) != marker.read_text().strip():
                raise RuntimeError(
                    "Identità interna del database diversa dall'archivio atteso"
                )
        except sqlite3.Error as error:
            raise RuntimeError(
                "Database dell'archivio non leggibile o privo di identità"
            ) from error


def guard(state: Path) -> None:
    """Controlla l'archivio; se è già inizializzato ma senza sentinella, la crea.

    Alla prima installazione il database non c'è ancora: la sentinella nasce
    all'avvio successivo a quello che ha creato database e instance-id.
    """
    require_data(state)
    marker = state / "initialized"
    identity = state / "data" / "instance-id"
    if (
        marker.exists()
        or not (state / "data" / DB_NAME).is_file()
        or not identity.is_file()
    ):
        return
    if not identity.read_text().strip():
        return
    with marker.open("xb") as output:
        output.write(identity.read_bytes())
        output.flush()
        os.fsync(output.fileno())
    with closing_directory(state) as fd:
        os.fsync(fd)
    print(f"Sentinella dell'archivio creata: {marker}")


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "guard":
        guard(Path(argv[1]))
    elif len(argv) == 3 and argv[0] == "backup":
        scheduled_backup(Path(argv[1]), Path(argv[2]), code_commit())
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (RuntimeError, OSError) as error:
        print(f"Errore: {error}", file=sys.stderr)
        sys.exit(1)
