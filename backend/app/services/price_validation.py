"""Pure price contracts shared by ingestion, runtime probes and read-only audits.

No database, provider transport or application configuration is imported here.
Invalid rows are reported, never silently discarded from a successful batch.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.application_warnings import diagnostic_warning
from app.services.errors import ServiceError
from app.services.provider_contract import ProviderFailure

FIELDS = ("open", "high", "low", "close", "adj_close", "volume")
MAX_ISSUES = 20


@dataclass
class PriceValidation:
    provider: str
    symbol: str
    basis: str = "market"
    rows: list[dict[str, Any]] = field(default_factory=list)
    rows_received: int = 0
    rows_usable: int = 0
    rows_invalid: int = 0
    rows_skipped: int = 0
    rows_duplicate: int = 0
    rows_excluded: int = 0
    optional_zeros_normalized: int = 0
    issues: list[dict[str, str]] = field(default_factory=list)
    issue_count: int = 0
    error_count: int = 0
    warnings: list[str] = field(default_factory=list)
    preview: list[dict[str, Any]] = field(default_factory=list)
    window_warnings: list[str] = field(default_factory=list)

    def issue(
        self, code: str, field_name: str, day: Any = None, *, warning: bool = False
    ) -> None:
        self.issue_count += 1
        if not warning:
            self.error_count += 1
            # Keep the first blocking problem visible even after many missing prices.
            if len(self.issues) == MAX_ISSUES and self.error_count == 1:
                self.issues.pop()
        if len(self.issues) < MAX_ISSUES:
            item = {
                "code": code,
                "severity": "warning" if warning else "error",
                "field": field_name,
                "provider": re.sub(r"[^a-z]", "", self.provider)[:30],
                "symbol": re.sub(r"[^A-Za-z0-9^=._-]", "", self.symbol)[:80],
            }
            # Only a real ISO date may cross the diagnostics boundary.
            try:
                item["date"] = date.fromisoformat(str(day)).isoformat()
            except (TypeError, ValueError):
                pass
            self.issues.append(item)

    def public(self) -> dict[str, Any]:
        return {
            "price_basis": self.basis,
            **{
                k: getattr(self, k)
                for k in (
                    "rows_received",
                    "rows_usable",
                    "rows_invalid",
                    "rows_skipped",
                    "rows_duplicate",
                    "rows_excluded",
                    "issue_count",
                    "issues",
                    "warnings",
                )
            },
        }

    def require_valid(self) -> None:
        if self.error_count or (self.rows_skipped and not self.rows):
            raise PriceValidationError(self)


class PriceValidationError(ProviderFailure, ServiceError):
    def __init__(self, report: PriceValidation):
        self.validation = report
        first = next(
            (i for i in report.issues if i.get("severity") == "error"),
            report.issues[0] if report.issues else {},
        )
        location = f" ({first['date']})" if first.get("date") else ""
        safe_symbol = re.sub(r"[^A-Za-z0-9^=._-]", "", report.symbol)[:80]
        safe_provider = (
            report.provider
            if report.provider
            in {
                "yahoo",
                "morningstar",
                "borsaitaliana",
                "manual",
                "computed",
                "coingecko",
                "excel",
            }
            else "provider"
        )
        super().__init__(
            f"{safe_provider} · {safe_symbol}: dati non validi nel campo "
            f"{first.get('field', 'price')}{location} "
            f"[{first.get('code', 'invalid_data')}]. Lotto rifiutato; cache conservata.",
            code="invalid_data",
        )


class ValidatedPrices(list):
    """List-compatible rows retaining raw counts through existing adapters."""

    def __init__(self, report: PriceValidation):
        super().__init__(report.rows)
        self.validation = report


def finite_number(value: Any) -> float:
    if isinstance(value, bool) or type(value).__name__ == "bool_":
        raise ValueError("boolean")
    if not isinstance(value, (str, int, float)) and not hasattr(value, "__float__"):
        raise ValueError("not numeric")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("not finite")
    return result


def source_today(
    source_timezone: str | None = None, now: datetime | None = None
) -> date:
    moment = now or datetime.now(UTC)
    try:
        zone = (
            ZoneInfo(source_timezone)
            if source_timezone
            else timezone(timedelta(hours=14))
        )
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        zone = timezone(timedelta(hours=14))
    return moment.astimezone(zone).date()


def validate_history(
    provider: str,
    symbol: str,
    records: list,
    *,
    instrument_type: str | None = None,
    source_timezone: str | None = None,
    basis: str | None = None,
    minimal: bool = False,
    now: datetime | None = None,
    excluded: int = 0,
    skip_missing: bool = False,
) -> PriceValidation:
    previous = getattr(records, "validation", None)
    if basis is None:
        basis = previous.basis if previous else _default_basis(provider, records)
    report = PriceValidation(provider, symbol, basis=basis)
    _carry_over(report, previous, len(records) + excluded, excluded)
    source_timezone = _checked_timezone(report, source_timezone)
    rules = _RowRules(
        provider=provider,
        latest=source_today(source_timezone, now),
        required={"close"}
        | (
            {"adj_close"}
            if provider == "yahoo" or basis == "nav_total_return"
            else set()
        ),
        zero_allowed=provider == "manual"
        and instrument_type in {"bond", "certificate"},
        # Raw cache writes and audits remain strict; only remote ingestion may skip.
        skip_missing=skip_missing
        and provider in {"yahoo", "morningstar", "borsaitaliana"},
    )
    by_date: dict[str, dict] = {}
    for original in records:
        row = _validated_row(report, original, rules)
        if row is None:
            continue
        day = row["trade_date"]
        if day in by_date:
            if any(row[k] != by_date[day][k] for k in FIELDS):
                report.issue("conflicting_duplicate", "trade_date", day)
                report.rows_invalid += 1
            else:
                report.rows_duplicate += 1
            continue
        by_date[day] = row
        if (
            row["close"] == 0
            and "Prezzo manuale zero: verificare il valore dello strumento."
            not in report.warnings
        ):
            report.warnings.append(
                diagnostic_warning(
                    "price_validation.prezzo_manuale_zero_verificare_il.6a3cef",
                    "Prezzo manuale zero: verificare il valore dello strumento.",
                    symbol=symbol,
                    provider=provider,
                )
            )
    report.rows = [by_date[k] for k in sorted(by_date)]
    report.rows_usable = len(report.rows)
    _summary_warnings(report)
    if not minimal and not report.error_count:
        annotate_history(report)
    return report


@dataclass(frozen=True)
class _RowRules:
    provider: str
    latest: date
    required: set
    zero_allowed: bool
    skip_missing: bool


def _default_basis(provider, records):
    if provider == "morningstar":
        has_total_return = any(
            isinstance(r, dict) and r.get("adj_close") is not None for r in records
        )
        return "nav_total_return" if has_total_return else "nav"
    return "adjusted" if provider == "yahoo" else "market"


def _carry_over(report, previous, received, excluded):
    """A second validation keeps the counts and issues of the first one."""
    report.rows_received = previous.rows_received if previous else received
    report.rows_excluded = previous.rows_excluded if previous else excluded
    report.rows_duplicate = previous.rows_duplicate if previous else 0
    if previous:
        report.optional_zeros_normalized = previous.optional_zeros_normalized
        report.rows_skipped = previous.rows_skipped
        report.rows_invalid = previous.rows_invalid
        report.issue_count = previous.issue_count
        report.error_count = previous.error_count
        report.issues = list(previous.issues)
        report.window_warnings = list(previous.window_warnings)
        report.warnings.extend(report.window_warnings)


def _checked_timezone(report, source_timezone):
    if report.provider in {"manual", "borsaitaliana"}:
        source_timezone = "Europe/Rome"
    if source_timezone:
        try:
            ZoneInfo(source_timezone)
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            source_timezone = None
    if not source_timezone:
        report.warnings.append(
            diagnostic_warning(
                "price_validation.fuso_della_fonte_non_disponibile.3eebf1",
                "Fuso della fonte non disponibile: controllo date conservativo UTC+14.",
                symbol=report.symbol,
                provider=report.provider,
            )
        )
    return source_timezone


def _validated_row(report, original, rules):
    """The row with normalised fields, or None when it cannot be kept."""
    errors_before = report.issue_count
    blocking_before = report.error_count
    if not isinstance(original, dict):
        report.issue("invalid_row", "row")
        report.rows_invalid += 1
        return None
    row = {k: original.get(k) for k in ("trade_date", "fetched_at", *FIELDS)}
    day = row["trade_date"]
    try:
        parsed = date.fromisoformat(str(day))
        if parsed.isoformat() != day or parsed > rules.latest:
            raise ValueError("invalid date")
    except (TypeError, ValueError):
        report.issue("invalid_date", "trade_date", day)
    date_valid = report.issue_count == errors_before
    for key in FIELDS:
        _check_field(report, row, key, rules)
    # Keep available closes in failed diagnostics, without accepting them
    # for persistence when another required field is missing.
    if date_valid:
        try:
            close = finite_number(original.get("close"))
            if close > 0 or (close == 0 and rules.zero_allowed):
                report.preview.append({"date": day, "close": close})
                report.preview = sorted(report.preview, key=lambda r: r["date"])[-5:]
        except (TypeError, ValueError, OverflowError):
            pass
    if report.issue_count != errors_before:
        if report.error_count == blocking_before:
            report.rows_skipped += 1
        else:
            report.rows_invalid += 1
        return None
    return row


def _check_field(report, row, key, rules):
    value = row[key]
    day = row["trade_date"]
    missing = value is None or (
        rules.skip_missing and isinstance(value, float) and math.isnan(value)
    )
    if missing:
        row[key] = None
        if key in rules.required:
            report.issue("missing_price", key, day, warning=rules.skip_missing)
        return
    try:
        value = finite_number(value)
        # Yahoo uses zero for unavailable historical OHLC fields on
        # some listings. Keep the real closes; do not invent an OHLC
        # value. Raw cache writes and other providers remain strict.
        if (
            rules.skip_missing
            and rules.provider == "yahoo"
            and key in {"open", "high", "low"}
            and value == 0
        ):
            row[key] = None
            report.optional_zeros_normalized += 1
            return
        if value < 0 or (key != "volume" and value == 0 and not rules.zero_allowed):
            raise ValueError("invalid sign")
        row[key] = value
    except (TypeError, ValueError, OverflowError):
        missing = (
            key in rules.required and isinstance(value, float) and math.isnan(value)
        )
        report.issue("missing_price" if missing else "invalid_number", key, day)


def _summary_warnings(report):
    if report.optional_zeros_normalized:
        report.warnings.append(
            diagnostic_warning(
                "price_validation.yahoo_valori_zero_nei_campi.fdd76f",
                f"Yahoo: {report.optional_zeros_normalized} valori zero nei campi "
                "apertura, massimo o minimo trattati come dati mancanti. "
                "Chiusure e prezzi rettificati restano soggetti ai controlli; "
                "nessun prezzo è stato ricostruito.",
                symbol=report.symbol,
                provider=report.provider,
            )
        )
    if report.rows_skipped:
        report.warnings.append(
            diagnostic_warning(
                "price_validation.osservazioni_saltate_per_prezzi_mancanti.488801",
                f"{report.rows_skipped} osservazioni saltate per prezzi mancanti. "
                "Eventuali prezzi già salvati per queste date sono conservati; "
                "nessun prezzo è stato ricostruito.",
                symbol=report.symbol,
                provider=report.provider,
            )
        )


def validated_prices(
    provider: str, symbol: str, rows: list, **kwargs
) -> ValidatedPrices:
    report = validate_history(provider, symbol, rows, skip_missing=True, **kwargs)
    report.require_valid()
    return ValidatedPrices(report)


def validate_window(
    report: PriceValidation, start: date | None, end: date | None
) -> None:
    """Report requested/returned interval differences without dropping history.

    MOT, SeDeX and some NAV endpoints return fixed, wider windows. Even an
    old series without overlap remains inspectable, with an explicit warning.
    """
    if not report.rows or start is None or end is None:
        return
    dates = [date.fromisoformat(row["trade_date"]) for row in report.rows]
    warning = None
    if not any(start <= day <= end for day in dates):
        warning = diagnostic_warning(
            "price_validation.la_risposta_non_contiene_osservazioni.82df50",
            "La risposta non contiene osservazioni nel periodo richiesto.",
        )
    elif dates[0] < start or dates[-1] > end:
        warning = diagnostic_warning(
            "price_validation.la_risposta_include_date_esterne.2d817a",
            "La risposta include date esterne al periodo richiesto: verificare la finestra della fonte.",
        )
    if warning and warning not in report.warnings:
        report.window_warnings.append(warning)
        report.warnings.append(warning)


def validate_identity(report: PriceValidation, actual: dict, expected: dict) -> None:
    """Compare evidence, never manufacture it from requested identifiers."""
    for key in ("symbol", "isin", "security_id", "exchange", "listing", "currency"):
        value, wanted = actual.get(key), expected.get(key)
        if value is None or value == "":
            continue
        if not isinstance(value, str) or len(value) > 80:
            report.issue("invalid_identity", key)
            continue
        if key == "currency" and (
            not re.fullmatch(r"[A-Za-z]{3}", value) or value in {"GBp", "GBX", "ZAc"}
        ):
            report.issue("invalid_currency", key)
        elif wanted and value.upper() != str(wanted).upper():
            report.issue("identity_mismatch", key)
    report.require_valid()


def validate_quote(
    provider: str, symbol: str, quote: dict, expected: dict | None = None
) -> PriceValidation:
    report = PriceValidation(provider, symbol, basis="quote", rows_received=1)
    for key in ("price", "previous_close", "change_pct"):
        value = quote.get(key)
        if value is None and key != "price":
            continue
        try:
            value = finite_number(value)
            if key != "change_pct" and value <= 0:
                raise ValueError("invalid price")
        except (TypeError, ValueError, OverflowError):
            report.issue("invalid_number", key)
    for key in ("quoted_at", "fetched_at"):
        if quote.get(key) is not None:
            try:
                moment = datetime.fromisoformat(str(quote[key]).replace("Z", "+00:00"))
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=UTC)
                if moment > datetime.now(UTC) + timedelta(minutes=5):
                    raise ValueError("future quote")
            except (ValueError, TypeError):
                report.issue("invalid_date", key)
    report.rows_invalid = int(bool(report.issue_count))
    report.rows_usable = 1 - report.rows_invalid
    validate_identity(report, quote, expected or {})
    return report


def usable_price(
    close: Any, adjusted: Any, provider: str, instrument_type: str | None = None
) -> bool:
    """Minimum legacy read protection; provenance cannot be inferred retrospectively."""
    try:
        value = finite_number(close)
        if value < 0 or (
            value == 0
            and not (
                provider == "manual" and instrument_type in {"bond", "certificate"}
            )
        ):
            return False
        if adjusted is not None and finite_number(adjusted) <= 0:
            return False
        return True
    except (ValueError, TypeError, OverflowError):
        return False


def valid_price_date(value: Any, today: date | None = None) -> bool:
    """Una data ISO vera e non futura. `today` (source_today()) si calcola una
    volta per serie: ricalcolarlo a ogni riga costava piu' del controllo stesso."""
    try:
        parsed = date.fromisoformat(str(value))
        return parsed.isoformat() == value and parsed <= (today or source_today())
    except (TypeError, ValueError):
        return False


