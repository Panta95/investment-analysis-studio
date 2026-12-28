"""Use real adapters without importing application persistence services."""

import math
import re
from datetime import date

from app.runtime_checks.models import StepResult, Target
from app.services.price_validation import (
    PriceValidationError,
    validate_history,
    validate_identity,
    validate_quote,
)
from app.services.provider_contract import ProviderFailure


def invalid():
    raise ProviderFailure("Invalid provider data", code="invalid_data")


def number(value):
    if isinstance(value, bool):
        invalid()
    try:
        result = float(value)
    except (TypeError, ValueError):
        invalid()
    if not math.isfinite(result):
        invalid()
    return result


def currency(value, expected=None):
    if value is None:
        return None
    value = str(value).upper()
    if not re.fullmatch(r"[A-Z]{3}", value) or (expected and value != expected):
        invalid()
    return value


def history_result(
    rows,
    unit=None,
    expected=None,
    *,
    provider="diagnostic",
    symbol="diagnostic",
    source_timezone=None,
):
    if not rows:
        raise ProviderFailure("Empty history", code="empty_data")
    # Il fuso che il provider ha ricavato (per Yahoo quello della borsa): senza,
    # la validazione ripiega su UTC+14 e avvisa anche quando il fuso e' noto.
    report = validate_history(
        provider,
        symbol,
        rows,
        minimal=provider == "diagnostic",
        skip_missing=True,
        source_timezone=source_timezone,
    )
    if (
        report.issue_count
        and not report.rows
        and all(i["code"] == "missing_price" for i in report.issues)
    ):
        return _history_step(report, currency(unit, expected))
    validate_identity(report, {"currency": unit}, {"currency": expected})
    return _history_step(report, unit)


def _history_step(report, unit=None):
    preview = report.preview
    failed = bool(report.error_count or (report.rows_skipped and not report.rows))
    return StepResult(
        status="failed" if failed else "passed",
        code=(
            "missing_price"
            if report.issues
            and all(i["code"] == "missing_price" for i in report.issues)
            else "invalid_data"
        )
        if failed
        else None,
        count=report.rows_usable,
        first_date=report.rows[0]["trade_date"] if report.rows else None,
        last_date=report.rows[-1]["trade_date"] if report.rows else None,
        currency=unit,
        preview=preview,
        **report.public(),
    )


def profile_result(fields, target, state):
    values = {
        k: fields.get(k)
        for k in (
            "currency",
            "isin",
            "symbol",
            "exchange",
            "quote_type",
            "morningstar_security_id",
        )
        if fields.get(k)
    }
    # Fields such as name/raw may be arbitrary provider text: never export them.
    if not any(
        fields.get(k)
        for k in (
            "name",
            "currency",
            "isin",
            "symbol",
            "exchange",
            "morningstar_security_id",
        )
    ):
        raise ProviderFailure("Empty profile", code="empty_data")
    if (
        values.get("isin")
        and values["isin"].upper() != target.identifier
        and target.kind != "yahoo"
    ):
        invalid()
    security = values.get("morningstar_security_id")
    if (
        security
        and (target.security_id or state.get("security_id"))
        and security != (target.security_id or state.get("security_id"))
    ):
        invalid()
    unit = currency(values.get("currency"), target.currency or state.get("currency"))
    if unit:
        state["currency"] = unit
    return StepResult(
        status="passed",
        count=sum(v is not None and v != "" for v in fields.values()),
        currency=unit,
    )


def quote_result(payload, expected=None):
    if payload is None:
        return StepResult(status="not_applicable", code="market_closed")
    report = validate_quote("diagnostic", "diagnostic", payload, {"currency": expected})
    return StepResult(
        status="passed",
        count=1,
        currency=currency(payload.get("currency"), expected),
        preview=[{"price": float(payload["price"])}],
        **report.public(),
    )


def run_probe(
    target: Target, step: str, state: dict, start: date, end: date
) -> StepResult:
    from app.services.network_env import provider_network_env

    # Proxies are scoped to this worker, not the backend environment.
    try:
        with provider_network_env():
            if target.kind == "morningstar":
                return morningstar(target, step, state, start, end)
            if target.kind == "yahoo":
                return yahoo(target, step, state, start, end)
            return borsa(target, step, state, start, end)
    except PriceValidationError as exc:
        return _history_step(exc.validation)


