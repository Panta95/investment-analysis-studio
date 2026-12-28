from __future__ import annotations

import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from app.core.config import settings
from app.db.connection import get_connection, migration_connection, transaction
from app.db.history import cleanup_all

__all__ = ["SCHEMA_VERSION", "init_db"]

# Lo schema alla versione 62, in un solo file: un database nuovo nasce da qui.
# Le migrazioni 001-062 sono state ritirate (001-049 con la 0.44.0, 050-062 con
# la 0.59.0): un database piu' vecchio si apre prima con la 0.58.x, che lo porta
# alla 62.
_BASELINE = Path(__file__).with_name("schema_v62.sql")
_BASELINE_VERSION = 62
#: L'ultima versione dell'app che sa aggiornare un database sotto la baseline.
_UPGRADE_WITH = "0.58.x"


def init_db() -> None:
    # Prima anche del PRAGMA journal_mode della connessione ordinaria: un binario
    # non deve scrivere su un database che non sa aggiornare, futuro o troppo vecchio.
    if settings.db_path.exists():
        connection = sqlite3.connect(
            settings.db_path.resolve().as_uri() + "?mode=ro", uri=True
        )
        try:
            _check_schema_version(connection)
        finally:
            connection.close()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with get_connection() as connection:
        # WAL consente letture concorrenti alle scritture; resta nel file.
        connection.execute("PRAGMA journal_mode = WAL")
        _check_schema_version(connection)
        if _is_empty(connection):
            # executescript chiude la transazione aperta e poi esegue il testo:
            # BEGIN e COMMIT espliciti rendono atomica anche la versione.
            connection.executescript(
                f"BEGIN IMMEDIATE;\n{_BASELINE.read_text(encoding='utf-8')}\n"
                f"PRAGMA user_version = {_BASELINE_VERSION};\nCOMMIT;"
            )
    _run_migrations()
    with transaction() as connection:
        cleanup_all(connection)


def _is_empty(connection: sqlite3.Connection) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
        ).fetchone()
        is None
    )


def _latest_version() -> int:
    return _BASELINE_VERSION + len(_MIGRATIONS)


def _check_schema_version(connection: sqlite3.Connection) -> int:
    current = int(connection.execute("PRAGMA user_version").fetchone()[0])
    latest = _latest_version()
    if current > latest:
        raise RuntimeError(
            f"Schema database {current} più recente della versione supportata "
            f"({latest}). Avvia una versione compatibile dell'app oppure "
            "ripristina il backup precedente all'aggiornamento in una directory separata."
        )
    if current < _BASELINE_VERSION and not _is_empty(connection):
        raise RuntimeError(
            f"Schema database {current} troppo vecchio per questa versione dell'app "
            f"(serve almeno lo schema {_BASELINE_VERSION}). Aprilo prima con la "
            f"{_UPGRADE_WITH}, che lo aggiorna, poi passa a questa versione."
        )
    return current


# Ogni funzione porta il database dalla versione v-1 alla versione v, con
# v = _BASELINE_VERSION + posizione nell'elenco (da 1). Aggiungi in coda, non
# riordinare mai. Una migrazione esegue con execute, non con executescript, per
# non chiudere la transazione in cui gira.


def _migration_063_drop_api_token_scope(connection: sqlite3.Connection) -> None:
    """Toglie api_tokens.scope: dal giro A1 (0.57.0) un token vale per le aree di
    api_token_areas, e la colonna, che ammetteva solo 'crypto', non si leggeva piu'."""
    connection.execute("ALTER TABLE api_tokens DROP COLUMN scope")


