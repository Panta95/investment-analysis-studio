"""Bounded, local diagnostics. Only explicitly selected metadata crosses this boundary."""

from __future__ import annotations

import inspect
import json
import logging
import math
import re
import threading
import time
import weakref
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import wraps
from logging.handlers import RotatingFileHandler
from pathlib import Path
from uuid import uuid4

from fastapi.routing import iter_route_contexts

from app.core.diagnostic_issues import attempt_id, group_id, severity, summarize
from app.services.provider_contract import provider_error_code, upstream_status

request_id: ContextVar[str | None] = ContextVar("diagnostic_request", default=None)
operation_id: ContextVar[str | None] = ContextVar("diagnostic_operation", default=None)
provider_context: ContextVar[str | None] = ContextVar(
    "diagnostic_provider", default=None
)
diagnostic_context: ContextVar[dict | None] = ContextVar(
    "diagnostic_context", default=None
)
collection: ContextVar[dict | None] = ContextVar("diagnostic_collection", default=None)


@contextmanager
def diagnostic_scope(**fields):
    token = diagnostic_context.set({**(diagnostic_context.get() or {}), **fields})
    owner = collection.get() is None
    collected = (
        collection.set({"warnings": set(), "problems": False, "id": uuid4().hex})
        if owner
        else None
    )
    try:
        yield
    finally:
        diagnostic_context.reset(token)
        if owner:
            collection.reset(collected)


_FIELDS = frozenset(
    "provider operation identifier symbol isin security_id exchange currency start_date end_date rows_received new_rows first_date last_date status error_code http_status attempt duration_ms wait_ms cache_status count errors total updated skipped unchanged quote_status interrupted category page pages cells text_length anchors parser source_kind stage error_type route line column related_request_id issue_code entity_type entity_id card_id activity target removed_snapshots age_days method resource_kind rows_usable rows_invalid rows_skipped rows_duplicate rows_excluded issue_count upstream_status".split()
)
_ID = re.compile(r"^[A-Za-z0-9_.:^/=-]{1,80}$")


