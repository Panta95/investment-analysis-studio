"""One bounded worker, cooperative cancellation; no DB lock during simulation."""

from threading import Event, Lock, Thread
from uuid import uuid4

from app.db import construction as db
from app.db.connection import transaction
from app.db.timestamps import utc_now_iso
from app.services.construction import prepare
from app.services.construction_math import SimulationCancelled, simulate
from app.services.errors import ConflictError, ServiceError


class ConstructionJobs:
    def __init__(self):
        self.lock = Lock()
        self.thread = None
        self.cancel_event = Event()
        self.active_id = None

    def startup(self):
        with transaction() as c:
            c.execute(
                "UPDATE construction_runs SET status='interrupted', error='Esecuzione interrotta dal riavvio. Rilancia il calcolo.',updated_at=? WHERE status='running'",
                (utc_now_iso(),),
            )

    def shutdown(self):
        self.cancel_event.set()
        if self.thread:
            self.thread.join(timeout=30)

    def start(self, user_id, payload):
        prepared = prepare(user_id, payload.configuration)
        if prepared["preview_token"] != payload.preview_token:
            raise ConflictError(
                "Ipotesi, associazioni o costi cambiati. Ripeti la verifica.",
                code="construction_preview_changed",
            )
        snapshot = prepared["snapshot"]
        if snapshot["corrections"] and not payload.accept_corrections:
            raise ServiceError(
                "Controlla e accetta le rettifiche numeriche prima del calcolo."
            )
        if payload.project_id:
            db.project(user_id, payload.project_id)
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise ConflictError(
                    "Un calcolo è già in corso. Riprova al termine.",
                    code="construction_busy",
                )
            identifier = str(uuid4())
            snapshot["accepted_corrections"] = bool(payload.accept_corrections)
            snapshot["prepared_at"] = utc_now_iso()
            with transaction() as c:
                c.execute(
                    "INSERT INTO construction_runs (id,user_id,project_id,status,snapshot_json,created_at,updated_at) VALUES (?,?,?,'running',?,?,?)",
                    (
                        identifier,
                        user_id,
                        payload.project_id,
                        db.encode(snapshot),
                        utc_now_iso(),
                        utc_now_iso(),
                    ),
                )
            self.cancel_event = Event()
            self.active_id = identifier
            self.thread = Thread(
                target=self._work,
                args=(identifier, snapshot, self.cancel_event),
                name="cma-simulation",
                daemon=True,
            )
            self.thread.start()
            return db.run(user_id, identifier)

    def _work(self, identifier, snapshot, cancellation):
        try:
            result = simulate(
                snapshot,
                cancellation.is_set,
                lambda p: db.update_run(identifier, "running", p),
            )
            if cancellation.is_set():
                raise SimulationCancelled()
            db.update_run(identifier, "completed", 1, result=result)
        except SimulationCancelled:
            db.update_run(
                identifier,
                "cancelled",
                0,
                error="Calcolo annullato; gli input sono conservati.",
            )
        except Exception as exc:  # noqa: BLE001 - il calcolo fallito va registrato
            from app.core.diagnostics import diagnostics

            diagnostics.emit("construction.failed", level="ERROR", exc=exc)
            db.update_run(
                identifier,
                "failed",
                0,
                error=str(exc)
                if isinstance(exc, ServiceError)
                else "Calcolo non riuscito. Gli input sono conservati; consulta la diagnostica.",
            )

    def cancel(self, user_id, identifier):
        current = db.run(user_id, identifier)
        with self.lock:
            if current["status"] == "running" and self.active_id == identifier:
                self.cancel_event.set()
        return db.run(user_id, identifier)


construction_jobs = ConstructionJobs()