def _migration_064_api_token_diagnostics_area(connection: sqlite3.Connection) -> None:
    """Aggiunge l'area 'diagnostica' al vincolo di api_token_areas.

    SQLite non cambia un CHECK sul posto: la tabella si ricostruisce. Nessuna
    tabella punta a api_token_areas, quindi niente cascate da evitare.
    """
    connection.execute(
        """CREATE TABLE api_token_areas_new (
            token_id TEXT NOT NULL REFERENCES api_tokens(id) ON DELETE CASCADE,
            area TEXT NOT NULL CHECK (area IN (
                'patrimonio', 'import', 'strumenti', 'analisi', 'fisco', 'cripto',
                'diagnostica'
            )),
            access TEXT NOT NULL CHECK (access IN ('read', 'write')),
            PRIMARY KEY (token_id, area)
        )"""
    )
    connection.execute(
        "INSERT INTO api_token_areas_new (token_id, area, access)"
        " SELECT token_id, area, access FROM api_token_areas"
    )
    connection.execute("DROP TABLE api_token_areas")
    connection.execute("ALTER TABLE api_token_areas_new RENAME TO api_token_areas")


def _migration_065_portfolio_import_settings(connection: sqlite3.Connection) -> None:
    """Le scelte d'importazione di un portafoglio: per ora se ignorare i giri
    interni fra depositi. Una riga solo per i portafogli che ne hanno."""
    connection.execute(
        """CREATE TABLE portfolio_import_settings (
            portfolio_id TEXT PRIMARY KEY
                REFERENCES portfolios(id) ON DELETE CASCADE,
            ignore_internal_transfers INTEGER NOT NULL DEFAULT 0
                CHECK (ignore_internal_transfers IN (0, 1)),
            updated_at TEXT NOT NULL
        )"""
    )


def _rebuild_table(connection: sqlite3.Connection, table: str, transform) -> None:
    """Ricostruisce una tabella con la sua CREATE trasformata, dati e indici compresi.

    È la procedura di SQLite per cambiare un vincolo: tabella nuova, copia,
    DROP della vecchia, RENAME della nuova, indici ricreati. Va eseguita con le
    chiavi esterne spente (_WITHOUT_FOREIGN_KEYS), perché il DROP non propaghi
    le cascate alle tabelle che la referenziano.
    """
    sql = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()[0]
    changed = transform(sql)
    if changed == sql:
        raise RuntimeError(
            f"Migrazione: la tabella {table} non contiene il vincolo atteso."
        )
    temporary = f"{table}__nuova"
    header = re.compile(
        r'^\s*CREATE TABLE\s+"?' + re.escape(table) + r'"?', re.IGNORECASE
    )
    created, count = header.subn(f'CREATE TABLE "{temporary}"', changed, count=1)
    if count != 1:
        raise RuntimeError(f"Migrazione: intestazione di {table} non riconosciuta.")
    indexes = [
        row[0]
        for row in connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ?"
            " AND sql IS NOT NULL",
            (table,),
        )
    ]
    connection.execute(created)
    connection.execute(f'INSERT INTO "{temporary}" SELECT * FROM "{table}"')
    connection.execute(f'DROP TABLE "{table}"')
    connection.execute(f'ALTER TABLE "{temporary}" RENAME TO "{table}"')
    for index in indexes:
        connection.execute(index)


#: Le categorie dei portafogli prima e dopo la migrazione 66, come le scrivono
#: i vincoli (con e senza spazi).
_CATEGORIES_62 = ("equity", "bonds", "diversifiers", "commodities", "tactical", "cash")


def _migration_066_certificates_category(connection: sqlite3.Connection) -> None:
    """Aggiunge la categoria 'certificates' ai vincoli delle quattro tabelle che
    conservano categorie; le schede di certificati senza categoria predefinita
    ricevono questa."""

    def add_category(sql: str) -> str:
        for separator in (",", ", "):
            old = separator.join(f"'{c}'" for c in _CATEGORIES_62)
            sql = sql.replace(old, old + f"{separator}'certificates'")
        return sql

    for table in (
        "instrument_cards",
        "portfolio_categories",
        "portfolio_state_rows",
        "portfolio_equivalent_categories",
    ):
        _rebuild_table(connection, table, add_category)
    connection.execute(
        "UPDATE instrument_cards SET default_category = 'certificates'"
        " WHERE instrument_type = 'certificate' AND default_category IS NULL"
    )