def safe_value(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    # Free text, URLs, headers and provider bodies are deliberately omitted.
    text = str(value)
    return text if _ID.fullmatch(text) else "[omesso]"


def exception_frames(exc: BaseException) -> list[dict]:
    """Retain the causal stack, never locals, source lines or untrusted messages."""
    result, seen = [], set()
    while exc is not None and id(exc) not in seen and len(result) < 8:
        seen.add(id(exc))
        frames, tb = [], exc.__traceback__
        while tb is not None:
            frames.append(
                {
                    "file": Path(tb.tb_frame.f_code.co_filename).name,
                    "line": tb.tb_lineno,
                    "function": tb.tb_frame.f_code.co_name,
                }
            )
            tb = tb.tb_next
        result.append({"type": type(exc).__name__, "frames": frames[-24:]})
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return result


class DiagnosticFileHandler(RotatingFileHandler):
    def __init__(self, owner, path):
        self.owner = owner
        super().__init__(
            path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        self.setFormatter(logging.Formatter("%(message)s"))

    def handleError(self, record):
        # Do not recurse into logging or print the record when the disk fails.
        self.owner.writable = False


_route_paths: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _full_route_paths(app) -> dict[int, list[tuple[re.Pattern, str]]]:
    paths: dict[int, list[tuple[re.Pattern, str]]] = {}
    for context in iter_route_contexts(getattr(app, "routes", [])):
        regex, path = getattr(context, "path_regex", None), context.path
        if regex is not None and path:
            paths.setdefault(id(context.original_route), []).append((regex, path))
    return paths


def route_template(scope) -> str:
    """Modello della route servita, con i prefissi dei router inclusi.

    Da FastAPI 0.137 i router inclusi non copiano piu' le route: quella in
    scope["route"] conosce solo il proprio percorso relativo (`/portfolios/...`
    invece di `/api/portfolios/...`). Il percorso completo viene dai contesti di
    inclusione dell'app; se la stessa route e' inclusa piu' volte, vale quello
    che corrisponde al percorso della richiesta.
    """
    route = scope.get("route")
    if route is None:
        return "/unknown"
    app = scope.get("app")
    try:
        known = _route_paths.get(app)
        if known is None or id(route) not in known:
            known = _route_paths[app] = _full_route_paths(app)
    except TypeError:  # app assente o non indicizzabile da un weakref
        known = {}
    candidates = known.get(id(route), [])
    path = scope.get("path", "")
    for regex, template in candidates:
        if regex.match(path):
            return template
    if candidates:
        return candidates[0][1]
    return getattr(route, "path", "/unknown")


_VALIDATION_COUNTS = (
    "rows_received",
    "rows_usable",
    "rows_invalid",
    "rows_skipped",
    "rows_duplicate",
    "rows_excluded",
    "issue_count",
)
_ISSUE_FIELDS = frozenset({"code", "field", "date", "severity", "provider", "symbol"})
_INVALID_FIELD_KEYS = ("loc", "type")
_CAUSE_FIELDS = (
    "provider",
    "activity",
    "entity_type",
    "entity_id",
    "card_id",
    "operation_id",
)
_FAILURE_FIELDS = (
    "error_code",
    "provider",
    "validation_issues",
    "activity",
    "operation_id",
    "entity_id",
)


def _inherited_fields(state, exc) -> dict:
    """Context recorded for the exception, or for the first of its causes."""
    cause, visited = exc, set()
    while cause is not None and id(cause) not in visited:
        visited.add(id(cause))
        inherited = (state or {}).get("causes", {}).get(id(cause), {})
        if inherited:
            return inherited
        cause = cause.__cause__ or (
            None if cause.__suppress_context__ else cause.__context__
        )
    return {}


def _add_http_fields(fields, scope):
    fields.setdefault("route", re.sub(r"\{[^}]+\}", ":id", route_template(scope)))
    fields.setdefault("method", scope.get("method"))
    if fields.get("entity_id"):
        return
    for key, kind in (
        ("card_id", "card"),
        ("portfolio_id", "portfolio"),
        ("account_id", "account"),
    ):
        value = scope.get("path_params", {}).get(key)
        if value:
            fields.update(entity_type=kind, entity_id=value)
            if kind == "card":
                fields["card_id"] = value
            return


def _add_validation_fields(item, validation):
    if not isinstance(validation, dict):
        return
    for key in _VALIDATION_COUNTS:
        value = validation.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            item[key] = value
    details = validation.get("issues")
    if isinstance(details, list):
        item["validation_issues"] = [
            {k: safe_value(v) for k, v in row.items() if k in _ISSUE_FIELDS}
            for row in details[:20]
            if isinstance(row, dict)
        ]


def _add_invalid_fields(item, rows):
    """I campi rifiutati da un 422: percorso e tipo dell'errore, mai il valore."""
    if not isinstance(rows, list):
        return
    result = []
    for row in rows[:20]:
        if not isinstance(row, dict):
            continue
        loc = row.get("loc")
        if isinstance(loc, (list, tuple)):
            loc = ".".join(str(part) for part in loc)
        result.append({"loc": safe_value(loc), "type": safe_value(row.get("type"))})
    if result:
        item["invalid_fields"] = result


def _collect(state, item, exc, event) -> bool:
    """Update the collection of the current operation; False drops a repeated
    application warning."""
    if exc is not None and len(state.setdefault("causes", {})) < 500:
        state["causes"][id(exc)] = {
            k: item.get(k) for k in _CAUSE_FIELDS if item.get(k) is not None
        }
    if (
        item.get("error_code")
        in {"holdings_download_paused", "holdings_not_applicable"}
        and item.get("status") == "skipped"
    ):
        state["expected_http"] = item["error_code"]
    if severity(item) in {"WARNING", "ERROR"}:
        state["problems"] = True
        if severity(item) == "ERROR":
            _inherit_failure(state, item)
    if event == "application.warning":
        fingerprint = (
            item.get("operation_id") or item.get("request_id") or state.get("id"),
            group_id(item),
        )
        if fingerprint in state["warnings"]:
            return False
        # Bounded even for a response containing many positions.
        if len(state["warnings"]) < 10000:
            state["warnings"].add(fingerprint)
    return True


def _inherit_failure(state, item):
    """A repeated failure of the same operation keeps provider and issues."""
    previous = state.get("last_failure", {})
    if (
        previous.get("operation_id") == item.get("operation_id")
        and previous.get("entity_id") == item.get("entity_id")
        and previous.get("error_code") == item.get("error_code")
    ):
        if not item.get("provider"):
            item["provider"] = previous.get("provider")
            if item["provider"]:
                item["category"] = "providers"
        if not item.get("validation_issues") and previous.get("validation_issues"):
            item["validation_issues"] = previous["validation_issues"]
    state["last_failure"] = {k: item[k] for k in _FAILURE_FIELDS if k in item}


class Diagnostics:
    def __init__(self):
        self.lock = threading.RLock()
        self.buffer = deque(maxlen=500)
        self.handler = None
        self.writable = False
        self.started = time.monotonic()
        self.deadline = 0.0
        self.expires_at = None
        self.directory = None
        # Last call per provider since start-up, for the System tab: in memory,
        # because the successful results are only journaled with debug on.
        self.outcomes = {}

    def start(self, directory: Path):
        with self.lock:
            self.close()
            self.buffer.clear()
            self.started = time.monotonic()
            self.deadline = 0.0
            self.expires_at = None
            self.directory = directory
            self.writable = False
            self.outcomes = {}
            try:
                directory.mkdir(parents=True, exist_ok=True)
                path = directory / "diagnostics.jsonl"
                # A process killed mid-write may leave an unterminated record.
                # Separate it from the first valid record of the new process.
                if path.exists() and path.stat().st_size:
                    with path.open("rb+") as stream:
                        stream.seek(-1, 2)
                        if stream.read(1) != b"\n":
                            stream.write(b"\n")
                self.handler = DiagnosticFileHandler(self, path)
                self.writable = True
            except OSError:
                self.handler = None
            self.emit("app.started")

    def close(self):
        if self.handler:
            self.handler.close()
        self.handler = None
        self.writable = False

    def active(self):
        with self.lock:
            if self.deadline and time.monotonic() >= self.deadline:
                self.deadline = 0.0
                self.expires_at = None
                self.emit("debug.expired")
            return self.deadline > 0

    def debug(self, action: str):
        with self.lock:
            active = self.active()
            if action == "stop":
                self.deadline = 0.0
                self.expires_at = None
            else:
                self.deadline = (
                    self.deadline if active and action == "extend" else time.monotonic()
                ) + 1800
                self.expires_at = datetime.fromtimestamp(
                    time.time() + self.deadline - time.monotonic(), UTC
                ).isoformat()
            self.emit(f"debug.{action}")

    def emit(self, event: str, *, level="INFO", exc=None, **fields):
        if level == "DEBUG" and not self.active():
            return
        state = collection.get()
        inherited = _inherited_fields(state, exc)
        fields = {**inherited, **(diagnostic_context.get() or {}), **fields}
        scope = fields.pop("_http_scope", None)
        if scope:
            _add_http_fields(fields, scope)
        item = {
            "id": uuid4().hex,
            "timestamp": datetime.now(UTC).isoformat(),
            "level": level,
            "event": event,
            "request_id": request_id.get(),
            "operation_id": operation_id.get() or inherited.get("operation_id"),
            "provider": provider_context.get(),
            "category": (
                "imports"
                if event.startswith("import.")
                else "browser"
                if event.startswith("client.")
                else "providers"
                if provider_context.get() or fields.get("provider")
                else "backend"
            ),
        }
        item.update({k: safe_value(v) for k, v in fields.items() if k in _FIELDS})
        if exc is not None:
            item["error_code"] = safe_value(
                fields.get("error_code")
            ) or provider_error_code(exc)
            item["traceback"] = exception_frames(exc)
            status = item.get("upstream_status") or upstream_status(exc)
            if status:
                item["upstream_status"] = status
            from app.services.price_validation import validation_details

            fields = {**validation_details(exc), **fields}
        _add_validation_fields(item, fields.get("validation") or fields)
        _add_invalid_fields(item, fields.get("invalid_fields"))
        if state is not None and not _collect(state, item, exc, event):
            return
        if event == "provider.failed" and item.get("provider"):
            self.record_outcome(
                item["provider"],
                item.get("operation") or item.get("activity"),
                failed=True,
                error_code=item.get("error_code"),
            )
        raw = json.dumps(item, ensure_ascii=True, allow_nan=False)
        if len(raw) > 24000:
            item["traceback"] = [{"type": type(exc).__name__, "truncated": True}]
            raw = json.dumps(item)
        # Only the shared journal is serialized; the record is built per thread.
        with self.lock:
            self.buffer.append(item)
            if self.handler:
                self.writable = True
                self.handler.handle(
                    logging.LogRecord("diagnostics", logging.INFO, "", 0, raw, (), None)
                )

    def events(
        self,
        *,
        since=None,
        until=None,
        level=None,
        provider=None,
        category=None,
        reference=None,
        before=None,
        group=None,
        limit=100,
    ):
        # Keep only a bounded page, even when all four files are full.
        selected = {}
        related = set()
        if group:
            for item in self.iter_events():
                if group_id(item) == group and severity(item) in {"WARNING", "ERROR"}:
                    if len(related) < 50000:
                        related.add(attempt_id(item))

        def accept(item):
            stamp = item.get("timestamp", "")
            key = stamp + "/" + item.get("id", "")
            if (
                (since and stamp < since)
                or (until and stamp > until)
                or (level and item.get("level") != level)
                or (provider and item.get("provider") != provider)
                or (
                    category
                    and item.get(
                        "category", "providers" if item.get("provider") else "backend"
                    )
                    != category
                )
                or (
                    reference
                    and reference
                    not in (
                        item.get("request_id"),
                        item.get("operation_id"),
                        item.get("related_request_id"),
                    )
                )
                or (
                    group
                    and group_id(item) != group
                    and attempt_id(item) not in related
                )
                or (before and key >= before)
            ):
                return
            selected[key] = item
            if len(selected) > limit + 1:
                del selected[min(selected)]

        for item in self.iter_events():
            accept(item)
        keys = sorted(selected, reverse=True)
        page = keys[:limit]
        return {
            "events": [selected[k] for k in page],
            "next_cursor": page[-1] if len(keys) > limit else None,
        }

    def record_outcome(self, provider, operation, *, failed, error_code=None):
        if not provider:
            return
        with self.lock:
            self.outcomes[provider] = {
                "status": "failed" if failed else "ok",
                "operation": safe_value(operation),
                "error_code": safe_value(error_code) if error_code else None,
                "at": datetime.now(UTC).isoformat(),
            }

    def provider_outcomes(self):
        with self.lock:
            return {name: dict(value) for name, value in self.outcomes.items()}

    def issues(self, **filters):
        return summarize(self.iter_events(), **filters)

    def iter_events(self):
        # Fixed file sizes prevent concurrent writes from extending a scan forever.
        streams = []
        with self.lock:
            memory = list(self.buffer)
            memory_ids = {e["id"] for e in memory}
            if self.directory:
                for suffix in (".3", ".2", ".1", ""):
                    try:
                        stream = (self.directory / ("diagnostics.jsonl" + suffix)).open(
                            "rb"
                        )
                        stream.seek(0, 2)
                        size = min(stream.tell(), 5 * 1024 * 1024 + 32768)
                        stream.seek(0)
                        streams.append((stream, size))
                    except OSError:
                        pass
        try:
            for stream, size in streams:
                try:
                    while stream.tell() < size:
                        raw = stream.readline(min(32769, size - stream.tell()))
                        if not raw:
                            break
                        if len(raw) > 32768:
                            while (
                                raw and not raw.endswith(b"\n") and stream.tell() < size
                            ):
                                raw = stream.readline(min(32769, size - stream.tell()))
                            continue
                        try:
                            item = json.loads(raw)
                            if (
                                isinstance(item, dict)
                                and isinstance(item.get("id"), str)
                                and isinstance(item.get("timestamp"), str)
                                and item["id"] not in memory_ids
                            ):
                                yield item
                        except (ValueError, UnicodeError):
                            continue
                except OSError:
                    pass
            yield from memory
        finally:
            for stream, _ in streams:
                stream.close()


diagnostics = Diagnostics()


@contextmanager
def operation(name: str, provider=None, **fields):
    token = operation_id.set(operation_id.get() or uuid4().hex)
    provider_token = provider_context.set(provider or provider_context.get())
    started = time.monotonic()
    diagnostics.emit("operation.started", level="DEBUG", operation=name, **fields)
    try:
        yield
    except Exception as exc:
        diagnostics.record_outcome(
            provider_context.get(),
            name,
            failed=True,
            error_code=fields.get("error_code") or provider_error_code(exc),
        )
        diagnostics.emit(
            "operation.failed",
            level="ERROR",
            operation=name,
            exc=exc,
            duration_ms=round((time.monotonic() - started) * 1000),
            **fields,
        )
        raise
    else:
        diagnostics.record_outcome(provider_context.get(), name, failed=False)
        diagnostics.emit(
            "operation.completed",
            level="DEBUG",
            operation=name,
            duration_ms=round((time.monotonic() - started) * 1000),
            **fields,
        )
    finally:
        provider_context.reset(provider_token)
        operation_id.reset(token)


def traced(provider=None):
    def decorate(fn):
        signature = inspect.signature(fn)

        @wraps(fn)
        def wrapped(*args, **kwargs):
            bound = signature.bind(*args, **kwargs).arguments
            fields = {k: v for k, v in bound.items() if k in _FIELDS}
            owner = bound.get("self")
            with (
                diagnostic_scope(
                    **(
                        {
                            "entity_type": "card",
                            "entity_id": bound["card_id"],
                            "card_id": bound["card_id"],
                        }
                        if "card_id" in bound
                        else {}
                    )
                ),
                operation(
                    fn.__name__,
                    provider or getattr(owner, "provider_name", None),
                    **fields,
                ),
            ):
                result = fn(*args, **kwargs)
                rows = getattr(result, "rows", getattr(result, "prices", None))
                if rows is None and isinstance(result, list):
                    rows = result
                meta = getattr(result, "fund", {}) or {}
                profile = getattr(result, "fields", {}) or {}
                details = {
                    "security_id": profile.get("morningstar_security_id")
                    or meta.get("code"),
                    "exchange": profile.get("exchange") or meta.get("exchange"),
                    "currency": profile.get("currency") or meta.get("currency"),
                }
                if fn.__name__ == "_resolve_fund" and isinstance(result, tuple):
                    details["security_id"] = getattr(result[0], "code", None)
                if rows is not None:
                    details["rows_received"] = len(rows)
                    if rows and isinstance(rows[0], dict):
                        details.update(
                            first_date=rows[0].get("trade_date"),
                            last_date=rows[-1].get("trade_date"),
                        )
                if hasattr(result, "status") and hasattr(result, "quote_status"):
                    result.error_count = max(
                        result.error_count,
                        int(result.status == "error")
                        + int(result.quote_status == "error"),
                    )
                    result.request_id = request_id.get()
                    result.operation_id = operation_id.get()
                    failure = (
                        (collection.get() or {}).get("last_failure", {})
                        if result.error_count
                        else {}
                    )
                    if failure.get("entity_id") != (diagnostic_context.get() or {}).get(
                        "entity_id"
                    ):
                        failure = {}
                    result.error_code = result.error_code or failure.get("error_code")
                    diagnostics.emit(
                        "refresh.item",
                        level="ERROR" if result.error_count else "INFO",
                        errors=result.error_count,
                        provider=failure.get("provider"),
                        activity=failure.get("activity"),
                        validation={"issues": failure.get("validation_issues", [])},
                        operation=fn.__name__,
                        status=result.status,
                        quote_status=result.quote_status,
                        error_code=result.error_code,
                        rows_received=result.rows_received,
                        new_rows=result.new_rows,
                    )
                diagnostics.emit(
                    "provider.result", level="DEBUG", operation=fn.__name__, **details
                )
                return result

        return wrapped

    return decorate
