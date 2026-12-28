"""A price acquisition is validated before its short SQLite unit of work."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime

from app.db import cache
from app.db.connection import get_connection, transaction
from app.db.instrument_cards import card_columns
from app.services.acquisition_lock import series_lock
from app.services.errors import ServiceError
from app.services.price_validation import (
    PriceValidation,
    validate_history,
    validate_identity,
    validate_quote,
)
from app.services.provider_contract import ProviderFailure


class PriceStorageError(ProviderFailure, ServiceError):
    pass


@contextmanager
def price_attempt(provider: str, symbol: str, kind: str = "history"):
    with series_lock(provider, symbol, kind):
        now = datetime.now(UTC).isoformat()
        try:
            with get_connection() as connection:
                connection.execute(
                    """
                    INSERT INTO price_series_state(provider, symbol, kind, last_attempt_at, last_attempt_status)
                    VALUES (?, ?, ?, ?, 'running')
                    ON CONFLICT(provider, symbol, kind) DO UPDATE SET
                    last_attempt_at=excluded.last_attempt_at, last_attempt_status='running'
                """,
                    (provider, symbol, kind, now),
                )
            yield
            with get_connection() as connection:
                connection.execute(
                    """
                    UPDATE price_series_state SET last_attempt_status='unchanged'
                    WHERE provider=? AND symbol=? AND kind=? AND last_attempt_at=? AND last_attempt_status='running'
                """,
                    (provider, symbol, kind, now),
                )
        except Exception as exc:
            try:
                with get_connection() as connection:
                    connection.execute(
                        """
                        UPDATE price_series_state SET last_attempt_status='error'
                        WHERE provider=? AND symbol=? AND kind=? AND last_attempt_at=?
                    """,
                        (provider, symbol, kind, now),
                    )
            except sqlite3.Error:
                pass  # preserve the original error if the disk itself is unavailable
            if isinstance(exc, sqlite3.Error):
                raise PriceStorageError(
                    "Salvataggio prezzi non riuscito; cache conservata."
                ) from exc
            raise


def series_state(provider: str, symbol: str, kind: str = "history") -> dict:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM price_series_state WHERE provider=? AND symbol=? AND kind=?",
            (provider, symbol, kind),
        ).fetchone()
    return dict(row) if row else {}


def _success(report: PriceValidation, kind: str, identity: dict) -> None:
    now = datetime.now(UTC).isoformat()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO price_series_state(provider, symbol, kind, price_basis,
                last_success_at, last_attempt_status, validation_json, identity_json)
            VALUES (?, ?, ?, ?, ?, 'success', ?, ?)
            ON CONFLICT(provider, symbol, kind) DO UPDATE SET
                price_basis=excluded.price_basis, last_success_at=excluded.last_success_at,
                last_attempt_status='success', validation_json=excluded.validation_json, identity_json=excluded.identity_json
        """,
            (
                report.provider,
                report.symbol,
                kind,
                report.basis,
                now,
                json.dumps(report.public(), allow_nan=False),
                json.dumps(
                    {
                        key: identity[key]
                        for key in (
                            "symbol",
                            "isin",
                            "security_id",
                            "currency",
                            "listing",
                        )
                        if identity.get(key)
                    },
                    allow_nan=False,
                ),
            ),
        )


def _metadata_check(report: PriceValidation, metadata: dict, expected: dict) -> dict:
    old = cache.get_instrument(report.provider, report.symbol) or {}
    state = series_state(report.provider, report.symbol)
    known_identity = json.loads(state.get("identity_json") or "{}")
    validate_identity(report, metadata, known_identity)
    # Match persisted card routes, including Yahoo tickers derived from a listing.
    from app.services.price_routing import write_route

    with get_connection() as connection:
        cards = [
            dict(row)
            for row in connection.execute(
                f"SELECT {card_columns(connection)} FROM instrument_cards"
            )
        ]
    for card in cards:
        route = write_route(str(card["id"]), card)
        if (
            route
            and route.provider == report.provider
            and route.symbol == report.symbol
        ):
            card_expected = {"currency": card.get("currency"), "isin": card.get("isin")}
            if report.provider == "morningstar":
                card_expected["security_id"] = card.get("morningstar_security_id")
            validate_identity(report, metadata, card_expected)
            expected = {**card_expected, **expected}
    wanted = {"symbol": report.symbol, **expected}
    validate_identity(report, metadata, wanted)
    validate_identity(report, metadata, {"currency": old.get("currency")})
    unit = metadata.get("currency") or old.get("currency") or expected.get("currency")
    if not unit and str(metadata.get("quote_type", "")).lower() != "index":
        report.issue("missing_currency", "currency")
    if metadata.get("provider") not in (None, report.provider):
        report.issue("identity_mismatch", "provider")
    validate_identity(report, {"currency": unit}, expected)
    report.require_valid()
    return {
        **known_identity,
        **{key: value for key, value in metadata.items() if value is not None},
        "provider": report.provider,
        "symbol": report.symbol,
        "currency": unit,
    }


def persist_history(
    provider: str,
    symbol: str,
    metadata: dict,
    rows: list,
    *,
    instrument_type: str | None = None,
    expected: dict | None = None,
) -> PriceValidation:
    report = validate_history(
        provider,
        symbol,
        rows,
        instrument_type=instrument_type,
        source_timezone=metadata.get("source_timezone"),
        skip_missing=True,
    )
    report.require_valid()
    if not report.rows:
        raise ProviderFailure(
            "Nessuna osservazione storica valida ricevuta.", code="empty_data"
        )
    with transaction():
        metadata = _metadata_check(report, metadata, expected or {})
        previous_basis = series_state(provider, symbol).get("price_basis")
        if (
            provider == "morningstar"
            and previous_basis == "nav"
            and report.basis == "nav_total_return"
        ):
            with get_connection() as connection:
                old_dates = {
                    r[0]
                    for r in connection.execute(
                        "SELECT trade_date FROM prices WHERE provider=? AND symbol=?",
                        (provider, symbol),
                    )
                }
            if old_dates - {r["trade_date"] for r in report.rows}:
                report.issue("basis_change", "adj_close")
                report.require_valid()
        if provider == "morningstar" and report.basis == "nav":
            with get_connection() as connection:
                adjusted = connection.execute(
                    "SELECT 1 FROM prices WHERE provider=? AND symbol=? AND adj_close IS NOT NULL LIMIT 1",
                    (provider, symbol),
                ).fetchone()
            if adjusted:
                report.issue("basis_change", "adj_close")
                report.require_valid()
        metadata["last_synced_at"] = datetime.now(UTC).isoformat()
        cache.upsert_instrument(metadata)
        cache.upsert_prices(
            provider, symbol, report.rows, instrument_type=instrument_type
        )
        _success(report, "history", metadata)
    return report


def persist_quote(
    provider: str, symbol: str, quote: dict, *, expected: dict | None = None
) -> PriceValidation:
    report = validate_quote(provider, symbol, quote, expected)
    with transaction():
        old = (
            cache.get_current_quote(provider, symbol)
            or cache.get_instrument(provider, symbol)
            or {}
        )
        validate_identity(report, quote, {"currency": old.get("currency")})
        unit = (
            quote.get("currency")
            or old.get("currency")
            or (expected or {}).get("currency")
        )
        if not unit:
            report.issue("missing_currency", "currency")
            report.require_valid()
        validate_identity(report, {"currency": unit}, expected or {})
        cache.upsert_current_quote(provider, symbol, {**quote, "currency": unit})
        _success(report, "quote", {**quote, "currency": unit})
    return report
