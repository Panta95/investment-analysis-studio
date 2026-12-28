"""I prossimi addebiti di un conto: imposte già calcolate e bollo stimato.

Le imposte vengono dagli zainetti con gli addebiti automatici: le liquidazioni
ancora «da addebitare» sul conto (le plusvalenze del mese, che la banca addebita
a fine mese successivo). Il bollo è una stima, se il conto lo chiede: 0,20%
annuo del controvalore dei portafogli collegati, sul valore di oggi, più la
quota fissa del conto corrente, entrambi in proporzione ai giorni del periodo.
L'addebito del bollo arriva nei primi giorni del periodo dopo (Fineco: 7-9 del
mese). Nulla viene registrato: il bollo vero lo inserisce l'utente.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.db.accounts import get_account
from app.db.connection import get_connection
from app.schemas.accounts import (
    StampDutyEstimate,
    UpcomingCharge,
    UpcomingChargesResponse,
    UpcomingShortfall,
)
from app.services.accrued import is_target_business_day
from app.services.errors import NotFoundError

#: Bollo sui prodotti finanziari: 2 per mille annuo (art. 13 c. 2-ter Tariffa DPR 642/72).
SECURITIES_RATE = Decimal("0.002")
PERIOD_MONTHS = {"quarterly": 3, "semiannual": 6, "annual": 12}
PERIOD_LABELS = {"quarterly": "trimestre", "semiannual": "semestre", "annual": "anno"}
#: Il giorno del mese dopo la chiusura in cui il bollo di solito arriva.
DEBIT_DAY = 7
#: Nei primi giorni di un periodo il bollo del periodo prima può non essere
#: ancora arrivato: lo si mostra finché non compare un movimento di bollo.
GRACE_DAYS = 20
CENT = Decimal("0.01")


def money(value: Decimal) -> float:
    return float(value.quantize(CENT, rounding=ROUND_HALF_UP))


def period_bounds(day: date, period: str) -> tuple[date, date]:
    """Il periodo di addebito che contiene il giorno: trimestre, semestre o anno solare."""
    months = PERIOD_MONTHS[period]
    first_month = (day.month - 1) // months * months + 1
    start = date(day.year, first_month, 1)
    end_month = first_month + months
    end = (
        date(day.year + 1, 1, 1) if end_month > 12 else date(day.year, end_month, 1)
    ) - timedelta(days=1)
    return start, end


def expected_debit(end: date) -> date:
    """Il giorno stimato dell'addebito: il 7 del mese dopo, o il primo lavorativo seguente."""
    day = end + timedelta(days=DEBIT_DAY)
    while not is_target_business_day(day):
        day += timedelta(days=1)
    return day


def stamp_duty(
    period: str, start: date, end: date, securities_value: float, fixed: float
) -> StampDutyEstimate:
    days = (end - start).days + 1
    share = Decimal(days) / Decimal(365)
    securities = Decimal(str(securities_value)) * SECURITIES_RATE * share
    fixed_part = Decimal(str(fixed)) * share
    return StampDutyEstimate(
        period=period,
        start=start.isoformat(),
        end=end.isoformat(),
        days=days,
        securities_value=round(securities_value, 2),
        securities_amount=money(securities),
        fixed_amount=money(fixed_part),
        amount=money(securities + fixed_part),
        expected_date=expected_debit(end).isoformat(),
    )


def pending_taxes(user_id: str, account_id: str) -> tuple[list[dict[str, Any]], bool]:
    """Le liquidazioni da addebitare sul conto e se il conto ha addebiti automatici."""
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT w.values_json AS wallet, s.values_json AS settlement
            FROM tax_wallets w LEFT JOIN tax_settlements s ON s.wallet_id = w.id
            WHERE w.user_id = ? AND w.automatic = 1""",
            (user_id,),
        ).fetchall()
    automatic = any(
        json.loads(row["wallet"] or "{}").get("account_id") == account_id
        for row in rows
    )
    pending = []
    for row in rows:
        if not row["settlement"]:
            continue
        settlement = json.loads(row["settlement"])
        if (
            settlement.get("account_id") == account_id
            and settlement.get("status") == "pending"
            and not settlement.get("inline")
            and settlement.get("amount")
        ):
            pending.append(settlement)
    return pending, automatic


def _tax_label(settlement: dict[str, Any]) -> str:
    if settlement.get("kind") == "diverse":
        year, month = settlement["period"].split("-")
        return f"Imposta sulle plusvalenze di {month}/{year}"
    return "Imposta sui redditi di capitale"


def _stamp_duty_paid_since(account_id: str, day: date) -> bool:
    with get_connection() as connection:
        row = connection.execute(
            """SELECT 1 FROM account_movements WHERE account_id = ? AND movement_date >= ?
            AND amount < 0 AND lower(COALESCE(description, '')) LIKE '%bollo%' LIMIT 1""",
            (account_id, day.isoformat()),
        ).fetchone()
    return row is not None


def upcoming_charges(
    user_id: str,
    account_id: str,
    securities_value: float | None = None,
    today: date | None = None,
) -> UpcomingChargesResponse:
    """I prossimi addebiti del conto, in ordine di data, contro il saldo di oggi.

    `securities_value` è il controvalore in euro dei portafogli collegati: lo
    calcola chi chiama (la rotta), così qui non si rifà la valorizzazione.
    """
    account = get_account(account_id, user_id=user_id)
    if account is None:
        raise NotFoundError("Conto non trovato.")
    today = today or date.today()
    charges: list[UpcomingCharge] = []
    taxes, automatic = pending_taxes(user_id, account_id)
    for settlement in taxes:
        charges.append(
            UpcomingCharge(
                kind="tax",
                label=_tax_label(settlement),
                date=settlement["payment_date"],
                amount=round(float(settlement["amount"]), 2),
                detail="calcolata dallo zainetto",
            )
        )
    current = previous = None
    period = account.get("stamp_duty_period") or "none"
    if period != "none":
        fixed = float(account.get("stamp_duty_fixed") or 0)
        value = float(securities_value or 0)
        start, end = period_bounds(today, period)
        current = stamp_duty(period, start, end, value, fixed)
        if (today - start).days < GRACE_DAYS and not _stamp_duty_paid_since(
            account_id, start
        ):
            before_start, before_end = period_bounds(start - timedelta(days=1), period)
            previous = stamp_duty(period, before_start, before_end, value, fixed)
        for estimate, when in ((previous, "chiuso"), (current, "in corso")):
            if estimate is None or not estimate.amount:
                continue
            charges.append(
                UpcomingCharge(
                    kind="stamp_duty",
                    label=f"Bollo del {PERIOD_LABELS[period]} {when}",
                    date=estimate.expected_date,
                    amount=estimate.amount,
                    estimated=True,
                    detail=f"stima al {today.strftime('%d/%m/%Y')} sul valore di oggi",
                )
            )
    charges.sort(key=lambda charge: (charge.date, charge.kind))
    balance = round(float(account.get("balance") or 0), 2)
    shortfall = None
    running = Decimal(0)
    for charge in charges:
        running += Decimal(str(charge.amount))
        if running > Decimal(str(balance)):
            shortfall = UpcomingShortfall(
                date=charge.date, amount=money(running - Decimal(str(balance)))
            )
            break
    return UpcomingChargesResponse(
        charges=charges,
        total=money(sum((Decimal(str(c.amount)) for c in charges), Decimal(0))),
        balance=balance,
        shortfall=shortfall,
        stamp_duty=current,
        previous_stamp_duty=previous,
        automatic_tax=automatic,
    )
