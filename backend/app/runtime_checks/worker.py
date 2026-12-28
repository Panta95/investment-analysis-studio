"""One probe per subprocess. DATA_DIR/cache overrides must precede app imports."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def guard_databases(work: Path):
    """Allow provider caches inside the sandbox, never the application database."""

    def audit(event, args):
        if event != "sqlite3.connect":
            return
        name = os.fsdecode(args[0])
        if name == ":memory:":
            return
        # No SQLite URI indirection; providers use plain cache paths.
        path = Path(name).resolve()
        if (
            name.startswith("file:")
            or not path.is_relative_to(work)
            or path.name == "market_cache.sqlite3"
        ):
            raise PermissionError("Runtime checks cannot open the application database")

    sys.addaudithook(audit)


def guard_browser():
    from app.services.morningstar import load_mstarpy
    from app.services.provider_contract import ProviderFailure

    ms = load_mstarpy()
    original = ms.MorningstarSession._init_browser_session

    def initialize(self):
        headless = any(
            flag.startswith("--headless")
            for flag in os.getenv("SELENIUM_CHROME_FLAGS", "").split()
        )
        if (
            sys.platform.startswith("linux")
            and not headless
            and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"))
        ):
            raise ProviderFailure("Browser prerequisites missing", code="unsupported")
        path = os.getenv("SE_BROWSER_PATH")
        if path and not Path(path).is_file():
            raise ProviderFailure("Browser prerequisites missing", code="unsupported")
        return original(self)

    ms.MorningstarSession._init_browser_session = initialize


def main():
    work = Path(sys.argv[1]).resolve(strict=True)
    if (
        Path(os.environ.get("DATA_DIR", "")).resolve() != work
        or not (work / ".runtime-check").is_file()
    ):
        raise SystemExit("Invalid runtime check workspace")
    os.umask(0o077)
    guard_databases(work)
    # Imports below cannot observe the operational data/cache directories.
    from datetime import date

    import yfinance

    from app.core.diagnostics import exception_frames
    from app.runtime_checks.models import StepResult, Target
    from app.runtime_checks.probes import run_probe
    from app.services.provider_contract import provider_error_code

    yfinance.set_tz_cache_location(str(work / "yahoo-cache"))
    config = json.loads((work / "input.json").read_text())
    state_path = work / "state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    try:
        target = Target.model_validate(config["target"])
        if target.kind == "morningstar":
            guard_browser()
        result = run_probe(
            target,
            config["step"],
            state,
            date.fromisoformat(config["start"]),
            date.fromisoformat(config["end"]),
        )
    except Exception as exc:  # noqa: BLE001 - classifica qualsiasi errore del provider
        code = provider_error_code(exc)
        chain = exception_frames(exc)
        types = {item["type"] for item in chain}
        if code == "unsupported" or types & {
            "SessionNotCreatedException",
            "NoSuchDriverException",
        }:
            code = "prerequisite"
        result = StepResult(status="failed", code=code, traceback=chain)
    state_path.write_text(json.dumps(state))
    temporary = work / "result.pending"
    temporary.write_text(result.model_dump_json())
    temporary.replace(work / "result.json")


if __name__ == "__main__":
    main()