def _migration_067_currency_sections(connection: sqlite3.Connection) -> None:
    """Le sezioni in valuta di un conto e la valuta in cui si regola un'operazione.

    Una sezione è un conto a tutti gli effetti (saldo, movimenti, cambio), figlio
    del conto principale: il conto multivaluta di un intermediario ne ha una per
    valuta. Un'operazione regolata in dollari muove la sezione in dollari, e
    settlement_amount è il suo flusso in quella valuta; NULL quando si regola in
    euro, dove il flusso resta amount_eur.
    """
    connection.execute(
        "ALTER TABLE accounts ADD COLUMN parent_account_id TEXT REFERENCES accounts(id)"
    )
    connection.execute(
        "CREATE UNIQUE INDEX idx_accounts_section_currency"
        " ON accounts(parent_account_id, currency)"
        " WHERE parent_account_id IS NOT NULL"
    )
    connection.execute(
        "ALTER TABLE portfolio_transactions"
        " ADD COLUMN settlement_currency TEXT NOT NULL DEFAULT 'EUR'"
    )
    connection.execute(
        "ALTER TABLE portfolio_transactions ADD COLUMN settlement_amount REAL"
    )


def _migration_068_account_stamp_duty(connection: sqlite3.Connection) -> None:
    """Il bollo di un conto, per la stima dei prossimi addebiti.

    stamp_duty_period dice ogni quanto la banca addebita il bollo sui titoli
    (0,20% annuo del controvalore dei portafogli collegati): 'none' spegne la
    stima, ed è il default, così nessun conto esistente cambia. stamp_duty_fixed
    è la quota fissa annua del conto corrente (34,20 € con giacenza media oltre
    5.000 €), ripartita sui giorni del periodo.
    """
    connection.execute(
        "ALTER TABLE accounts ADD COLUMN stamp_duty_period TEXT NOT NULL DEFAULT 'none'"
        " CHECK (stamp_duty_period IN ('none', 'quarterly', 'semiannual', 'annual'))"
    )
    connection.execute(
        "ALTER TABLE accounts ADD COLUMN stamp_duty_fixed REAL NOT NULL DEFAULT 0"
        " CHECK (stamp_duty_fixed >= 0)"
    )


def _migration_069_api_token_open_until(connection: sqlite3.Connection) -> None:
    """L'apertura dell'accesso passa dall'utente al singolo token.

    Ogni token ancora valido riceve l'apertura che aveva il suo autore, così
    l'aggiornamento non apre e non chiude niente; poi la colonna dell'utente
    se ne va.
    """
    connection.execute("ALTER TABLE api_tokens ADD COLUMN open_until TEXT")
    connection.execute(
        """UPDATE api_tokens SET open_until = (
               SELECT u.api_access_open_until FROM users u
               WHERE u.id = api_tokens.user_id
           )
           WHERE revoked_at IS NULL"""
    )
    connection.execute("ALTER TABLE users DROP COLUMN api_access_open_until")


def _migration_070_fund_document_tax(connection: sqlite3.Connection) -> None:
    """La fiscalità di un fondo come la scrive la contabile della banca.

    taxable_share è il LIE di un rimborso o di un provento, la quota imponibile
    in percentuale (100 per un fondo senza titoli di Stato); generated_loss è la
    minus che la banca ha generato col rimborso (perdita pesata e commissioni).
    Lo zainetto li usa al posto del profilo della scheda per quell'operazione.
    NULL quando non c'è un documento, cioè per tutte le operazioni esistenti.
    """
    connection.execute(
        "ALTER TABLE portfolio_transactions ADD COLUMN taxable_share REAL"
        " CHECK (taxable_share IS NULL OR (taxable_share >= 0 AND taxable_share <= 100))"
    )
    connection.execute(
        "ALTER TABLE portfolio_transactions ADD COLUMN generated_loss REAL"
        " CHECK (generated_loss IS NULL OR generated_loss >= 0)"
    )


