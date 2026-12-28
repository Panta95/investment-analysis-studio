"""Il rateo d'interesse di un'obbligazione, alla data di un'operazione.

Chi compra a meta' periodo cedolare anticipa a chi vende la cedola gia'
maturata. Quel numero e' sull'eseguito del broker, ma la scheda ne sa abbastanza
da calcolarlo: cedola, frequenza, scadenza e convenzione di calcolo. Proporlo
risparmia una ricerca a ogni acquisto; il numero vero resta quello pagato, e
vince sempre.

La formula e' stata verificata contro il rateo che Borsa Italiana pubblica ogni
giorno sulla scheda del titolo -- un oracolo indipendente, che vale piu' di dieci
esempi scritti da chi ha scritto anche la formula. Su tre titoli con convenzioni e
periodicita' diverse coincide alla quinta cifra decimale.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from app.core.application_warnings import diagnostic_warning, warning_entity
from app.services.dates import shift_months

#: Quanti mesi separano due stacchi.
COUPON_STEP_MONTHS = {"annual": 12, "semiannual": 6, "quarterly": 3}

#: Quante volte si cammina all'indietro dalla scadenza prima di arrendersi. Un
#: secolo di cedole trimestrali sta comodamente dentro.
_MAX_PERIODS = 500

#: Regolamento a due giorni lavorativi (CSDR), verificato su una contabile
#: Fineco: BTP acquistato il 01/04/2025, valuta 03/04, rateo 15,08 su 2.000
#: nominali al 3,5% = 78 giorni su 181. Con T+1 sarebbe stato 14,89.
SETTLEMENT_BUSINESS_DAYS = 2
#: Dall'11 ottobre 2027 i mercati UE passano a T+1 (modifica al CSDR).
_T_PLUS_ONE_FROM = date(2027, 10, 11)


@dataclass(frozen=True)
class AccruedInterest:
    """Il rateo e cio' che serve per fidarsene o correggerlo."""

    amount: float
    #: Su quale nominale, per rifare il conto a mente.
    quantity: float
    #: Da quando matura e fino a quando: le due date che delimitano il periodo.
    period_start: str
    period_end: str
    #: Giorni maturati alla data di regolamento.
    days_accrued: int
    #: La data a cui il rateo e' conteggiato: non quella dell'ordine.
    value_date: str
    day_count_convention: str
    warnings: list[str]


def accrued_interest(
    card: dict[str, Any],
    trade_date: date,
    quantity: float,
) -> AccruedInterest | None:
    """Il rateo maturato su 'quantity' di nominale, nella valuta della scheda.

    None -- non zero -- quando la scheda non dice abbastanza per calcolarlo: un
    campo vuoto invita a compilarlo, uno a zero afferma che rateo non ce n'e'.
    Succede per gli zero coupon, che rateo davvero non ne hanno, e per le schede
    a cui manca la cedola o la scadenza, che e' un'altra cosa e non va confusa.
    """
    if str(card.get("instrument_type") or "") != "bond":
        return None
    coupon_rate = _positive(card.get("coupon_rate"))
    maturity = _as_date(card.get("maturity_date"))
    frequency = str(card.get("coupon_frequency") or "")
    step_months = COUPON_STEP_MONTHS.get(frequency)
    if coupon_rate is None or maturity is None or step_months is None:
        return None

    value_date = settlement_date(trade_date)
    period = coupon_period(maturity, step_months, value_date)
    if period is None:
        return None
    period_start, period_end = period

    convention = normalize_convention(card.get("day_count_convention"))
    days = (value_date - period_start).days
    fraction = year_fraction(
        convention,
        days=days,
        period_days=(period_end - period_start).days,
        payments_per_year=12 // step_months,
    )
    # Il corso e' in percentuale del nominale, e il rateo con lui.
    amount = coupon_rate * fraction * quantity / 100

    return AccruedInterest(
        amount=round(amount, 2),
        quantity=quantity,
        period_start=period_start.isoformat(),
        period_end=period_end.isoformat(),
        days_accrued=days,
        value_date=value_date.isoformat(),
        day_count_convention=convention,
        warnings=indexed_bond_warnings(card)
        + [
            diagnostic_warning(
                "accrued.rateo_indicativo_data_proposta_con.85cb0f",
                "Rateo indicativo: data di regolamento stimata a due giorni "
                "lavorativi del calendario TARGET2. Verifica data di regolamento e "
                "rateo sull'eseguito prima di registrare.",
                **warning_entity(card),
            )
        ],
    )


def settlement_date(trade_date: date) -> date:
    """Data di regolamento stimata: T+2 giorni lavorativi del calendario TARGET2.

    E' una stima: la data della contabile, se c'e', resta autorevole.
    """
    day = trade_date
    for _ in range(1 if trade_date >= _T_PLUS_ONE_FROM else SETTLEMENT_BUSINESS_DAYS):
        day += timedelta(days=1)
        while not is_target_business_day(day):
            day += timedelta(days=1)
    return day


