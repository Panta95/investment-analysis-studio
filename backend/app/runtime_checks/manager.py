"""Single bounded supervisor; only the API process writes diagnostic logs."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from uuid import uuid4

from app.core.config import installed_commit, settings
from app.core.diagnostics import diagnostics, operation_id
from app.runtime_checks.models import CATALOG, STEP_LABELS, StepResult, Target
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.morningstar_session import CACHE_FILENAME


def now():
    return datetime.now(UTC).isoformat()


def browser_temp_prefix():
    # Scope stale-directory cleanup to this user and this app's data directory.
    identity = hashlib.sha256(os.fsencode(settings.data_dir.resolve())).hexdigest()[:12]
    return f"ai-mstar-{os.getuid()}-{identity}-"


def versions():
    packages = {}
    for package in ("mstarpy", "yfinance", "requests"):
        try:
            packages[package] = version(package)
        except PackageNotFoundError:
            packages[package] = None
    commit = installed_commit()
    return {"python": platform.python_version(), "packages": packages, "commit": commit}


def stop_process(process):
    """Kill our isolated group, including Chrome children, also after leader exit."""
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.poll() is None:  # Windows development; Raspberry uses killpg.
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    process.wait()


class RuntimeChecks:
    def __init__(self, *, runner=None, step_timeout=None, total_timeout=900):
        self.lock = threading.RLock()
        self.runs = OrderedDict()
        self.cancel_event = threading.Event()
        self.thread = None
        self.runner = runner or self._run_step
        self.step_timeout = step_timeout
        self.total_timeout = total_timeout
        self.closed = False

    @property
    def root(self):
        return settings.data_dir.resolve() / "runtime-tests"

    def startup(self):
        self.closed = False
        try:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            # Only remove workspaces owned by this feature; never follow links.
            for path in self.root.glob("run-*"):
                if (
                    not path.is_symlink()
                    and path.is_dir()
                    and (path / ".runtime-check").is_file()
                ):
                    shutil.rmtree(path)
            if sys.platform.startswith("linux"):
                # Chromium's SingletonSocket must fit in a Unix socket address.
                # These private dirs live outside the potentially long DATA_DIR.
                for path in Path("/tmp").glob(browser_temp_prefix() + "*"):
                    if (
                        not path.is_symlink()
                        and path.is_dir()
                        and path.stat().st_uid == os.getuid()
                        and (path / ".runtime-check").is_file()
                    ):
                        shutil.rmtree(path)
        except OSError as exc:
            diagnostics.emit("runtime.cleanup_failed", level="ERROR", exc=exc)

    def shutdown(self):
        with self.lock:
            self.closed = True
            self.cancel_event.set()
            thread = self.thread
        if thread:
            thread.join(timeout=10)

    def start(self, targets: list[Target]):
        with self.lock:
            if self.closed:
                raise ServiceError("Il server si sta arrestando.")
            if self.thread and self.thread.is_alive():
                raise ConflictError(
                    "Un test dei provider è già in corso.", code="runtime_test_active"
                )
            run_id = uuid4().hex
            end = date.today()
            run = {
                "id": run_id,
                "status": "running",
                "created_at": now(),
                "finished_at": None,
                "start_date": (end - timedelta(days=45)).isoformat(),
                "end_date": end.isoformat(),
                "environment": versions(),
                "steps": [],
                "error_code": None,
            }
            for target in targets:
                catalog = next(row for row in CATALOG if row["kind"] == target.kind)
                for step in catalog["steps"]:
                    run["steps"].append(
                        {
                            "id": f"{target.kind}.{step}",
                            "kind": target.kind,
                            "provider": catalog["provider"],
                            "label": STEP_LABELS[step],
                            "step": step,
                            "target": target.model_dump(),
                            "status": "pending",
                            "duration_ms": None,
                            "result": None,
                        }
                    )
            self.runs[run_id] = run
            while len(self.runs) > 20:
                self.runs.popitem(last=False)
            self.cancel_event = threading.Event()
            self.thread = threading.Thread(
                target=self._execute,
                args=(run_id, self.cancel_event),
                name="runtime-provider-checks",
                daemon=True,
            )
            self.thread.start()
            return deepcopy(run)

    def list(self):
        with self.lock:
            return [self._summary(run) for run in reversed(self.runs.values())]

    def get(self, run_id):
        with self.lock:
            if run_id not in self.runs:
                raise NotFoundError(
                    "Test non disponibile: i risultati restano in memoria fino al riavvio."
                )
            return deepcopy(self.runs[run_id])

    def cancel(self, run_id):
        with self.lock:
            run = self.get(run_id)
            if run["status"] == "running":
                self.cancel_event.set()
            return run

    @staticmethod
    def _summary(run):
        return {
            k: deepcopy(run[k])
            for k in ("id", "status", "created_at", "finished_at", "error_code")
        }

    @staticmethod
    def _dependency(step, outcomes):
        kind, name = step["kind"], step["step"]
        needed = None
        if kind == "morningstar" and name != "session":
            needed = "session" if name == "search" else "search"
        elif kind == "borsa_certificate" and name != "listing":
            needed = "listing"
        return needed and outcomes.get(f"{kind}.{needed}") != "passed"

    def _execute(self, run_id, cancel):
        token = operation_id.set(run_id)
        run = self.runs[run_id]
        started = time.monotonic()
        deadline = started + self.total_timeout
        workspace = self.root / f"run-{run_id}"
        outcomes = {}
        try:
            workspace.mkdir(parents=True, mode=0o700)
            (workspace / ".runtime-check").touch(mode=0o600)
            for step in run["steps"]:
                if cancel.is_set() or time.monotonic() >= deadline:
                    result = StepResult(
                        status="interrupted",
                        code="cancelled" if cancel.is_set() else "total_timeout",
                    )
                    self._finish_step(step, result, 0)
                    continue
                if self._dependency(step, outcomes):
                    self._finish_step(
                        step, StepResult(status="not_applicable", code="dependency"), 0
                    )
                    continue
                with self.lock:
                    step["status"] = "running"
                diagnostics.emit(
                    "runtime.step_started",
                    provider=step["provider"],
                    operation=step["step"],
                )
                step_started = time.monotonic()
                work = workspace / step["kind"]
                try:
                    work.mkdir(exist_ok=True, mode=0o700)
                    (work / ".runtime-check").touch(mode=0o600)
                    if step["step"] == "session":
                        source = settings.data_dir / CACHE_FILENAME
                        if source.is_file():
                            shutil.copyfile(source, work / CACHE_FILENAME)
                            (work / CACHE_FILENAME).chmod(0o600)
                    timeout = self.step_timeout or (
                        240 if step["kind"] == "morningstar" else 120
                    )
                    limit = min(deadline, time.monotonic() + timeout)
                    result = self.runner(step, work, run, cancel, limit)
                except Exception as exc:  # noqa: BLE001 - un controllo fallito non ferma gli altri
                    diagnostics.emit(
                        "runtime.step_failed",
                        level="ERROR",
                        provider=step["provider"],
                        exc=exc,
                    )
                    result = StepResult(
                        status="failed",
                        code="storage" if isinstance(exc, OSError) else "worker_failed",
                    )
                if cancel.is_set():
                    result = StepResult(status="interrupted", code="cancelled")
                outcomes[step["id"]] = result.status
                self._finish_step(
                    step, result, round((time.monotonic() - step_started) * 1000)
                )
        except Exception as exc:  # noqa: BLE001 - ultimo argine del giro: l'errore va nel giro
            diagnostics.emit("runtime.failed", level="ERROR", exc=exc)
            with self.lock:
                run["error_code"] = (
                    "storage" if isinstance(exc, OSError) else "worker_failed"
                )
                for step in run["steps"]:
                    if step["status"] in ("pending", "running"):
                        self._finish_step(
                            step, StepResult(status="failed", code=run["error_code"]), 0
                        )
        finally:
            try:
                if workspace.exists():
                    shutil.rmtree(workspace)
            except OSError as exc:
                diagnostics.emit("runtime.cleanup_failed", level="ERROR", exc=exc)
                with self.lock:
                    run["error_code"] = "storage"
            with self.lock:
                states = {step["status"] for step in run["steps"]}
                run["status"] = (
                    "interrupted"
                    if "interrupted" in states
                    else "failed"
                    if "failed" in states or run["error_code"]
                    else "passed"
                )
                run["finished_at"] = now()
                diagnostics.emit(
                    "runtime.completed",
                    status=run["status"],
                    total=len(run["steps"]),
                    errors=sum(s["status"] == "failed" for s in run["steps"]),
                    duration_ms=round((time.monotonic() - started) * 1000),
                )
            operation_id.reset(token)

    def _finish_step(self, step, result, duration):
        with self.lock:
            step.update(
                status=result.status, result=result.model_dump(), duration_ms=duration
            )
        diagnostics.emit(
            "runtime.step_completed",
            level="ERROR" if result.status == "failed" else "INFO",
            provider=step["provider"],
            operation=step["step"],
            status=result.status,
            error_code=result.code,
            count=result.count,
            duration_ms=duration,
        )

    @staticmethod
    def _run_step(step, work, run, cancel, deadline):
        (work / "result.json").unlink(missing_ok=True)
        (work / "input.json").write_text(
            json.dumps(
                {
                    "target": step["target"],
                    "step": step["step"],
                    "start": run["start_date"],
                    "end": run["end_date"],
                }
            )
        )
        for name in ("cache", "selenium-cache", "tmp"):
            (work / name).mkdir(exist_ok=True, mode=0o700)
        short_temp = (
            sys.platform.startswith("linux") and step["target"]["kind"] == "morningstar"
        )
        context = (
            tempfile.TemporaryDirectory(prefix=browser_temp_prefix(), dir="/tmp")
            if short_temp
            else nullcontext(str(work / "tmp"))
        )
        # Keep cleanup outside process teardown, including a failed Popen.
        with context as temp_dir:
            if short_temp:
                (Path(temp_dir) / ".runtime-check").touch(mode=0o600)
            return RuntimeChecks._run_worker(work, cancel, deadline, temp_dir)

    @staticmethod
    def _run_worker(work, cancel, deadline, temp_dir):
        env = os.environ.copy()
        env.update(
            DATA_DIR=str(work),
            XDG_CACHE_HOME=str(work / "cache"),
            SE_CACHE_PATH=str(work / "selenium-cache"),
            TMPDIR=temp_dir,
            TMP=temp_dir,
            TEMP=temp_dir,
            PYTHONDONTWRITEBYTECODE="1",
        )
        process = subprocess.Popen(
            [sys.executable, "-m", "app.runtime_checks.worker", str(work)],
            cwd=settings.root_dir,
            env=env,
            start_new_session=os.name == "posix",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            while process.poll() is None:
                if cancel.wait(0.1):
                    return StepResult(status="interrupted", code="cancelled")
                if time.monotonic() >= deadline:
                    return StepResult(status="failed", code="timeout")
            output = work / "result.json"
            if (
                process.returncode
                or not output.exists()
                or output.stat().st_size > 65536
            ):
                return StepResult(status="failed", code="worker_failed")
            try:
                return StepResult.model_validate_json(output.read_text())
            except (OSError, ValueError):
                return StepResult(status="failed", code="worker_failed")
        finally:
            stop_process(process)


runtime_checks = RuntimeChecks()
