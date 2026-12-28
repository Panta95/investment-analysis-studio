#!/usr/bin/env python3
"""Read-only price audit. Never initializes, migrates or repairs a database."""

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.services.price_validation import (
    PriceValidationError,
    validate_history,
    validate_quote,
)


def audit(path: Path, limit: int = 200) -> dict:
    result = {
        "series_checked": 0,
        "series_invalid": 0,
        "series_legacy": 0,
        "details": [],
    }
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        tables = {
            r[0]
            for r in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        eligible = 0
        for table, kind in (("prices", "history"), ("current_quotes", "quote")):
            if table not in tables:
                continue
            for key in connection.execute(
                f"SELECT DISTINCT provider, symbol FROM {table}"
            ):
                provider, symbol = key
                rows = [
                    dict(r)
                    for r in connection.execute(
                        f"SELECT * FROM {table} WHERE provider=? AND symbol=?",
                        (provider, symbol),
                    )
                ]
                state = None
                if "price_series_state" in tables:
                    state = connection.execute(
                        "SELECT price_basis FROM price_series_state WHERE provider=? AND symbol=? AND kind=?",
                        (provider, symbol, kind),
                    ).fetchone()
                instrument_type = None
                if provider == "manual" and "instrument_cards" in tables:
                    card = connection.execute(
                        "SELECT instrument_type FROM instrument_cards WHERE id=?",
                        (symbol,),
                    ).fetchone()
                    instrument_type = card[0] if card else None
                if kind == "history":
                    report = validate_history(
                        provider,
                        symbol,
                        rows,
                        instrument_type=instrument_type,
                        basis=state[0] if state else None,
                    )
                else:
                    try:
                        report = validate_quote(provider, symbol, rows[0])
                    except PriceValidationError as exc:
                        report = exc.validation
                result["series_checked"] += 1
                result["series_invalid"] += int(bool(report.issue_count))
                legacy = not state or not state[0]
                result["series_legacy"] += int(legacy)
                eligible += int(bool(legacy or report.issue_count))
                if len(result["details"]) < limit and (legacy or report.issue_count):
                    details = report.public()
                    if legacy:
                        details["price_basis"] = "unknown"
                        details["warnings"].append(
                            "Provenienza storica non verificata: nessuna base ricostruita dai valori."
                        )
                    result["details"].append(
                        {
                            "provider": provider
                            if provider
                            in {"yahoo", "morningstar", "manual", "borsaitaliana"}
                            else "unknown",
                            "symbol": re.sub(r"[^A-Za-z0-9^=._-]", "", str(symbol))[
                                :80
                            ],
                            "kind": kind,
                            **details,
                        }
                    )
        result["details_limit"] = limit
        result["details_truncated"] = eligible > len(result["details"])
        return result
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument(
        "--json", type=Path, help="Write the bounded report to a separate JSON file"
    )
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args()
    if not 1 <= args.limit <= 1000:
        parser.error("--limit deve essere compreso fra 1 e 1000")
    if args.json and args.json.resolve() in {
        args.db.resolve(),
        Path(str(args.db.resolve()) + "-wal"),
        Path(str(args.db.resolve()) + "-shm"),
    }:
        parser.error(
            "Il report non può sovrascrivere il database o i file SQLite laterali"
        )
    report = audit(args.db, args.limit)
    encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.json:
        args.json.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return 1 if report["series_invalid"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
