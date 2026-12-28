"""Le operazioni dell'API aperte a un token dell'assistente, per area.

Ogni operazione /api (metodo e modello del percorso) sta in un'area con il suo
tipo, oppure in «mai». La classificazione e' per operazione, non per metodo:
un POST che calcola senza salvare (un confronto, un'anteprima) e' una lettura,
e un DELETE che toglie solo una bozza di import e' una scrittura.

L'elenco e' chiuso: un'operazione che manca non si raggiunge con un token, e
test_api_token_areas fallisce finche' non la si classifica. Cosi' una rotta
nuova non si apre da sola.

Tipi:
- read: legge o calcola senza effetti; basta l'area in lettura;
- write: cambia dati, comprese le richieste ai fornitori che riempiono la
  cache condivisa; serve l'area in scrittura;
- delete: cancella; serve l'area in scrittura e il permesso di cancellare.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from typing import Literal

from starlette.routing import compile_path

Area = Literal[
    "patrimonio", "import", "strumenti", "analisi", "fisco", "cripto", "diagnostica"
]
Kind = Literal["read", "write", "delete"]
Access = Literal["read", "write"]

#: Le aree, nell'ordine in cui si mostrano.
AREAS: tuple[Area, ...] = (
    "patrimonio",
    "import",
    "strumenti",
    "analisi",
    "fisco",
    "cripto",
    "diagnostica",
)
AREA_LABELS: dict[str, str] = {
    "patrimonio": "Patrimonio",
    "import": "Import",
    "strumenti": "Strumenti",
    "analisi": "Analisi",
    "fisco": "Fisco",
    "cripto": "Cripto",
    "diagnostica": "Diagnostica",
}
#: L'area della diagnostica: il registro di errori e avvisi di tutta l'app, per
#: l'assistente che corregge il codice. Solo in lettura e solo con i permessi da
#: amministratore (le rotte chiedono l'amministratore); non sta nella griglia
#: delle aree ma ha un interruttore suo.
DIAGNOSTICS: Area = "diagnostica"
#: Le aree della griglia e la proposta alla creazione: il fisco in sola lettura.
DEFAULT_ACCESS: dict[Area, Access] = {
    "patrimonio": "write",
    "import": "write",
    "strumenti": "write",
    "analisi": "write",
    "fisco": "read",
    "cripto": "write",
}
_KINDS = frozenset({"read", "write", "delete"})


@dataclass(frozen=True)
class Operation:
    method: str
    path: str
    #: None: l'operazione non si apre mai con un token.
    area: Area | None
    kind: Kind | None


def operations() -> dict[tuple[str, str], Operation]:
    """Tutte le operazioni classificate, per (metodo, modello del percorso)."""
    return dict(_table())


def match(method: str, path: str) -> list[Operation]:
    """Le operazioni che possono servire questa richiesta.

    Di solito una. Un percorso come /api/cards/overview corrisponde anche a
    /api/cards/{card_id}: si restituiscono entrambe e chi autorizza le
    controlla tutte, cosi' non conta quale delle due FastAPI sceglie.
    Nessuna corrispondenza: un'operazione non classificata, da rifiutare.
    """
    segments = path.split("/")
    key = (method.upper(), segments[2] if len(segments) > 2 else "")
    return [
        operation for regex, operation in _index().get(key, ()) if regex.fullmatch(path)
    ]


@cache
def _table() -> tuple[tuple[tuple[str, str], Operation], ...]:
    rows: dict[tuple[str, str], Operation] = {}
    section: str | None = None
    for number, raw in enumerate(_OPERATIONS.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            if section != "mai" and section not in AREAS:
                raise ValueError(f"Area sconosciuta alla riga {number}: {section}")
            continue
        parts = line.split()
        if section is None:
            raise ValueError(f"Operazione fuori da un'area alla riga {number}")
        if section == "mai":
            if len(parts) != 2:
                raise ValueError(f"Riga {number}: in «mai» solo metodo e percorso")
            method, path = parts
            operation = Operation(method, path, None, None)
        else:
            if len(parts) != 3 or parts[2] not in _KINDS:
                raise ValueError(f"Riga {number}: serve metodo, percorso e tipo")
            method, path, kind = parts
            operation = Operation(method, path, section, kind)  # type: ignore[arg-type]
        if (method, path) in rows:
            raise ValueError(f"Operazione ripetuta alla riga {number}: {method} {path}")
        rows[(method, path)] = operation
    return tuple(rows.items())


@cache
def _index() -> dict[tuple[str, str], tuple[tuple[re.Pattern[str], Operation], ...]]:
    grouped: dict[tuple[str, str], list[tuple[re.Pattern[str], Operation]]] = {}
    for (method, path), operation in _table():
        regex, _, _ = compile_path(path)
        grouped.setdefault((method, path.split("/")[2]), []).append((regex, operation))
    return {key: tuple(value) for key, value in grouped.items()}


# Una riga per operazione: metodo, modello del percorso come nell'OpenAPI, tipo.
# Le eccezioni alla regola del prefisso e del metodo hanno un commento; i POST
# di anteprima, controllo, confronto e simulazione sono letture.
_OPERATIONS = """
[patrimonio]
GET    /api/accounts                                                     read
POST   /api/accounts                                                     write
POST   /api/accounts/transfers                                           write
DELETE /api/accounts/transfers/{transfer_group}                          delete
DELETE /api/accounts/{account_id}                                        delete
GET    /api/accounts/currency-holding                                    read
GET    /api/accounts/{account_id}                                        read
PATCH  /api/accounts/{account_id}                                        write
GET    /api/accounts/{account_id}/balance-history                        read
GET    /api/accounts/{account_id}/history                                read
POST   /api/accounts/{account_id}/interest-dismissals                    write
GET    /api/accounts/{account_id}/interest-suggestions                   read
GET    /api/accounts/{account_id}/movements                              read
POST   /api/accounts/{account_id}/movements                              write
GET    /api/accounts/{account_id}/movements/export                       read
DELETE /api/accounts/{account_id}/movements/{movement_id}                delete
PATCH  /api/accounts/{account_id}/movements/{movement_id}                write
GET    /api/accounts/{account_id}/overview                               read
GET    /api/accounts/{account_id}/upcoming-charges                       read
GET    /api/activity                                                     read
GET    /api/cashflow                                                     read
GET    /api/export/json                                                  read
GET    /api/history                                                      read
POST   /api/history/clear                                                write
POST   /api/history/redo                                                 delete  # puo' rifare o disfare una cancellazione
POST   /api/history/undo                                                 delete  # puo' rifare o disfare una cancellazione
GET    /api/models/overview                                              read
GET    /api/models/{portfolio_id}/usage                                  read
GET    /api/movement-categories                                          read
GET    /api/portfolio-groups                                             read
POST   /api/portfolio-groups                                             write
DELETE /api/portfolio-groups/{group_id}                                  delete
GET    /api/portfolio-groups/{group_id}                                  read
PATCH  /api/portfolio-groups/{group_id}                                  write
GET    /api/portfolio-groups/{group_id}/history                          read
GET    /api/portfolio-groups/{group_id}/overview                         read
GET    /api/portfolios                                                   read
POST   /api/portfolios                                                   write
DELETE /api/portfolios/{portfolio_id}                                    delete
GET    /api/portfolios/{portfolio_id}                                    read
PATCH  /api/portfolios/{portfolio_id}                                    write
GET    /api/portfolios/{portfolio_id}/accrued-interest                   read
GET    /api/portfolios/{portfolio_id}/attribution                        read
GET    /api/portfolios/{portfolio_id}/backtest                           read
GET    /api/portfolios/{portfolio_id}/bonds/{card_id}                    read
POST   /api/portfolios/{portfolio_id}/bonds/{card_id}/sale-preview       read
GET    /api/portfolios/{portfolio_id}/composition                        read
GET    /api/portfolios/{portfolio_id}/contribution                       read
GET    /api/portfolios/{portfolio_id}/coupon-suggestions                 read
POST   /api/portfolios/{portfolio_id}/coupon-suggestions/dismiss         write
GET    /api/portfolios/{portfolio_id}/entry-plan                         read
GET    /api/portfolios/{portfolio_id}/history                            read
GET    /api/portfolios/{portfolio_id}/organization                       read
PATCH  /api/portfolios/{portfolio_id}/organization                       write
GET    /api/portfolios/{portfolio_id}/performance                        read
GET    /api/portfolios/{portfolio_id}/rebalance                          read
POST   /api/portfolios/{portfolio_id}/regression                         read
GET    /api/portfolios/{portfolio_id}/transactions                       read
POST   /api/portfolios/{portfolio_id}/transactions                       write
GET    /api/portfolios/{portfolio_id}/transactions/export                read
DELETE /api/portfolios/{portfolio_id}/transactions/{transaction_id}      delete
PATCH  /api/portfolios/{portfolio_id}/transactions/{transaction_id}      write
GET    /api/real-portfolios/overview                                     read
GET    /api/real-portfolios/transactions/export                          read
GET    /api/reminders                                                    read
GET    /api/wealth/history                                               read
GET    /api/wealth/overview                                              read
[import]
DELETE /api/import-documents                                             delete
DELETE /api/import-documents/{document_id}                               delete
GET    /api/import-documents/{document_id}                               read
DELETE /api/import-rows/{row_id}                                         write  # toglie una riga della bozza, mai un'operazione registrata
PATCH  /api/import-rows/{row_id}                                         write
DELETE /api/imports/{batch_id}                                           write  # scarta una bozza: i dati registrati restano
GET    /api/imports/{batch_id}                                           read
POST   /api/imports/{batch_id}/aggregate                                 write
POST   /api/imports/{batch_id}/aggregate-orders                          write
POST   /api/imports/{batch_id}/commit                                    write
DELETE /api/portfolios/{portfolio_id}/imports                            write  # idem, tutte le bozze del portafoglio
GET    /api/portfolios/{portfolio_id}/imports                            read   # import sotto un portafoglio
GET    /api/portfolios/{portfolio_id}/import-settings                    read
PUT    /api/portfolios/{portfolio_id}/import-settings                    write
POST   /api/portfolios/{portfolio_id}/imports                            write  # carica il file: la bozza si legge in /imports/{id}
[strumenti]
GET    /api/cards                                                        read
POST   /api/cards                                                        write
POST   /api/cards/conflict-check                                         read
GET    /api/cards/overview                                               read
POST   /api/cards/preview                                                read
GET    /api/cards/search                                                 read
DELETE /api/cards/{card_id}                                              delete
GET    /api/cards/{card_id}                                              read
PATCH  /api/cards/{card_id}                                              write
POST   /api/cards/{card_id}/deletion-preview                             read
DELETE /api/cards/{card_id}/exposure                                     delete
PUT    /api/cards/{card_id}/exposure                                     write
POST   /api/cards/{card_id}/holdings/refresh                             write
GET    /api/cards/{card_id}/holdings/snapshots                           read
GET    /api/cards/{card_id}/holdings/snapshots/{snapshot_id}             read
POST   /api/cards/{card_id}/holdings/snapshots/{snapshot_id}/select      write
GET    /api/cards/{card_id}/market                                       read
POST   /api/cards/{card_id}/metadata/refresh                             write
GET    /api/cards/{card_id}/position                                     read
POST   /api/cards/{card_id}/prices/exclusions                            write
DELETE /api/cards/{card_id}/prices/exclusions/{provider}/{trade_date}    delete
POST   /api/cards/{card_id}/prices/manual                                write
DELETE /api/cards/{card_id}/prices/manual/{trade_date}                   delete
POST   /api/cards/{card_id}/prices/refresh                               write
GET    /api/cards/{card_id}/prices/series                                read
GET    /api/cards/{card_id}/prices/sources                               read
GET    /api/cards/{card_id}/private-note                                 read
PUT    /api/cards/{card_id}/private-note                                 write
GET    /api/cards/{card_id}/quote                                        read
POST   /api/cards/{card_id}/replacement                                  write
POST   /api/cards/{card_id}/replacement-preview                          read
GET    /api/cards/{card_id}/trade-history                                read
GET    /api/cards/{card_id}/usage                                        read
GET    /api/fx/rates                                                     read
POST   /api/fx/rates/refresh                                             write
GET    /api/instruments/equity-isin                                      read
POST   /api/instruments/holdings/compare                                 read
POST   /api/instruments/max-start                                        read
GET    /api/instruments/prices/coverage                                  read
GET    /api/instruments/search                                           read
POST   /api/portfolios/{portfolio_id}/prices/refresh                     write  # chiama i fornitori
POST   /api/refresh                                                      write
GET    /api/watchlists                                                   read
POST   /api/watchlists                                                   write
DELETE /api/watchlists/{watchlist_id}                                    delete
[analisi]
POST   /api/analysis/compare                                             read
GET    /api/cma                                                          read
POST   /api/cma/import                                                   write
POST   /api/cma/import/inspect                                           read
POST   /api/cma/import/preview                                           read
GET    /api/cma/{identifier}                                             read
GET    /api/construction/defaults                                        read
GET    /api/construction/mappings                                        read
POST   /api/construction/mappings                                        write
POST   /api/construction/models                                          write
GET    /api/construction/models/{identifier}                             read
POST   /api/construction/preview                                         read
GET    /api/construction/projects                                        read
POST   /api/construction/projects                                        write
DELETE /api/construction/projects/{identifier}                           delete
GET    /api/construction/projects/{identifier}                           read
PUT    /api/construction/projects/{identifier}                           write
GET    /api/construction/runs                                            read
POST   /api/construction/runs                                            write
DELETE /api/construction/runs/{identifier}                               delete
GET    /api/construction/runs/{identifier}                               read
POST   /api/construction/runs/{identifier}/cancel                        write
GET    /api/construction/runs/{identifier}/export                        read
GET    /api/equivalent-groups                                            read
POST   /api/equivalent-groups                                            write
DELETE /api/equivalent-groups/{group_id}                                 delete
GET    /api/equivalent-groups/{group_id}                                 read
PUT    /api/equivalent-groups/{group_id}                                 write
POST   /api/factor-analysis                                              read
POST   /api/factor-analysis/check                                        read
GET    /api/factor-analysis/configurations                               read
POST   /api/factor-analysis/configurations                               write
DELETE /api/factor-analysis/configurations/{identifier}                  delete
PUT    /api/factor-analysis/configurations/{identifier}                  write
POST   /api/factor-analysis/scenarios                                    read
GET    /api/factor-series                                                read
POST   /api/factor-series/import                                         write
POST   /api/factor-series/import/preview                                 read
GET    /api/factor-series/overview                                       read
POST   /api/factor-series/providers/{provider}/refresh                   write
DELETE /api/factor-series/{series_id}                                    delete
GET    /api/factor-series/{series_id}                                    read
GET    /api/portfolio-states                                             read
POST   /api/portfolio-states                                             write
DELETE /api/portfolio-states/{state_id}                                  delete
PUT    /api/portfolio-states/{state_id}                                  write
GET    /api/portfolio-states/{state_id}/plan                             read
GET    /api/portfolios/{portfolio_id}/target-comparison                  read   # confronto con l'obiettivo
GET    /api/portfolios/{portfolio_id}/target-proposal                    read   # proposta verso l'obiettivo
GET    /api/target-models                                                read
POST   /api/target-models                                                write
DELETE /api/target-models/{model_id}                                     delete
GET    /api/target-models/{model_id}                                     read
PUT    /api/target-models/{model_id}                                     write
[fisco]
GET    /api/cards/{card_id}/tax-profile                                  read   # profilo fiscale della scheda
PUT    /api/cards/{card_id}/tax-profile                                  write  # profilo fiscale della scheda
POST   /api/portfolios/{portfolio_id}/tax-preview                        read   # imposte di un'operazione, senza salvarla
GET    /api/tax-wallets                                                  read
POST   /api/tax-wallets                                                  write
DELETE /api/tax-wallets/{wallet_id}                                      delete
GET    /api/tax-wallets/{wallet_id}                                      read
PUT    /api/tax-wallets/{wallet_id}                                      write
POST   /api/tax-wallets/{wallet_id}/activate                             write
POST   /api/tax-wallets/{wallet_id}/activation-preview                   read
POST   /api/tax-wallets/{wallet_id}/reconstruct                          write
GET    /api/tax-wallets/{wallet_id}/scenarios                            read
POST   /api/tax-wallets/{wallet_id}/scenarios                            write
DELETE /api/tax-wallets/{wallet_id}/scenarios/{scenario_id}              delete
PUT    /api/tax-wallets/{wallet_id}/scenarios/{scenario_id}              write
PATCH  /api/tax-wallets/{wallet_id}/settlements/{settlement_id}          write
POST   /api/tax-wallets/{wallet_id}/simulate                             read
[cripto]
DELETE /api/crypto/addresses/{address_id}                                delete
PATCH  /api/crypto/addresses/{address_id}                                write
POST   /api/crypto/aliases                                               write
GET    /api/crypto/assets                                                read
POST   /api/crypto/assets                                                write
GET    /api/crypto/assets/search                                         read
DELETE /api/crypto/assets/{asset_id}                                     delete
GET    /api/crypto/assets/{asset_id}                                     read
PATCH  /api/crypto/assets/{asset_id}                                     write
GET    /api/crypto/assets/{asset_id}/logo                                read
POST   /api/crypto/assets/{asset_id}/prices/csv                          write
POST   /api/crypto/assets/{asset_id}/review                              write
POST   /api/crypto/balances/read                                         write
GET    /api/crypto/checks                                                read
GET    /api/crypto/cosmos/siblings                                       read
GET    /api/crypto/export                                                read
GET    /api/crypto/history                                               read
GET    /api/crypto/imports                                               read
POST   /api/crypto/imports                                               write
DELETE /api/crypto/imports/{batch_id}                                    write  # scarta una bozza del registro
GET    /api/crypto/imports/{batch_id}                                    read
PATCH  /api/crypto/imports/{batch_id}                                    write
POST   /api/crypto/imports/{batch_id}/assets                             write
POST   /api/crypto/imports/{batch_id}/commit                             write
POST   /api/crypto/imports/{batch_id}/undo                               delete
GET    /api/crypto/operations                                            read
POST   /api/crypto/operations                                            write
GET    /api/crypto/operations/options                                    read
GET    /api/crypto/operations/price                                      read
DELETE /api/crypto/operations/{operation_id}                             delete
GET    /api/crypto/operations/{operation_id}                             read
PUT    /api/crypto/operations/{operation_id}                             write
GET    /api/crypto/overview                                              read
POST   /api/crypto/prices/refresh                                        write
POST   /api/crypto/providers/check                                       write  # chiama i fornitori, come la diagnostica
GET    /api/crypto/reconcile                                             read
POST   /api/crypto/reconcile/compound                                    write
POST   /api/crypto/reconcile/explain                                     write
POST   /api/crypto/reconcile/reopen                                      write
GET    /api/crypto/tax                                                   read
GET    /api/crypto/tax/assets/{asset_id}                                 read
GET    /api/crypto/tax/cost                                              read
POST   /api/crypto/tax/impact                                            read
GET    /api/crypto/tax/years/{year}                                      read
POST   /api/crypto/tax/years/{year}/close                                write
GET    /api/crypto/tax/years/{year}/export                               read
POST   /api/crypto/tax/years/{year}/reopen                               delete
POST   /api/crypto/tokens/ignore                                         write
POST   /api/crypto/tokens/link                                           write
POST   /api/crypto/tokens/recognize                                      write
GET    /api/crypto/venues                                                read
POST   /api/crypto/venues                                                write
DELETE /api/crypto/venues/{venue_id}                                     delete
PATCH  /api/crypto/venues/{venue_id}                                     write
POST   /api/crypto/venues/{venue_id}/addresses                           write
PUT    /api/crypto/venues/{venue_id}/balances                            write
PUT    /api/crypto/venues/{venue_id}/containers                          write
DELETE /api/crypto/venues/{venue_id}/containers/{from_year}              delete
POST   /api/crypto/venues/{venue_id}/link                                write
[diagnostica]
# Solo letture, e le rotte chiedono comunque i permessi da amministratore.
GET    /api/admin/diagnostics/events                                     read
GET    /api/admin/diagnostics/export                                     read
GET    /api/admin/diagnostics/issues                                     read
GET    /api/admin/diagnostics/runtime-tests                              read
GET    /api/admin/diagnostics/runtime-tests/catalog                      read
GET    /api/admin/diagnostics/runtime-tests/{run_id}                     read
GET    /api/admin/diagnostics/runtime-tests/{run_id}/export              read
GET    /api/admin/diagnostics/status                                     read
[mai]
# Sessione, password, token, utenti, profili, amministrazione, debug e prove
# della diagnostica,
# presenza e sessione Morningstar: solo dal browser.
GET    /api/admin/automation
PUT    /api/admin/automation
GET    /api/admin/automation/runs
GET    /api/admin/backups
POST   /api/admin/backups
PUT    /api/admin/backups/automatic
PUT    /api/admin/backups/folder
POST   /api/admin/backups/folder/check
GET    /api/admin/backups/{filename}
POST   /api/admin/diagnostics/debug
POST   /api/admin/diagnostics/runtime-tests
POST   /api/admin/diagnostics/runtime-tests/{run_id}/cancel
POST   /api/auth/acting
POST   /api/auth/login
POST   /api/auth/logout
GET    /api/auth/me
PATCH  /api/auth/me
POST   /api/auth/me/seen-version
POST   /api/auth/password
GET    /api/auth/session
GET    /api/auth/sessions
POST   /api/auth/sessions/logout-others
DELETE /api/auth/sessions/{session_id}
POST   /api/auth/setup
GET    /api/assistant-access/users                                             # vista dell'amministratore
POST   /api/assistant-access/users/{user_id}/pause
DELETE /api/assistant-access/users/{user_id}/tokens/{token_id}
GET    /api/auth/tokens
POST   /api/auth/tokens
POST   /api/auth/tokens/pause
PUT    /api/auth/tokens/{token_id}/access
DELETE /api/auth/tokens/{token_id}
PUT    /api/crypto/venues/{venue_id}/credentials                                # chiavi degli exchange: solo dal browser
POST   /api/diagnostics/client-events
GET    /api/health
GET    /api/morningstar/session
POST   /api/morningstar/session/refresh
POST   /api/presence
GET    /api/profiles
POST   /api/profiles
GET    /api/profiles/overview
DELETE /api/profiles/{profile_id}
PATCH  /api/profiles/{profile_id}
GET    /api/users
POST   /api/users
DELETE /api/users/{user_id}
PATCH  /api/users/{user_id}
DELETE /api/users/{user_id}/sessions
"""
