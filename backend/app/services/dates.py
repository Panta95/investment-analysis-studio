"""Aritmetica sui mesi, che il modulo datetime non fa.

Vive qui e non dentro real_portfolios.py, dove e' nata per il calendario delle cedole:
serve anche agli interessi sulla liquidita', e importarla da li' avrebbe legato la
gestione dei conti a milleduecento righe di logica di portafoglio -- che a sua volta
importa i conti. La strada per un ciclo di import, e per due cose che non c'entrano
niente l'una con l'altra che non si possono piu' toccare separatamente.
"""

from __future__ import annotations

from datetime import date


def shift_months(day: date, months: int) -> date:
    """Sposta una data di N mesi (negativi = indietro), restando dentro il mese.

    Il 31 gennaio meno un mese e' il 28 febbraio, non il 3 marzo: si tronca all'ultimo
    giorno del mese di arrivo, che e' cio' che intende chiunque parli di "un mese prima".
    """
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    return date(year, month, min(day.day, days_in_month(year, month)))


def days_in_month(year: int, month: int) -> int:
    if month == 12:
        return 31
    return (date(year, month + 1, 1) - date(year, month, 1)).days


def end_of_month(day: date) -> date:
    return date(day.year, day.month, days_in_month(day.year, day.month))
