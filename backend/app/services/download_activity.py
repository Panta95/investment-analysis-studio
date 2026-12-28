"""I download in corso, per la fascia "Scarico …" dell'app.

Chi guarda un prezzo vuole sapere se è quello di adesso o se il sistema lo sta
ancora scaricando. Ogni acquisizione di una scheda passa da card_operation
(acquisition_lock.py), i cambi da fx.refresh_rates: lì si registra l'inizio e
la fine, e la fascia legge l'istantanea.

In memoria basta, come per presence.py: l'app gira in un solo processo (vedi
core/workers.py) e, dopo un riavvio, non c'è niente in corso da ricordare.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import count
from threading import Lock
from typing import Literal

Source = Literal["manual", "automation"]

#: Chi ha chiesto il download: le automazioni lo impostano nel loro thread.
_source: ContextVar[Source] = ContextVar("download_source", default="manual")


@dataclass(frozen=True)
class RunningDownload:
    activity: str
    card_id: str | None
    label: str | None
    source: Source
    started_at: datetime


class DownloadActivity:
    def __init__(self) -> None:
        self.lock = Lock()
        self._ids = count(1)
        self._running: dict[int, RunningDownload] = {}
        #: Lotti dei refresh manuali: [voci previste, voci finite].
        self._batches: dict[int, list[int]] = {}
        #: Voci che le automazioni hanno ancora in coda dopo quella in corso.
        self._pending = 0

    def start(
        self, activity: str, *, card_id: str | None = None, label: str | None = None
    ) -> int:
        entry = RunningDownload(
            activity, card_id, label, _source.get(), datetime.now(UTC)
        )
        with self.lock:
            token = next(self._ids)
            self._running[token] = entry
        return token

    def stop(self, token: int) -> None:
        with self.lock:
            self._running.pop(token, None)

    @contextmanager
    def track(
        self, activity: str, *, card_id: str | None = None, label: str | None = None
    ) -> Iterator[None]:
        token = self.start(activity, card_id=card_id, label=label)
        try:
            yield
        finally:
            self.stop(token)

    @contextmanager
    def batch(self, total: int) -> Iterator[Callable[[], None]]:
        """Un refresh di più voci: il "2 di 5" della fascia. Rende il passo."""
        with self.lock:
            token = next(self._ids)
            self._batches[token] = [total, 0]

        def step() -> None:
            with self.lock:
                if token in self._batches:
                    self._batches[token][1] += 1

        try:
            yield step
        finally:
            with self.lock:
                self._batches.pop(token, None)

    def set_pending(self, pending: int) -> None:
        with self.lock:
            self._pending = max(0, pending)

    def snapshot(self) -> dict:
        with self.lock:
            running = list(self._running.values())
            batches = [list(counts) for counts in self._batches.values()]
            pending = self._pending
        # Una scheda può annidare due operazioni uguali (lock rientrante): una riga.
        seen: dict[tuple[str, str | None, str | None], RunningDownload] = {}
        for entry in sorted(running, key=lambda item: item.started_at):
            seen.setdefault((entry.activity, entry.card_id, entry.label), entry)
        return {
            # Un lotto aperto conta anche fra una voce e l'altra, quando nessuna
            # scheda è ancora partita: la fascia non deve sparire a metà.
            "busy": bool(running or batches),
            "running": list(seen.values()),
            "total": sum(total for total, _ in batches),
            "done": sum(done for _, done in batches),
            "pending": pending if running else 0,
        }


download_activity = DownloadActivity()


@contextmanager
def automatic() -> Iterator[None]:
    """Quello che parte qui dentro è un download delle automazioni."""
    token = _source.set("automation")
    try:
        yield
    finally:
        _source.reset(token)
