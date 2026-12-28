"""HTTP endpoints for health."""

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.core.instance_identity import verify_instance_identity
from app.db.connection import get_connection

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/health")
def healthcheck() -> JSONResponse:
    """Viva davvero, non solo in ascolto.

    Interroga il database, e non e' pignoleria: e' li' che passa la differenza fra un
    processo che accetta connessioni e un'applicazione che funziona. Un container che
    ha perso il volume dei dati, o che se lo ritrova di sola lettura, risponde
    ugualmente sulla porta 8000 -- e senza questa riga si dichiarerebbe sano mentre
    ogni pagina fallisce. Rispondere 'ok' senza aver toccato niente e' una sonda che
    conferma sempre, ed e' peggio di non averla, perche' ci si fa affidamento.

    Serve anche come HEALTHCHECK del container (vedi Dockerfile): li' un 503 fa
    passare il container a 'unhealthy', che e' l'unico modo in cui il NAS puo'
    accorgersi del guasto senza che sia tu ad andarlo a cercare.

    Oltre alla lettura serve anche una prova di scrittura: un volume rimontato in
    sola lettura lascia passare le SELECT e fallisce solo al primo INSERT. Il
    BEGIN IMMEDIATE acquisisce il lock di scrittura senza scrivere nulla, e il
    ROLLBACK lo rilascia subito.

    E oltre alla scrivibilita' serve l'IDENTITA': un volume sostituito con un
    database vuoto legge e scrive benissimo, ma non e' il tuo database. La
    sentinella (core/instance_identity) confronta l'ID dentro il file con la
    copia in data/: se non tornano, sano non e'.
    """
    try:
        with get_connection() as connection:
            connection.execute("SELECT 1 FROM users LIMIT 1").fetchone()
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("ROLLBACK")
        identity_problem = verify_instance_identity()
        if identity_problem:
            logger.error("Health check fallito: %s", identity_problem)
            return JSONResponse(
                status_code=503,
                content={"status": "error", "detail": "Servizio non disponibile."},
            )
    except Exception:  # pragma: no cover - guasto d'ambiente, non di codice
        # Il dettaglio va nel log del server: questo endpoint e' pubblico e
        # str(exc) puo' contenere percorsi e messaggi SQLite.
        logger.exception("Health check fallito")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Servizio non disponibile."},
        )
    return JSONResponse(content={"status": "ok"})
