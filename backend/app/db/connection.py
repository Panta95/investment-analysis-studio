from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from app.core.config import settings

# Connessione della transazione in corso, per contesto di esecuzione. Le rotte
# FastAPI sincrone girano ognuna nel proprio thread del threadpool e ogni
# thread ha il proprio contesto: nessuna condivisione accidentale fra richieste.
_ACTIVE: ContextVar[sqlite3.Connection | None] = ContextVar(
    "db_transaction", default=None
)


# Connessione di lettura riusata dal thread fuori da transaction(). Aprirne una
# costa la rilettura dello schema (circa 0,6 ms): una sola pagina ne apriva
# centinaia. Il thread del threadpool la conserva fra le richieste.
_LOCAL = threading.local()


def _open_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(settings.db_path)
    # Il busy timeout evita "database is locked" quando piu' richieste del
    # threadpool scrivono insieme. WAL e' persistente nel file: lo imposta init_db.
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("PRAGMA foreign_keys = ON")
    # Con WAL, NORMAL non rischia di corrompere il file: una mancanza di corrente
    # puo' perdere solo gli ultimi commit. Toglie un fsync a ogni commit, che
    # sull'SSD del Raspberry e' il costo maggiore delle scritture piccole.
    connection.execute("PRAGMA synchronous = NORMAL")
    # Dopo un import grande o un backup il WAL restava alla dimensione massima.
    connection.execute("PRAGMA journal_size_limit = 67108864")
    connection.row_factory = sqlite3.Row
    return connection


def file_identity() -> tuple[str, int, int] | None:
    try:
        stat = os.stat(settings.db_path)
    except OSError:
        return None
    return (str(settings.db_path), stat.st_dev, stat.st_ino)


def _thread_connection() -> sqlite3.Connection:
    # Un altro percorso o un file sostituito (ripristino, test) non riusano
    # mai la connessione al file precedente.
    identity = file_identity()
    cached = getattr(_LOCAL, "cached", None)
    if cached is not None and cached[0] == identity and identity is not None:
        return cached[1]
    if cached is not None:
        cached[1].close()
    connection = _open_connection()
    _LOCAL.cached = (file_identity(), connection)
    return connection


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    active = _ACTIVE.get()
    if active is not None:
        # Siamo dentro una transaction(): si riusa la stessa connessione e NON
        # si committa qui — commit e rollback appartengono a transaction().
        # E' anche cio' che rende visibili le riletture post-INSERT (stessa
        # connessione = si vedono le proprie scritture non ancora committate).
        yield active
        return
    if getattr(_LOCAL, "depth", 0):
        # Blocco annidato nello stesso thread: commit e rollback restano al
        # blocco esterno, come per transaction().
        yield _LOCAL.cached[1]
        return
    connection = _thread_connection()
    _LOCAL.depth = 1
    try:
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        _LOCAL.depth = 0


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """Unit-of-work: un solo COMMIT alla fine, ROLLBACK su qualunque eccezione.

    Tutte le get_connection() eseguite dentro il blocco condividono questa
    connessione. Serve alle operazioni logiche che scrivono su piu' tabelle
    (un giroconto, un'operazione di portafoglio con posizioni e movimento
    derivato): senza, ogni scrittura committava per conto suo e un errore a
    meta' lasciava dati monchi. Un blocco annidato partecipa alla transazione
    esterna invece di aprirne una seconda.
    """
    # IMMEDIATE prende subito il lock di scrittura: un altro scrittore
    # aspetta il busy_timeout invece di fallire a meta' transazione.
    with _unit_of_work("BEGIN IMMEDIATE") as connection:
        yield connection


@contextmanager
def read_snapshot() -> Iterator[sqlite3.Connection]:
    """Letture coerenti fra loro, senza il lock di scrittura.

    In WAL una transazione differita vede per tutte le letture lo stesso istante
    del database e non ferma gli scrittori: serve ai calcoli lunghi che devono
    leggere piu' tabelle in modo coerente. query_only trasforma in errore una
    scrittura capitata dentro per sbaglio. Dentro una transaction() partecipa a
    quella.
    """
    with _unit_of_work("BEGIN DEFERRED", read_only=True) as connection:
        yield connection


@contextmanager
def _unit_of_work(
    begin: str, *, read_only: bool = False
) -> Iterator[sqlite3.Connection]:
    active = _ACTIVE.get()
    if active is not None:
        yield active
        return
    connection = _open_connection()
    # Disattiva la gestione implicita delle transazioni del modulo sqlite3:
    # BEGIN/COMMIT/ROLLBACK sono espliciti e nostri.
    connection.isolation_level = None
    if read_only:
        connection.execute("PRAGMA query_only = ON")
    token = _ACTIVE.set(connection)
    try:
        connection.execute(begin)
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        _ACTIVE.reset(token)
        connection.close()


@contextmanager
def migration_connection() -> Iterator[sqlite3.Connection]:
    """La connessione delle migrazioni, con BEGIN e COMMIT a carico del chiamante.

    Le get_connection() e transaction() chiamate dentro una migrazione la
    condividono, come dentro una transaction().
    """
    connection = _open_connection()
    connection.isolation_level = None
    token = _ACTIVE.set(connection)
    try:
        yield connection
    finally:
        _ACTIVE.reset(token)
        connection.close()


def optimize() -> None:
    """Aggiorna le statistiche del pianificatore dove servono.

    Senza statistiche SQLite sceglie gli indici a intuito. Con 0x10002 analizza
    anche le tabelle che questa connessione non ha ancora interrogato; il limite
    di analisi lo tiene nell'ordine dei millisecondi anche su tabelle grandi.
    """
    try:
        with get_connection() as connection:
            connection.execute("PRAGMA analysis_limit = 400")
            connection.execute("PRAGMA optimize = 0x10002")
    except sqlite3.Error:
        # Solo statistiche: non devono fermare ne' l'avvio ne' l'arresto.
        pass
