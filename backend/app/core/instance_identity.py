"""Il readiness deve accorgersi se il database e' UN ALTRO file.

L'health check prova lettura e scrittura, ma un volume sostituito con un
database vuoto le passa entrambe: init_db ricrea lo schema e tutto sembra sano
mentre i dati non ci sono piu'. La sentinella e' un ID generato al primo avvio
e scritto in DUE posti: dentro il database (app_meta) e in un file accanto
(data/instance-id). Un database sostituito sotto la app non ha l'ID che il
file ricorda, e il readiness fallisce invece di benedire il file sbagliato.

Il limite va detto: se viene sostituita l'INTERA cartella data/ con una coppia
coerente (altro DB con il suo file accanto), la sentinella non puo' vedere
niente -- i due testimoni sono stati sostituiti insieme. Copre il caso reale
dell'audit: il solo file .sqlite3 rimpiazzato o ricreato vuoto.
"""

from __future__ import annotations

import logging
from uuid import uuid4

from app.core.config import settings
from app.db.connection import get_connection

logger = logging.getLogger(__name__)

_KEY = "instance_id"
_SENTINEL_FILENAME = "instance-id"


def _read_db_id() -> str | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT value FROM app_meta WHERE key = ?", (_KEY,)
        ).fetchone()
    return str(row["value"]) if row else None


def _write_db_id(value: str) -> None:
    with get_connection() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)",
            (_KEY, value),
        )


def _read_file_id() -> str | None:
    path = settings.data_dir / _SENTINEL_FILENAME
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


def _write_file_id(value: str) -> None:
    (settings.data_dir / _SENTINEL_FILENAME).write_text(value, encoding="utf-8")


def ensure_instance_identity() -> None:
    """Chiamata all'avvio, dopo init_db. Genera l'ID al primo avvio; adotta un
    database preesistente quando il file compare per la prima volta (upgrade).

    Un disallineamento NON si ripara qui: e' esattamente il guasto che la
    sentinella esiste per denunciare, e ripararlo all'avvio significherebbe
    benedire il file sbagliato dopo un semplice riavvio.
    """
    db_id = _read_db_id()
    file_id = _read_file_id()
    if db_id and file_id:
        if db_id != file_id:
            logger.error(
                "Identita' del database disallineata: il file data/%s ricorda "
                "un'istanza diversa da quella nel database. Readiness fallira'.",
                _SENTINEL_FILENAME,
            )
        return
    if db_id and not file_id:
        # Database nato prima della sentinella: il file si crea ora, una tantum.
        _write_file_id(db_id)
        return
    if file_id and not db_id:
        # Il database non ha l'ID che il file ricorda: e' un file nuovo o un
        # altro database. Non si adotta: lo denuncera' il readiness.
        logger.error(
            "Il database non ha l'identita' attesa (data/%s presente, app_meta "
            "vuota): probabile volume sostituito o database ricreato. "
            "Readiness fallira'.",
            _SENTINEL_FILENAME,
        )
        return
    new_id = uuid4().hex
    _write_db_id(new_id)
    _write_file_id(new_id)


def verify_instance_identity() -> str | None:
    """None se l'identita' torna; altrimenti il motivo, destinato al log del
    server (la risposta dell'health check resta generica: e' un endpoint
    pubblico).

    Con entrambi i testimoni assenti non c'e' niente da confrontare: e' lo
    stato pre-inizializzazione, non un guasto.
    """
    db_id = _read_db_id()
    file_id = _read_file_id()
    if db_id is None and file_id is None:
        return None
    if db_id is None:
        return (
            "il database non contiene l'instance_id che data/instance-id "
            "ricorda: file sostituito o database ricreato"
        )
    if file_id is None:
        return "data/instance-id mancante: la cartella dati non e' quella di prima"
    if db_id != file_id:
        return (
            f"instance_id nel database ({db_id[:8]}...) diverso da quello in "
            f"data/instance-id ({file_id[:8]}...): il database e' un altro file"
        )
    return None
