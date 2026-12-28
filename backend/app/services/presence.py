"""Presenza di qualcuno sull'app, per leggere i prezzi correnti solo quando servono.

Il browser manda un battito al minuto finché la pagina è visibile. In memoria
basta: l'app gira in un solo processo (vedi core/workers.py) e, dopo un riavvio,
il primo battito vale come un arrivo, che è proprio quello che serve.

Le fasce di presenza degli ultimi due giorni servono alla giornata disegnata
nelle Automazioni; un riavvio le perde, come perde l'arrivo.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from threading import Lock

#: Oltre questo silenzio non c'è più nessuno: il battito successivo è un arrivo.
#: Tre battiti persi, per non scambiare per un'uscita una rete lenta.
PRESENCE_TIMEOUT = timedelta(minutes=3)

#: Quanto indietro si ricordano le fasce: la giornata ne mostra una sola.
PERIODS_KEPT = timedelta(hours=48)


class Presence:
    def __init__(self, timeout: timedelta = PRESENCE_TIMEOUT):
        self.timeout = timeout
        self.lock = Lock()
        self.last_seen: datetime | None = None
        self.arrival: datetime | None = None
        #: Fasce concluse (arrivo, ultimo battito), dalla più vecchia.
        self.closed: list[tuple[datetime, datetime]] = []

    def touch(self, now: datetime) -> bool:
        """Registra un battito; True se è un arrivo dopo un'assenza."""
        with self.lock:
            arrived = self.last_seen is None or now - self.last_seen > self.timeout
            if arrived:
                if self.arrival is not None and self.last_seen is not None:
                    self.closed.append((self.arrival, self.last_seen))
                self.closed = [
                    period for period in self.closed if now - period[1] < PERIODS_KEPT
                ]
                self.arrival = now
            self.last_seen = now
            return arrived

    def periods(
        self, since: datetime, now: datetime
    ) -> list[tuple[datetime, datetime]]:
        """Le fasce con qualcuno collegato dopo since; l'ultima finisce adesso se è aperta."""
        with self.lock:
            periods = list(self.closed)
            if self.arrival is not None and self.last_seen is not None:
                open_now = now - self.last_seen <= self.timeout
                periods.append((self.arrival, now if open_now else self.last_seen))
        return [(max(start, since), end) for start, end in periods if end > since]

    def arrived_at(self, now: datetime) -> datetime | None:
        """L'arrivo di chi è collegato adesso, None se non c'è nessuno."""
        with self.lock:
            if self.last_seen is None or now - self.last_seen > self.timeout:
                return None
            return self.arrival


presence = Presence()
