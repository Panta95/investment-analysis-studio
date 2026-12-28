"""Guardia sul vincolo single-worker.

Throttle dei login, lock dei provider e transazione ambientale vivono nella
memoria del processo: con due worker ognuno avrebbe il suo throttle e il suo
lock, e l'app diventerebbe incoerente in silenzio ("funziona a giorni
alterni"). Meglio rifiutarsi di partire con un messaggio chiaro che debuggare
quel comportamento fra sei mesi.
"""

from __future__ import annotations

import os


def ensure_single_worker() -> None:
    """Rifiuta l'avvio se WEB_CONCURRENCY chiede piu' di un worker.

    WEB_CONCURRENCY e' la variabile che uvicorn e gunicorn leggono per il
    numero di worker di default. Un `--workers 2` passato a mano sulla CLI
    non passa di qui: per quello resta la nota nel Dockerfile e nel README.
    Con piu' worker ogni processo esegue questo controllo e muore: e' il
    comportamento voluto.
    """
    raw = os.getenv("WEB_CONCURRENCY", "").strip()
    if not raw:
        return
    try:
        workers = int(raw)
    except ValueError:
        return
    if workers > 1:
        raise RuntimeError(
            f"WEB_CONCURRENCY={workers}: questa app richiede un solo worker. "
            "Throttle dei login, lock dei provider e transazioni vivono in "
            "memoria di processo e con piu' worker diventano incoerenti. "
            "Imposta WEB_CONCURRENCY=1 (o rimuovi la variabile)."
        )
