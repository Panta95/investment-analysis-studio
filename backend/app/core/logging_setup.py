"""Log su file con rotazione, accanto ai dati.

I log su stdout muoiono con il container: dopo un riavvio sul NAS la storia
e' persa proprio quando servirebbe (l'health check fallito, il traceback del
500). Qui si aggiunge una destinazione persistente in `data/logs/app.log`:
sta sul volume dei dati, quindi sopravvive alla sostituzione del container e
si legge da DSM senza entrare nel container. Stdout resta com'e': docker logs
continua a funzionare.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.core.config import settings

_MAX_BYTES = 5 * 1024 * 1024
_BACKUP_COUNT = 3
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

# I logger di uvicorn non propagano alla radice: senza questi, il file
# conterrebbe i log dell'app ma non gli avvii, gli errori ASGI e gli accessi.
_EXTRA_LOGGERS = ("uvicorn", "uvicorn.access")


def setup_file_logging() -> Path | None:
    """Aggiunge il RotatingFileHandler alla radice e ai logger di uvicorn.

    Idempotente: richiamata due volte (i test, un doppio lifespan) non
    duplica gli handler. Se il filesystem rifiuta la cartella dei log l'app
    parte lo stesso: un log che non si scrive non deve diventare un down.
    """
    logs_dir = settings.data_dir / "logs"
    target = logs_dir / "app.log"
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            target,
            maxBytes=_MAX_BYTES,
            backupCount=_BACKUP_COUNT,
            encoding="utf-8",
        )
    except OSError:
        logging.getLogger(__name__).exception(
            "Impossibile aprire il log su file in %s: si continua su stdout", target
        )
        return None
    handler.setFormatter(logging.Formatter(_FORMAT))

    root = logging.getLogger()
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)
    if not _already_attached(root, target):
        root.addHandler(handler)
    for name in _EXTRA_LOGGERS:
        logger = logging.getLogger(name)
        # Solo se il logger NON propaga alla radice (cioe' quando uvicorn ha
        # applicato la sua configurazione): altrimenti ogni riga uscirebbe
        # doppia, una dal logger e una dalla radice.
        if not logger.propagate and not _already_attached(logger, target):
            logger.addHandler(handler)
    return target


def teardown_file_logging() -> None:
    """Stacca e chiude gli handler su file. Serve ai test: su Windows un file
    di log aperto impedisce di cancellare la cartella temporanea."""
    for logger in (
        logging.getLogger(),
        *(logging.getLogger(name) for name in _EXTRA_LOGGERS),
    ):
        for handler in list(logger.handlers):
            if isinstance(handler, RotatingFileHandler):
                logger.removeHandler(handler)
                handler.close()


def _already_attached(logger: logging.Logger, target: Path) -> bool:
    return any(
        isinstance(handler, RotatingFileHandler)
        and Path(handler.baseFilename) == target
        for handler in logger.handlers
    )
