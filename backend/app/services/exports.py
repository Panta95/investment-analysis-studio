"""Esportazione dei dati dell'utente: CSV per i fogli di calcolo, JSON completo.

L'export esce dal backend, non dal frontend: la pagina dei movimenti mostra una
pagina alla volta, e un CSV costruito da cio' che si vede sarebbe un estratto
spacciato per un registro. Le colonne sono quelle della UI; i valori restano
grezzi (date ISO, decimali col punto) come nell'export dell'analisi, perche'
un CSV si scrive per essere riletto, non solo guardato.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import UTC, date, datetime
from typing import Any

from app.schemas.accounts import Movement
from app.services.accounts import AccountService
from app.services.portfolios import PortfolioService
from app.services.real_portfolios import RealPortfolioService

#: Il limite massimo dell'endpoint di lista: l'export scorre a pagine con la
#: stessa funzione della UI invece di duplicare la query senza LIMIT.
_MOVEMENTS_PAGE = 500

#: Excel riconosce l'UTF-8 solo dal BOM: senza, "società" arriva storpiato.
_BOM = "﻿"

_TRANSACTION_HEADERS = [
    "data",
    "tipo",
    "strumento",
    "isin",
    "simbolo",
    "quantita",
    "rapporto_split",
    "prezzo",
    "valuta",
    "importo",
    # Nella valuta del titolo, come il prezzo: non ha una valuta propria.
    "rateo",
    "commissioni",
    "valuta_commissioni",
    "imposte",
    "valuta_imposte",
    "flusso_eur",
    "note",
]

_MOVEMENT_HEADERS = [
    "data",
    "importo",
    "ritenuta",
    "lordo",
    "saldo dopo",
    "categoria",
    "descrizione",
    "origine",
    "portafoglio",
]


def _slug(name: str) -> str:
    """Nome file ASCII: Content-Disposition non ammette di meglio senza escape."""
    ascii_name = (
        unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    )
    cleaned = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return cleaned or "senza-nome"


# Un foglio di calcolo esegue come formula una cella di testo che comincia cosi':
# le note e le descrizioni sono scritte dall'utente o arrivano dalle contabili.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _csv_text(headers: list[str], rows: list[list[Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(headers)
    writer.writerows([_csv_cell(value) for value in row] for row in rows)
    return _BOM + buffer.getvalue()


def _movement_origin(movement: Movement) -> str:
    """Da dove viene il movimento: a mano, da un'operazione, da un giroconto.

    Nel database e' implicito (transaction_id, transfer_group); nel CSV va detto,
    perche' chi riimporta altrove deve poter escludere i derivati senza indovinare.
    """
    if movement.transaction_id:
        return "operazione"
    if movement.tax_settlement_id:
        return "imposta"
    if movement.transfer_group:
        return "giroconto"
    return "manuale"


class ExportService:
    def __init__(self) -> None:
        self._accounts = AccountService()
        self._portfolios = PortfolioService()
        self._real_portfolios = RealPortfolioService()

    def transactions_csv(
        self,
        user_id: str,
        portfolio_id: str,
        *,
        query: str | None = None,
        card_id: str | None = None,
        transaction_type: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> tuple[str, str]:
        """(nome file, testo CSV) del registro operazioni, in ordine cronologico."""
        portfolio = self._portfolios.get(user_id, portfolio_id)
        listing = self._real_portfolios.list_transactions(
            user_id,
            portfolio_id,
            query=query,
            card_id=card_id,
            transaction_type=transaction_type,
            date_from=date_from,
            date_to=date_to,
        )
        rows = [self._transaction_row(t) for t in reversed(listing.results)]
        filename = f"operazioni-{_slug(portfolio.name)}-{date.today():%Y%m%d}.csv"
        return filename, _csv_text(_TRANSACTION_HEADERS, rows)

    def all_transactions_csv(self, user_id: str) -> tuple[str, str]:
        """Le operazioni di tutti i portafogli reali in un file, con la colonna del
        portafoglio in testa: per portafoglio, poi in ordine cronologico."""
        from app.db.portfolios import list_portfolios

        rows = []
        for portfolio in list_portfolios(user_id, kind="real"):
            listing = self._real_portfolios.list_transactions(
                user_id, str(portfolio["id"])
            )
            rows.extend(
                [portfolio["name"], *self._transaction_row(t)]
                for t in reversed(listing.results)
            )
        filename = f"operazioni-tutti-i-portafogli-{date.today():%Y%m%d}.csv"
        return filename, _csv_text(["portafoglio", *_TRANSACTION_HEADERS], rows)

    @staticmethod
    def _transaction_row(t) -> list[Any]:
        return [
            t.trade_date,
            t.type,
            t.card_name or t.card_id,
            t.isin,
            t.canonical_symbol,
            t.quantity,
            t.split_ratio,
            t.price,
            t.currency,
            t.amount,
            t.accrued_interest,
            t.fees,
            t.fees_currency,
            t.tax,
            t.tax_currency,
            t.amount_eur,
            t.note,
        ]

    def movements_csv(
        self,
        user_id: str,
        account_id: str,
        *,
        query: str | None = None,
        category: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        origin: str | None = None,
    ) -> tuple[str, str]:
        """CSV di tutti i movimenti corrispondenti, oltre la pagina visibile."""
        account = self._accounts.get(user_id, account_id)
        movements = self._all_movements(
            user_id,
            account_id,
            query=query,
            category=category,
            date_from=date_from,
            date_to=date_to,
            origin=origin,
        )
        rows = [
            [
                m.movement_date,
                m.amount,
                m.tax,
                m.gross,
                m.balance_after,
                m.category,
                m.description,
                _movement_origin(m),
                m.portfolio_name,
            ]
            for m in reversed(movements)
        ]
        filename = f"movimenti-{_slug(account.name)}-{date.today():%Y%m%d}.csv"
        return filename, _csv_text(_MOVEMENT_HEADERS, rows)

    def full_json(self, user_id: str, username: str) -> tuple[str, dict[str, Any]]:
        """Esportazione contabile personale, non un backup ripristinabile.

        Include conti/movimenti e portafogli/operazioni. Restano esclusi schede
        complete, prezzi anche manuali, snapshot anche importati, esclusioni,
        gruppi e analisi salvate. Il ripristino completo usa il backup SQLite.
        """
        accounts_payload: list[dict[str, Any]] = []
        for account in self._accounts.list(user_id).results:
            entry = account.model_dump(mode="json")
            entry["movimenti"] = [
                m.model_dump(mode="json")
                for m in reversed(self._all_movements(user_id, account.id))
            ]
            accounts_payload.append(entry)

        portfolios_payload: list[dict[str, Any]] = []
        for summary in self._portfolios.list(user_id).results:
            entry = self._portfolios.get(user_id, summary.id).model_dump(mode="json")
            if summary.kind == "real":
                listing = self._real_portfolios.list_transactions(user_id, summary.id)
                entry["operazioni"] = [
                    t.model_dump(mode="json") for t in reversed(listing.results)
                ]
            portfolios_payload.append(entry)

        payload = {
            "formato": 1,
            "esportato_il": datetime.now(UTC).isoformat(timespec="seconds"),
            "utente": username,
            "conti": accounts_payload,
            "portafogli": portfolios_payload,
        }
        filename = f"export-dati-{date.today():%Y%m%d}.json"
        return filename, payload

    def _all_movements(
        self,
        user_id: str,
        account_id: str,
        *,
        query: str | None = None,
        category: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        origin: str | None = None,
    ) -> list[Movement]:
        movements: list[Movement] = []
        offset = 0
        while True:
            page = self._accounts.list_movements(
                user_id,
                account_id,
                limit=_MOVEMENTS_PAGE,
                offset=offset,
                query=query,
                category=category,
                date_from=date_from,
                date_to=date_to,
                origin=origin,
            )
            movements.extend(page.results)
            offset += len(page.results)
            if offset >= page.total or not page.results:
                return movements
