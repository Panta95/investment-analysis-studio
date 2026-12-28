"""Local fiscal maturity clock, independent of market downloads."""

from threading import Event, Thread
from uuid import uuid4

from app.core.diagnostics import collection, diagnostics
from app.db.connection import get_connection
from app.services.tax.accounting import reconcile_user


class TaxScheduler:
    def __init__(self):
        self.stop = Event()
        self.thread = None
        self.day = None
        self.journal = None

    def _collection(self):
        # One deduplication scope per day: an unchanged warning reaches the
        # journal once, not at every tick of the clock.
        from app.services.tax.wallets import today

        if self.day != today():
            self.day = today()
            self.journal = {"warnings": set(), "problems": False, "id": uuid4().hex}
        return self.journal

    def reconcile(self):
        token = collection.set(self._collection())
        try:
            with get_connection() as c:
                users = [
                    r[0]
                    for r in c.execute(
                        "SELECT DISTINCT user_id FROM tax_wallets WHERE automatic=1"
                    )
                ]
            for user in users:
                try:
                    reconcile_user(user)
                except Exception as exc:  # noqa: BLE001 - un utente fallito non ferma gli altri
                    diagnostics.emit(
                        "tax.reconciliation_failed", level="ERROR", exc=exc
                    )
        finally:
            collection.reset(token)

    def startup(self):
        self.stop.clear()
        self.reconcile()
        self.thread = Thread(target=self.run, name="fiscal-clock", daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.wait(60):
            self.reconcile()

    def shutdown(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=10)


tax_scheduler = TaxScheduler()