def is_target_business_day(day: date) -> bool:
    """Giorno di regolamento TARGET2: non sabato, domenica o festività del sistema.

    Le festività sono 1/1, Venerdì Santo, Lunedì dell'Angelo, 1/5, 25 e 26/12:
    in quei giorni Monte Titoli non regola, e la valuta slitta.
    """
    if day.weekday() >= 5:
        return False
    if (day.month, day.day) in {(1, 1), (5, 1), (12, 25), (12, 26)}:
        return False
    easter = easter_sunday(day.year)
    return day not in {easter - timedelta(days=2), easter + timedelta(days=1)}


def easter_sunday(year: int) -> date:
    """La Pasqua gregoriana (algoritmo anonimo di Meeus/Jones/Butcher)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741
    m = (a + 11 * h + 19 * l) // 433
    month, _day = divmod(h + l - 7 * m + 90, 25)
    return date(year, month, (h + l - 7 * m + 33 * month + 19) % 32)


def coupon_period(
    maturity: date, step_months: int, day: date
) -> tuple[date, date] | None:
    """Lo stacco precedente e quello successivo, fra cui cade 'day'.

    Si cammina all'indietro dalla scadenza, perche' le date cedola sono
    anniversari del rimborso e non dell'acquisto: un titolo comprato a meta'
    periodo non sposta il calendario. E' lo stesso motivo per cui
    '_coupon_schedule' fa la stessa strada -- ma risponde a un'altra domanda,
    quali cedole siano gia' maturate, e per quello elenca invece di delimitare.

    None dopo la scadenza: un titolo rimborsato rateo non ne matura piu'.
    """
    if day >= maturity:
        return None
    current = maturity
    for _ in range(_MAX_PERIODS):
        previous = shift_months(current, -step_months)
        if previous <= day < current:
            return previous, current
        if previous > day:
            current = previous
            continue
        return None  # pragma: no cover - irraggiungibile con date coerenti
    return None


def year_fraction(
    convention: str,
    *,
    days: int,
    period_days: int,
    payments_per_year: int,
) -> float:
    """Quanta parte di cedola annua e' maturata.

    ACT/ACT si misura *dentro il periodo cedolare*: la cedola del periodo per la
    frazione di periodo trascorsa. Le altre convenzioni si misurano sull'anno,
    con un denominatore fisso -- ed e' la ragione per cui un ACT/365 su un titolo
    semestrale non da' lo stesso numero di un ACT/ACT: non e' un dettaglio da
    uniformare, e' cio' che il titolo dichiara di essere.
    """
    if convention.startswith("ACT/ACT"):
        return (days / period_days) / payments_per_year if period_days else 0.0
    if convention == "ACT/360":
        return days / 360
    if convention == "30/360":
        return days / 360
    return days / 365  # ACT/365, e il ripiego di chi non lo dichiara


def normalize_convention(value: Any) -> str:
    """'ACT/ACT (PERIODIC BASIS)' -> 'ACT/ACT'. None -> 'ACT/ACT'.

    Il ripiego e' ACT/ACT perche' e' la convenzione dei titoli di Stato italiani,
    cioe' della quasi totalita' di cio' che si compra sul MOT. Le schede compilate
    a mano prima che la fonte esistesse non la dichiarano.
    """
    text = str(value or "").strip().upper()
    if not text:
        return "ACT/ACT"
    for known in ("ACT/ACT", "ACT/365", "ACT/360", "30/360"):
        if text.startswith(known):
            return known
    return text


def indexed_bond_warnings(card: dict[str, Any]) -> list[str]:
    """L'avviso su un titolo indicizzato all'inflazione, se lo e'.

    Vive qui perche' qui si fa il calcolo che l'avviso riguarda, e lo usano
    entrambi i posti che quel calcolo mostrano: l'anteprima del rateo e la
    posizione in portafoglio. Due copie finirebbero per dire due cose diverse.
    """
    structure = str(card.get("bond_structure") or "").lower()
    if "inflazione" in structure or "indicizzat" in structure:
        return [
            diagnostic_warning(
                "accrued.titolo_indicizzato_all_inflazione_la.2fd7b9",
                "Titolo indicizzato all'inflazione: controvalore e carico non "
                "applicano il coefficiente di indicizzazione, quindi sottostimano "
                "la posizione in proporzione al coefficiente. Anche rateo e cedole "
                "attese sono stime per difetto, perché la cedola sulla scheda è "
                "quella reale: i numeri buoni sono quelli dell'eseguito.",
                **warning_entity(card),
            )
        ]
    return []


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _as_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
