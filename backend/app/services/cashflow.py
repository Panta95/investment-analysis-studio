"""Dove vanno i soldi: entrate, uscite e quanto resta.

Tutta la difficolta' di questo modulo sta in una sola domanda: cosa NON e' una spesa.

Un giroconto sposta denaro fra due conti tuoi. Contarlo darebbe mille euro di uscite su
un conto e mille di entrate sull'altro, e il mese direbbe che hai incassato e speso una
cifra che non e' mai esistita. Un acquisto di titoli non e' una spesa: e' risparmio che
cambia forma, e metterlo nella torta accanto alla spesa del supermercato risponderebbe
alla domanda sbagliata. Un dividendo, invece, e' un'entrata vera, e come tale conta.

Il verso di ogni categoria e' dichiarato in services/categories.py: qui si somma, non si
decide. Ed e' bene che sia cosi', perche' la decisione e' la parte che si sbaglia.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.db.accounts import aggregate_by_category, aggregate_by_month
from app.schemas.accounts import (
    CashflowOverview,
    CategoryFlow,
    MonthlyFlow,
)
from app.services.accounts import AccountService
from app.services.categories import MOVEMENT_CATEGORIES, category_kind
from app.services.dates import shift_months
from app.services.fx import convert_to_eur

_LABELS = {category.value: category.label for category in MOVEMENT_CATEGORIES}
_UNCLASSIFIED = "Non classificato"


class CashflowService:
    def overview(
        self,
        user_id: str,
        date_from: date,
        date_to: date,
        account_id: str | None = None,
    ) -> CashflowOverview:
        rows = aggregate_by_category(
            user_id, date_from.isoformat(), date_to.isoformat(), account_id
        )
        month_rows = aggregate_by_month(
            user_id, date_from.isoformat(), date_to.isoformat(), account_id
        )

        missing: set[str] = set()
        income_by_category: dict[str | None, CategoryFlow] = {}
        expense_by_category: dict[str | None, CategoryFlow] = {}

        for row in rows:
            category = row.get("category")
            kind = _kind_of(category, row)
            if kind == "neutral":
                continue
            income = _to_eur(row.get("income"), row.get("currency"), missing)
            expense = _to_eur(row.get("expense"), row.get("currency"), missing)
            if income is None or expense is None:
                continue

            # Una categoria puo' avere movimenti nei due versi (un rimborso su una
            # spesa): finisce in entrambe le liste, con il suo verso. Il totale di una
            # voce non e' mai un saldo, e' un valore.
            if income:
                _accumulate(income_by_category, category, kind, income, row)
            if expense:
                _accumulate(expense_by_category, category, kind, expense, row)

        months = self._months(month_rows, date_from, date_to, missing)
        total_income = round(sum(item.total for item in income_by_category.values()), 2)
        total_expense = round(
            sum(item.total for item in expense_by_category.values()), 2
        )

        warnings: list[str] = []
        if missing:
            warnings.append(
                diagnostic_warning(
                    "cashflow.tassi_di_cambio_mancanti_i.92ff9b",
                    f"Tassi di cambio mancanti ({', '.join(sorted(missing))}): i movimenti "
                    "di quei conti sono esclusi dai totali. Aggiorna i cambi.",
                    entity_type="account",
                    entity_id=account_id,
                )
            )

        accounts = AccountService().list(user_id)
        return CashflowOverview(
            date_from=date_from.isoformat(),
            date_to=date_to.isoformat(),
            income=total_income,
            expense=total_expense,
            net=round(total_income - total_expense, 2),
            expense_by_category=_ranked(expense_by_category, total_expense),
            income_by_category=_ranked(income_by_category, total_income),
            months=months,
            accounts_total_balance=accounts.total_balance,
            warnings=[*warnings, *accounts.warnings],
        )

    def _months(
        self,
        rows: list[dict[str, Any]],
        date_from: date,
        date_to: date,
        missing: set[str],
    ) -> list[MonthlyFlow]:
        totals: dict[str, MonthlyFlow] = {}
        # I mesi senza movimenti devono essere una barra a zero, non un buco: un grafico
        # che salta i mesi vuoti comprime l'asse e fa sembrare continuo cio' che non lo e'.
        for month in _month_range(date_from, date_to):
            totals[month] = MonthlyFlow(month=month)

        for row in rows:
            if _kind_of(row.get("category"), row) == "neutral":
                continue
            month = str(row.get("month"))
            entry = totals.get(month)
            if entry is None:
                continue
            income = _to_eur(row.get("income"), row.get("currency"), missing)
            expense = _to_eur(row.get("expense"), row.get("currency"), missing)
            if income is None or expense is None:
                continue
            entry.income = round(entry.income + income, 2)
            entry.expense = round(entry.expense + expense, 2)

        for entry in totals.values():
            entry.net = round(entry.income - entry.expense, 2)
        return [totals[month] for month in sorted(totals)]


def _kind_of(category: Any, row: dict[str, Any]) -> str:
    """Il verso di una riga aggregata.

    Una categoria vuota non dice niente, ma l'importo si': un movimento non classificato
    resta comunque un'entrata o un'uscita, e buttarlo via perche' l'utente non ha scelto
    l'etichetta significherebbe far tornare i totali per finta.
    """
    if category:
        return category_kind(str(category))
    return "income" if float(row.get("income") or 0) > 0 else "expense"


def _accumulate(
    target: dict[str | None, CategoryFlow],
    category: Any,
    kind: str,
    amount: float,
    row: dict[str, Any],
) -> None:
    key = str(category) if category else None
    entry = target.get(key)
    if entry is None:
        entry = CategoryFlow(
            category=key,
            label=_LABELS.get(key or "", _UNCLASSIFIED),
            kind=kind,
        )
        target[key] = entry
    entry.total = round(entry.total + amount, 2)
    entry.movement_count += int(row.get("movements") or 0)


def _ranked(target: dict[str | None, CategoryFlow], total: float) -> list[CategoryFlow]:
    items = sorted(target.values(), key=lambda item: item.total, reverse=True)
    for item in items:
        item.share_pct = round(100 * item.total / total, 2) if total else 0.0
    return items


def _to_eur(value: Any, currency: Any, missing: set[str]) -> float | None:
    """Converte al cambio di OGGI, come fanno gia' i saldi in tutta l'app.

    Su un conto in valuta significa che una spesa di due anni fa e' valorizzata al cambio
    odierno: in senso stretto e' incoerente, ma e' la stessa convenzione dei saldi, e due
    convenzioni diverse per lo stesso euro sarebbero peggio di una imperfetta.
    """
    amount = float(value or 0)
    if not amount:
        return 0.0
    converted = convert_to_eur(amount, str(currency or "EUR"))
    if converted is None:
        missing.add(str(currency or "?"))
        return None
    return round(converted, 2)


def _month_range(date_from: date, date_to: date) -> list[str]:
    months: list[str] = []
    cursor = date(date_from.year, date_from.month, 1)
    last = date(date_to.year, date_to.month, 1)
    while cursor <= last and len(months) < 600:
        months.append(cursor.strftime("%Y-%m"))
        cursor = shift_months(cursor, 1)
    return months