def _migration_071_balanced_category(connection: sqlite3.Connection) -> None:
    """Aggiunge la categoria 'balanced' (Bilanciati) ai vincoli delle quattro
    tabelle che conservano categorie, dopo 'certificates' aggiunta dalla 66.
    Nessuna scheda la riceve da sola: un fondo misto la sceglie chi lo usa."""

    def add_category(sql: str) -> str:
        for separator in (",", ", "):
            old = separator.join(f"'{c}'" for c in (*_CATEGORIES_62, "certificates"))
            sql = sql.replace(old, old + f"{separator}'balanced'")
        return sql

    for table in (
        "instrument_cards",
        "portfolio_categories",
        "portfolio_state_rows",
        "portfolio_equivalent_categories",
    ):
        _rebuild_table(connection, table, add_category)


def _migration_072_card_fixed_yield(connection: sqlite3.Connection) -> None:
    """Il rendimento fisso di una scheda, in % annuo, da cui si calcolano i prezzi
    di uno strumento senza fonte (una polizza a gestione separata). NULL su tutte
    le schede esistenti: nessuna cambia."""
    connection.execute(
        "ALTER TABLE instrument_cards ADD COLUMN fixed_yield REAL"
        " CHECK (fixed_yield IS NULL OR (fixed_yield > -100 AND fixed_yield <= 100))"
    )


_MIGRATIONS: list[Callable[[sqlite3.Connection], None]] = [
    _migration_063_drop_api_token_scope,
    _migration_064_api_token_diagnostics_area,
    _migration_065_portfolio_import_settings,
    _migration_066_certificates_category,
    _migration_067_currency_sections,
    _migration_068_account_stamp_duty,
    _migration_069_api_token_open_until,
    _migration_070_fund_document_tax,
    _migration_071_balanced_category,
    _migration_072_card_fixed_yield,
]

#: La versione dello schema che questo codice scrive e sa leggere.
SCHEMA_VERSION = _latest_version()

# Una migrazione che ricostruisce una tabella con chiavi esterne in ingresso
# (CREATE nuova, copia, DROP, RENAME) propagherebbe le cascate ai figli. SQLite
# ignora PRAGMA foreign_keys dentro una transazione: per le versioni elencate qui
# i vincoli si spengono prima di aprirla, e si ricontrollano prima del COMMIT.
_WITHOUT_FOREIGN_KEYS: set[int] = {66, 71}


def _run_migrations() -> None:
    """Applica le migrazioni non ancora eseguite, in ordine.

    La versione vive in 'PRAGMA user_version', che SQLite conserva nel file: non
    serve una tabella dedicata. Un database nuovo parte dalla baseline.

    Ogni migrazione e il suo user_version stanno in una sola transazione: un
    arresto a meta' lascia il database alla versione precedente, intatto.
    """
    with migration_connection() as connection:
        current = _check_schema_version(connection)
        pending = _MIGRATIONS[current - _BASELINE_VERSION :]
        for index, migration in enumerate(pending, start=current + 1):
            without_keys = index in _WITHOUT_FOREIGN_KEYS
            if without_keys:
                connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute("BEGIN IMMEDIATE")
            try:
                before = _foreign_key_violations(connection) if without_keys else None
                migration(connection)
                if before is not None:
                    _require_no_new_violations(connection, before, index)
                # PRAGMA non accetta parametri: 'index' e' un intero controllato da noi.
                connection.execute(f"PRAGMA user_version = {index}")
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            finally:
                if without_keys:
                    connection.execute("PRAGMA foreign_keys = ON")


def _foreign_key_violations(connection: sqlite3.Connection) -> Counter:
    # Per tabella e tabella madre, non per rowid: una ricostruzione cambia i rowid.
    return Counter(
        (row[0], row[2]) for row in connection.execute("PRAGMA foreign_key_check")
    )


def _require_no_new_violations(
    connection: sqlite3.Connection, before: Counter, index: int
) -> None:
    """Con i vincoli spenti nessuno li controlla: lo si fa prima del COMMIT.

    Le violazioni gia' presenti in un database vecchio non bloccano
    l'aggiornamento; quelle nuove si', perche' le avrebbe create la migrazione.
    """
    added = _foreign_key_violations(connection) - before
    if added:
        raise RuntimeError(
            f"La migrazione {index} violerebbe chiavi esterne: "
            + ", ".join(f"{table} -> {parent}" for table, parent in sorted(added))
        )