def validation_details(error: BaseException) -> dict:
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        report = getattr(error, "validation", None)
        if report is not None:
            return report.public()
        if getattr(error, "results", None):
            return aggregate_details(error.results)
        error = error.__cause__
    return {}


def aggregate_details(results: list[dict]) -> dict:
    keys = (
        "rows_received",
        "rows_usable",
        "rows_invalid",
        "rows_skipped",
        "rows_duplicate",
        "rows_excluded",
        "issue_count",
    )
    output = {k: sum(r.get(k, 0) for r in results) for k in keys}
    output["issues"] = [i for r in results for i in r.get("issues", [])][:MAX_ISSUES]
    output["warnings"] = list(
        dict.fromkeys(w for r in results for w in r.get("warnings", []))
    )[:MAX_ISSUES]
    bases = {r.get("price_basis") for r in results if r.get("price_basis")}
    output["price_basis"] = next(iter(bases)) if len(bases) == 1 else None
    return output


def annotate_history(report: PriceValidation) -> None:
    from app.services.price_anomalies import detect_spikes
    from app.services.price_freshness import PEER_LAG_DAYS, days_between, is_dormant

    if not report.rows:
        return
    if detect_spikes(
        [{"date": r["trade_date"], "price": r["close"]} for r in report.rows]
    ):
        report.warnings.append(
            diagnostic_warning(
                "price_validation.salti_sospetti_nei_prezzi_verificare.568833",
                "Salti sospetti nei prezzi: verificare nella revisione della serie.",
            )
        )
    if is_dormant(report.rows[-1]["trade_date"]):
        report.warnings.append(
            diagnostic_warning(
                "price_validation.la_serie_non_contiene_osservazioni.5a5835",
                "La serie non contiene osservazioni recenti; verificare sospensioni o scadenza.",
            )
        )
    if any(
        days_between(a["trade_date"], b["trade_date"]) > PEER_LAG_DAYS
        for a, b in zip(report.rows, report.rows[1:])
    ):
        report.warnings.append(
            diagnostic_warning(
                "price_validation.intervalli_senza_osservazioni_possibili_festivit.3e7686",
                "Intervalli senza osservazioni: possibili festività, sospensioni o dati mancanti.",
            )
        )
