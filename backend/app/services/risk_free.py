"""Il tasso privo di rischio dello Sharpe: l'€STR composto della BCE, se c'è.

La serie `ecb-estr` (Dati e fonti) è un indice: il rendimento fra due date è
il rapporto fra i livelli. Il tasso annuo di un periodo si ricava dalla
crescita dell'indice in quel periodo. L'€STR esiste dal 1° ottobre 2019: la
parte di un periodo che cade prima conta come tasso zero (l'EONIA di quegli
anni era vicino allo zero, appena negativo). Se la serie non è stata
importata, il tasso è zero e la nota dell'analisi lo dice.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date

from app.db.factors import get_series
from app.services.errors import NotFoundError

ESTR_SERIES = "ecb-estr"


@dataclass(frozen=True)
class RiskFreeIndex:
    dates: list[date]
    levels: list[float]

    @property
    def first(self) -> date:
        return self.dates[0]

    @property
    def last(self) -> date:
        return self.dates[-1]

    def level(self, day: date) -> float:
        """Il livello all'ultima osservazione non successiva a `day`."""
        index = bisect_right(self.dates, day) - 1
        return self.levels[max(index, 0)]

    def annual_rate(self, start: date, end: date) -> float:
        """Tasso annuo equivalente fra `start` e `end`, zero dove l'indice non c'è."""
        days = (end - start).days
        if days <= 0 or end < self.first:
            return 0.0
        growth = self.level(end) / self.level(max(start, self.first))
        return growth ** (365.25 / days) - 1.0


def load_estr() -> RiskFreeIndex | None:
    """L'indice €STR salvato, o None se non è mai stato importato."""
    try:
        detail = get_series(ESTR_SERIES)
    except NotFoundError:
        return None
    points = [
        (point.date, float(point.value))
        for point in detail.observations
        if point.value is not None and point.value > 0
    ]
    if len(points) < 2:
        return None
    return RiskFreeIndex([day for day, _ in points], [level for _, level in points])
