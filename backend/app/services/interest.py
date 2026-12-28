"""Gli interessi che la liquidita' matura, proposti e non imposti.

L'app non accredita niente da sola. Calcola l'interesse maturato su un periodo gia'
chiuso e te lo PROPONE; sei tu a confermarlo, correggendo l'importo se la banca ha fatto
di testa sua. E' lo stesso patto delle cedole obbligazionarie, ed e' il principio che
regge tutta l'app: nel saldo del conto entrano numeri veri, mai stime. Una stima che si
traveste da movimento e' peggio di un movimento mancante, perche' il saldo smette di
tornare con l'estratto conto e non si capisce piu' chi ha ragione.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.db.accounts import (
    get_account,
    insert_interest_dismissal,
    list_interest_dismissals,
    list_movements,
    list_movements_for_interest,
    require_account,
)
from app.schemas.accounts import InterestSuggestion, InterestSuggestionsResponse
from app.services.categories import INTEREST_CATEGORY
from app.services.dates import end_of_month, shift_months
from app.services.errors import NotFoundError

_STEP_MONTHS = {"monthly": 1, "quarterly": 3, "semiannual": 6, "annual": 12}

#: Quanti periodi generare al massimo, andando a ritroso: una rete di sicurezza contro
#: una data d'inizio assurda (o un fuso che fa viaggiare l'orologio).
_MAX_PERIODS = 240

#: Un accredito registrato in questa finestra intorno alla chiusura del periodo lo
#: soddisfa, e il periodo non viene piu' proposto.
#:
#: La finestra e' ASIMMETRICA, e non e' pignoleria: la banca accredita DOPO aver chiuso
#: il periodo, mai prima. Con una finestra simmetrica generosa, su periodicita' mensile
#: un accredito del 5 febbraio disterebbe poco sia dal 31 gennaio sia dal 28 febbraio, e
#: un solo movimento cancellerebbe due periodi -- uno dei quali resterebbe senza
#: interessi per sempre, in silenzio. E' il bug che questo codice avrebbe avuto copiando
#: alla lettera la finestra delle cedole, dove i periodi sono lunghi mesi e il problema
#: non si pone.
_MATCH_DAYS_BEFORE = 5
_MATCH_DAYS_AFTER = 25


def period_ends(step_months: int, start: date, today: date) -> list[date]:
    """Le chiusure di periodo gia' avvenute, dal periodo che contiene 'start'.

    I periodi seguono il calendario civile, non la data di apertura del conto: annuale =
    31 dicembre, semestrale = 30 giugno e 31 dicembre, trimestrale = fine di marzo,
    giugno, settembre e dicembre, mensile = fine di ogni mese. E' cosi' che capitalizzano
    le banche, ed e' l'unico modo perche' la proposta somigli all'estratto conto invece
    di litigarci.

    Si fermano a ieri: un periodo ancora aperto non ha maturato tutto, e proporlo
    significherebbe proporre un numero che domani sara' diverso.
    """
    ends: list[date] = []
    # Si parte dalla fine del mese di 'start' e si va avanti di step in step, tenendo
    # solo le chiusure che cadono su un multiplo del passo a partire da dicembre: e'
    # quello che ancora i trimestri a marzo/giugno/settembre/dicembre invece che al mese
    # in cui il conto e' stato aperto.
    current = end_of_month(start)
    while current.month % step_months != 0:
        current = end_of_month(shift_months(current, 1))

    for _ in range(_MAX_PERIODS):
        if current >= today:
            break
        ends.append(current)
        current = end_of_month(shift_months(current, step_months))
    return ends


def accrued_interest(
    opening_balance: float,
    movements: list[tuple[date, float]],
    start: date,
    end: date,
    annual_rate: float,
) -> tuple[float, float]:
    """Interesse lordo maturato fra due date, e giacenza media. Estremi inclusi.

    Si calcola sulla giacenza EFFETTIVA di ogni giorno, non su una media comoda: se il
    20 del mese versi diecimila euro, quei soldi rendono per i giorni che restano e non
    per tutto il mese. E' quello che fa la banca.

    Sono i "numeri" bancari: la somma di saldo x giorni. Si scorrono i tratti fra un
    movimento e il successivo invece dei singoli giorni -- stesso risultato, ma il costo
    dipende da quanti movimenti hai, non da quanto e' lungo il periodo.

    Interesse SEMPLICE, convenzione actual/365: nessuna capitalizzazione dentro il
    periodo. Su base annua lo scarto dal composto e' di qualche centesimo, e comunque il
    numero che finisce in cassa lo confermi tu leggendolo dall'estratto conto.

    Un saldo negativo non matura nulla: non calcoliamo interessi passivi, e proporre un
    accredito negativo sarebbe assurdo. Chi va in rosso lo scopre dalla banca, non da qui.
    """
    if end < start or annual_rate <= 0:
        return 0.0, 0.0

    # Saldo al giorno prima dell'inizio: e' da li' che parte il periodo.
    balance = opening_balance + sum(amount for day, amount in movements if day < start)

    inside = sorted(
        [(day, amount) for day, amount in movements if start <= day <= end],
        key=lambda item: item[0],
    )

    numbers = 0.0  # somma di saldo x giorni
    cursor = start
    for day, amount in inside:
        if day > cursor:
            days = (day - cursor).days
            numbers += max(balance, 0.0) * days
            cursor = day
        balance += amount

    # L'ultimo tratto, dall'ultimo movimento alla fine del periodo (estremo incluso).
    numbers += max(balance, 0.0) * ((end - cursor).days + 1)

    total_days = (end - start).days + 1
    gross = numbers * annual_rate / 100 / 365
    average_balance = numbers / total_days if total_days else 0.0
    return gross, average_balance


class InterestService:
    def suggestions(self, user_id: str, account_id: str) -> InterestSuggestionsResponse:
        account = require_account(account_id, user_id=user_id)

        rate = float(account.get("interest_rate") or 0)
        frequency = str(account.get("interest_frequency") or "")
        step_months = _STEP_MONTHS.get(frequency, 0)
        if rate <= 0 or not step_months:
            # Il conto non rende: e' il caso normale, e non e' un errore.
            return InterestSuggestionsResponse(results=[], total=0)

        movements = [
            (date.fromisoformat(day), amount)
            for day, amount in list_movements_for_interest(account_id)
        ]
        start = _interest_start(account)
        dismissed = list_interest_dismissals(account_id)
        paid = _interest_dates(account_id)
        opening = float(account.get("opening_balance") or 0)
        tax_rate = float(account.get("interest_tax_rate") or 0)
        today = date.today()

        results: list[InterestSuggestion] = []
        previous_end: date | None = None
        for period_end in period_ends(step_months, start, today):
            # Il periodo comincia il giorno dopo la chiusura precedente, ma mai prima
            # della data da cui il conto matura interessi: cosi' il primo periodo e'
            # naturalmente parziale (un rateo), senza bisogno di trattarlo a parte.
            period_start = max(
                start, previous_end + timedelta(days=1) if previous_end else start
            )
            previous_end = period_end
            if period_end < period_start:
                continue
            if period_end.isoformat() in dismissed:
                continue
            if any(
                -_MATCH_DAYS_BEFORE <= (day - period_end).days <= _MATCH_DAYS_AFTER
                for day in paid
            ):
                continue

            gross, average_balance = accrued_interest(
                opening, movements, period_start, period_end, rate
            )
            if gross <= 0.005:  # meno di mezzo centesimo: non e' un accredito
                continue

            gross = round(gross, 2)
            tax_amount = round(gross * tax_rate / 100, 2)
            results.append(
                InterestSuggestion(
                    account_id=account_id,
                    account_name=str(account.get("name") or ""),
                    currency=str(account.get("currency") or "EUR"),
                    period_start=period_start.isoformat(),
                    period_end=period_end.isoformat(),
                    days=(period_end - period_start).days + 1,
                    average_balance=round(average_balance, 2),
                    annual_rate=rate,
                    gross_amount=gross,
                    tax_rate=tax_rate,
                    tax_amount=tax_amount,
                    net_amount=round(gross - tax_amount, 2),
                )
            )

        results.sort(key=lambda item: item.period_end, reverse=True)
        return InterestSuggestionsResponse(results=results, total=len(results))

    def dismiss(self, user_id: str, account_id: str, period_end: date) -> None:
        if get_account(account_id, user_id=user_id) is None:
            raise NotFoundError("Conto non trovato.")
        insert_interest_dismissal(account_id, period_end.isoformat())


def _interest_start(account: dict[str, Any]) -> date:
    """Da quando il conto matura interessi.

    Senza una data esplicita si ripiega sulla creazione del conto. E' la scelta prudente:
    l'alternativa (il primo movimento) proporrebbe periodi anteriori all'esistenza del
    conto, e nessuna delle due indovina cosa vuole l'utente -- che infatti puo' dirlo.
    """
    raw = str(account.get("interest_start_date") or "").strip()
    if raw:
        return date.fromisoformat(raw)
    return date.fromisoformat(str(account["created_at"])[:10])


def _interest_dates(account_id: str) -> list[date]:
    """Le date in cui un interesse risulta gia' accreditato su questo conto."""
    rows, _ = list_movements(account_id, category=INTEREST_CATEGORY, limit=1000)
    return [date.fromisoformat(str(row["movement_date"])) for row in rows]