def morningstar(target, step, state, start, end):
    from app.services.morningstar import (
        MorningstarDataService,
        create_morningstar_session,
        load_mstarpy,
    )

    service = MorningstarDataService()
    if step == "session":
        session, _ = create_morningstar_session(load_mstarpy())
        session.close()
        # Preparing cookies is not an assertion of network availability.
        return StepResult(status="passed")
    if step == "search":
        rows = service.resolve_isin(target.identifier, limit=50)
        if not rows:
            raise ProviderFailure("No listing", code="not_found")
        candidates = [
            r
            for r in rows
            if (
                not target.security_id
                or r.get("morningstar_security_id") == target.security_id
            )
            and (not target.currency or r.get("currency") == target.currency)
        ]
        if not candidates:
            invalid()
        chosen = candidates[0]
        if chosen.get("isin", "").upper() != target.identifier:
            invalid()
        security = chosen.get("morningstar_security_id")
        if not security or not re.fullmatch(r"[A-Za-z0-9]{1,40}", security):
            invalid()
        state.update(
            security_id=security,
            currency=currency(chosen.get("currency"), target.currency),
        )
        return StepResult(
            status="passed",
            count=len(rows),
            security_id=security,
            currency=state["currency"],
        )
    kwargs = {"morningstar_identifiers": {"security_id": state["security_id"]}}
    if step == "profile":
        result = service.fetch_profile(target.identifier, **kwargs)
        result.fields["isin"] = result.fund.get("isin") or target.identifier
        return profile_result(result.fields, target, state)
    if step == "history":
        result = service.fetch_history(
            target.identifier, start_date=start, end_date=end, **kwargs
        )
        if result.fund.get("code") != state["security_id"]:
            invalid()
        output = history_result(
            result.rows,
            result.fund.get("currency"),
            target.currency or state.get("currency"),
            provider="morningstar",
            symbol=target.identifier,
        )
        output.security_id = state["security_id"]
        return output
    result = service.fetch_holdings(target.identifier, limit=10000, **kwargs)
    if result.fund.get("code") != state["security_id"]:
        invalid()
    if not result.rows:
        raise ProviderFailure("Empty holdings", code="empty_data")
    weights = [{"weight_pct": number(row.get("weight_pct"))} for row in result.rows]
    return StepResult(
        status="passed",
        count=len(weights),
        preview=weights[:5],
        security_id=state["security_id"],
    )


def yahoo(target, step, state, start, end):
    from app.services.providers import YahooFinanceProvider
    from app.services.quotes import QuoteService, fetch_yahoo_profile

    provider = YahooFinanceProvider()
    if step == "search":
        rows = provider.search_instruments(target.identifier, limit=10)
        matched = [
            r for r in rows if r.get("symbol", "").upper() == target.identifier.upper()
        ]
        if not matched:
            raise ProviderFailure("No exact ticker", code="not_found")
        return StepResult(status="passed", count=len(matched))
    if step == "profile":
        return profile_result(fetch_yahoo_profile(target.identifier), target, state)
    if step == "history":
        try:
            result = provider.download_history(target.identifier, start, end)
        except PriceValidationError as exc:
            return _history_step(exc.validation)
        if result.metadata.get("symbol", "").upper() != target.identifier.upper():
            invalid()
        return history_result(
            result.prices,
            result.metadata.get("currency"),
            target.currency or state.get("currency"),
            provider="yahoo",
            symbol=target.identifier,
            source_timezone=result.metadata.get("source_timezone"),
        )
    result = QuoteService().get_quotes([target.identifier]).results[0]
    if result.error or result.price is None:
        if result.error_code == "invalid_data":
            return StepResult(
                status="failed",
                code="invalid_data",
                **{
                    key: getattr(result, key)
                    for key in (
                        "rows_received",
                        "rows_usable",
                        "rows_invalid",
                        "issue_count",
                        "issues",
                        "warnings",
                    )
                },
            )
        raise ProviderFailure("Quote unavailable", code="empty_data")
    if result.symbol.upper() != target.identifier.upper():
        invalid()
    return quote_result(
        {"price": result.price, "currency": result.currency},
        target.currency or state.get("currency"),
    )


def borsa(target, step, state, start, end):
    from app.services.borsa_italiana import (
        BorsaItalianaCertificateService,
        BorsaItalianaDataService,
        resolve_listing,
    )

    service = (
        BorsaItalianaCertificateService()
        if target.kind == "borsa_certificate"
        else BorsaItalianaDataService()
    )
    if step == "listing":
        listing = resolve_listing(target.identifier)
        if listing is None:
            raise ProviderFailure("No listing", code="not_found")
        state["exchange"] = listing.mic
        return StepResult(status="passed", exchange=listing.mic, count=1)
    if step == "profile":
        return profile_result(service.fetch_profile(target.identifier), target, state)
    if step == "quote":
        return quote_result(
            service.fetch_quote(target.identifier),
            target.currency or state.get("currency"),
        )
    result = service.fetch_history(target.identifier, start_date=start, end_date=end)
    if result.isin != target.identifier:
        invalid()
    return history_result(
        result.rows,
        result.instrument.get("currency"),
        target.currency or state.get("currency"),
        provider="borsaitaliana",
        symbol=target.identifier,
    )
