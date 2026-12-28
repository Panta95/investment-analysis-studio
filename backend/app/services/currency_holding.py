"""La giacenza in valuta e la soglia dell'art. 67, comma 1-ter, del TUIR.

Le plusvalenze da cessione di valute estere rivenienti da depositi e conti
correnti sono redditi diversi solo se nel periodo d'imposta la giacenza
complessiva dei depositi e conti in valuta del contribuente, al cambio vigente
all'inizio del periodo, supera 51.645,69 euro (cento milioni di lire) per almeno
sette giorni lavorativi continui. Sotto soglia non sono tassabili.

Qui si verifica la soglia, anno per anno, sui conti in valuta registrati (sezioni
comprese): la giacenza di ogni giorno lavorativo è il saldo di fine giornata di
ciascun conto, al cambio dell'ultimo giorno disponibile non oltre il 1° gennaio,
sommato su tutte le valute. Le plusvalenze, se la soglia è superata, non si
calcolano: dipendono da come si interpretano prelievi e acquisti di titoli con la
valuta, e vanno valutate in dichiarazione.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from app.db.accounts import list_accounts, list_movements_for_interest
from app.schemas.accounts import CurrencyHoldingResponse, CurrencyHoldingYear
from app.services.fx import BASE_CURRENCY, get_rate_on, normalize_currency

#: Cento milioni di lire in euro.
THRESHOLD_EUR = 51_645.69
#: Giorni lavorativi continui sopra soglia che rendono tassabili le plusvalenze.
REQUIRED_DAYS = 7

_FIXED_HOLIDAYS = {
    (1, 1),
    (1, 6),
    (4, 25),
    (5, 1),
    (6, 2),
    (8, 15),
    (11, 1),
    (12, 8),
    (12, 25),
    (12, 26),
}


def _easter(year: int) -> date:
    """La Pasqua gregoriana (algoritmo anonimo, Meeus/Jones/Butcher)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month = (h + m - 7 * n + 114) // 31
    day = (h + m - 7 * n + 114) % 31 + 1
    return date(year, month, day)


def is_working_day(day: date) -> bool:
    """Lunedì-venerdì, escluse le festività nazionali e il lunedì dell'Angelo."""
    if day.weekday() >= 5 or (day.month, day.day) in _FIXED_HOLIDAYS:
        return False
    return day != _easter(day.year) + timedelta(days=1)


def currency_holding(
    user_id: str, today: date | None = None
) -> CurrencyHoldingResponse:
    today = today or date.today()
    accounts = [
        account
        for account in list_accounts(user_id)
        if (normalize_currency(account.get("currency")) or BASE_CURRENCY)
        != BASE_CURRENCY
    ]
    if not accounts:
        return CurrencyHoldingResponse(
            threshold_eur=THRESHOLD_EUR, required_days=REQUIRED_DAYS
        )

    series = []  # (valuta, saldo iniziale, [(giorno, importo)] in ordine)
    first_day = today
    for account in accounts:
        movements = [
            (date.fromisoformat(day), amount)
            for day, amount in list_movements_for_interest(str(account["id"]))
        ]
        if movements:
            first_day = min(first_day, movements[0][0])
        elif float(account.get("opening_balance") or 0):
            first_day = min(
                first_day, date.fromisoformat(str(account["created_at"])[:10])
            )
        series.append(
            (
                normalize_currency(account["currency"]),
                float(account.get("opening_balance") or 0),
                movements,
            )
        )

    years = []
    for year in range(first_day.year, today.year + 1):
        years.append(_year(year, series, today))
    return CurrencyHoldingResponse(
        threshold_eur=THRESHOLD_EUR,
        required_days=REQUIRED_DAYS,
        accounts=[str(account["name"]) for account in accounts],
        years=years,
    )


def _year(year: int, series, today: date) -> CurrencyHoldingYear:
    start = date(year, 1, 1)
    rates: dict[str, float] = {}
    missing: list[str] = []
    for currency in sorted({currency for currency, _, _ in series}):
        rate = get_rate_on(currency, start, start)
        if rate is None:
            missing.append(currency)
        else:
            rates[currency] = rate
    result = CurrencyHoldingYear(year=year, rates=rates, missing_rates=missing)
    if missing:
        return result

    # Il saldo di ciascun conto a inizio anno, poi giorno per giorno.
    balances = []
    pending = []
    for currency, opening, movements in series:
        before = opening + sum(amount for day, amount in movements if day < start)
        by_day: dict[date, float] = defaultdict(float)
        for day, amount in movements:
            if day.year == year:
                by_day[day] += amount
        balances.append([currency, before])
        pending.append(by_day)

    end = min(date(year, 12, 31), today)
    run_start = None
    run = best = 0
    day = start
    while day <= end:
        for entry, by_day in zip(balances, pending, strict=True):
            entry[1] += by_day.get(day, 0.0)
        if is_working_day(day):
            value = sum(balance * rates[currency] for currency, balance in balances)
            if value > result.peak_eur:
                result.peak_eur, result.peak_date = round(value, 2), day.isoformat()
            if value > THRESHOLD_EUR:
                run_start = run_start or day
                run += 1
                if run > best:
                    best = run
                if run == REQUIRED_DAYS and result.exceeded_from is None:
                    result.exceeded_from = run_start.isoformat()
                    result.exceeded_on = day.isoformat()
            else:
                run, run_start = 0, None
        day += timedelta(days=1)
    result.longest_run_days = best
    result.exceeded = result.exceeded_from is not None
    return result
