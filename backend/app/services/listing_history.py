"""Read-time provenance for user-scoped replacements; shared caches stay intact."""

import json
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta
from types import MappingProxyType

from app.core.application_warnings import diagnostic_warning
from app.db.connection import get_connection

_frozen = ContextVar("listing_frozen_series", default=MappingProxyType({}))
_excluded = ContextVar("listing_excluded_events", default=frozenset())


@contextmanager
def frozen_event(event):
    data = json.loads(event["prices_json"])
    token = _frozen.set(
        {**_frozen.get(), event["source_id"]: data[0], event["target_id"]: data[1]}
    )
    ignored = _excluded.set(_excluded.get() | {event["id"]})
    try:
        yield
    finally:
        _frozen.reset(token)
        _excluded.reset(ignored)


def frozen_series(position, start, end, total_return=False):
    key = str(
        position.get("price_card_id") or position.get("card_id") or position.get("id")
    )
    payload = _frozen.get().get(key)
    if payload is None:
        return None
    column = "adj_close" if total_return else "close"
    return {
        date.fromisoformat(r["trade_date"]): (
            r[column] if r.get(column) is not None else r["close"]
        )
        for r in payload["rows"]
        if start.isoformat() <= r["trade_date"] <= end.isoformat()
    }


def events(portfolio_id):
    with get_connection() as c:
        rows = c.execute(
            "SELECT r.* FROM listing_replacements r JOIN portfolios p ON p.user_id=r.user_id WHERE p.id=? AND r.active=1 AND r.policy='keep_history' ORDER BY r.created_at DESC",
            (portfolio_id,),
        ).fetchall()
    return [dict(r) for r in rows if r["id"] not in _excluded.get()]


def preserve_positions(service, result, transactions, start, end):
    if not transactions:
        return result
    portfolio_id = transactions[0].get("portfolio_id")
    if not portfolio_id:
        return result
    for event in events(portfolio_id):
        cutoff = date.fromisoformat(event["effective_date"])
        if start and start >= cutoff:
            continue
        before = json.loads(event["before_json"])
        old_by_id = {
            r["id"]: r
            for r in before["portfolio_transactions"]
            if r["portfolio_id"] == portfolio_id
        }
        if not any(
            r.get("id") in old_by_id
            and old_by_id[r["id"]]["card_id"] == event["source_id"]
            for r in transactions
        ):
            continue
        identities = json.loads(event["identities_json"])
        from app.services.position_replay import card_metadata, replay

        historical = []
        retained_source_key = f"listing:{event['id']}:{event['source_id']}"
        for row in transactions:
            original = old_by_id.get(row.get("id"))
            if row["card_id"] == event["source_id"]:
                # A subsequent purchase of the old listing belongs to its own
                # position, not to the executions migrated earlier.
                historical.append(
                    {
                        **row,
                        "card_id": retained_source_key,
                        "price_card_id": event["source_id"],
                    }
                )
            elif (
                original
                and original["card_id"] in identities
                and row["card_id"] == event["target_id"]
            ):
                historical.append(
                    {
                        **row,
                        **card_metadata(identities[original["card_id"]]),
                        "card_id": original["card_id"],
                    }
                )
            else:
                historical.append(row)
        with frozen_event(event):
            past = service._positions(
                historical, start, min(end, cutoff - timedelta(days=1))
            )
        if past is None:
            continue
        source, target = event["source_id"], event["target_id"]
        result.past = past
        result.cutoff = cutoff
        result.past_keys = {
            target: [key for key in (source, target) if key in past.states]
        }
        if source in result.states:
            result.past_keys[source] = [retained_source_key]
        if target not in result.states:
            states = replay(transactions).states
            if target in states:
                result.states[target] = states[target]
        # These are observed dates for the calendar only. value() delegates to
        # separate original contributions before the cutoff, including mergers.
        from app.services.portfolio_series import ForwardFilledSeries

        prior = {}
        for key in result.past_keys[target]:
            prior.update(past.prices[key]._values)
        current = result.prices.get(target)
        result.current_prices[target] = current or ForwardFilledSeries({})
        result.prices[target] = ForwardFilledSeries(
            {**prior, **(current._values if current else {})}
        )
        for currency, rates in past.rates.items():
            result.rates[currency] = {**rates, **result.rates.get(currency, {})}
        result.complete = (
            past.complete if end < cutoff else result.complete and past.complete
        )
        result.warnings.extend(past.warnings)
        result.warnings.append(
            diagnostic_warning(
                "listing_history.fonti_precedenti_conservate_fino_al.76170e",
                f"Fonti precedenti conservate fino al {(cutoff - timedelta(days=1)).isoformat()}; nuovo listing dal {cutoff.isoformat()}.",
            )
        )
        return result
    return result


def original_listings(transaction_ids):
    wanted = set(transaction_ids)
    if not wanted:
        return {}
    with get_connection() as c:
        owner = c.execute(
            "SELECT p.user_id FROM portfolio_transactions t JOIN portfolios p ON p.id=t.portfolio_id WHERE t.id=?",
            (next(iter(wanted)),),
        ).fetchone()
        if owner is None:
            return {}
        rows = c.execute(
            "SELECT * FROM listing_replacements WHERE user_id=? AND active=1 ORDER BY created_at",
            (owner[0],),
        ).fetchall()
    result = {}
    for event in rows:
        identities = json.loads(event["identities_json"])
        source = identities[event["source_id"]]
        description = {
            k: source.get(k)
            for k in (
                "id",
                "name",
                "isin",
                "currency",
                "exchange",
                "yahoo_symbol",
                "morningstar_security_id",
            )
        }
        for row in json.loads(event["before_json"])["portfolio_transactions"]:
            if row["id"] in wanted and row["card_id"] == event["source_id"]:
                result.setdefault(row["id"], description)
    return result


def actual_positions_on(positions, day):
    """Inference must inspect each original contributor, not a merged calendar."""
    while (
        positions.past is not None
        and positions.cutoff is not None
        and day < positions.cutoff
    ):
        positions = positions.past
    return positions


def preserved_model_start(portfolio):
    from app.db.instrument_cards import get_instrument_card
    from app.services.listing_prices import series

    if not portfolio.get("id"):
        return None
    for event in reversed(events(portfolio["id"])):
        before = json.loads(event["before_json"])
        rows = [
            r
            for r in before["portfolio_positions"]
            if r["portfolio_id"] == portfolio["id"] and r.get("enabled", True)
        ]
        if not any(r["card_id"] == event["source_id"] for r in rows):
            continue
        frozen = dict(
            zip(
                (event["source_id"], event["target_id"]),
                json.loads(event["prices_json"]),
            )
        )
        starts = []
        for row in rows:
            payload = frozen.get(row["card_id"])
            if payload is None:
                current = get_instrument_card(row["card_id"])
                payload = series(current) if current else {"rows": []}
            if not payload["rows"]:
                break
            starts.append(date.fromisoformat(payload["rows"][0]["trade_date"]))
        if rows and len(starts) == len(rows):
            return max(starts)
    return None


def preserved_benchmark(portfolio_id, target, start, end, current):
    from app.services.listing_prices import compare
    from app.services.portfolio_series import BenchmarkUnavailable

    if not portfolio_id:
        return current
    for event in events(portfolio_id):
        if event["target_id"] != target:
            continue
        before = json.loads(event["before_json"])
        if not any(
            p["id"] == portfolio_id and p.get("benchmark_card_id") == event["source_id"]
            for p in before["portfolios"]
        ):
            continue
        cutoff = date.fromisoformat(event["effective_date"])
        if start >= cutoff:
            return current
        old, new = json.loads(event["prices_json"])
        previous = {
            date.fromisoformat(r["trade_date"]): r.get("adj_close") or r["close"]
            for r in old["rows"]
            if r["trade_date"] < cutoff.isoformat()
        }
        with frozen_event(event):
            previous = preserved_benchmark(
                portfolio_id,
                event["source_id"],
                start,
                min(end, cutoff - timedelta(days=1)),
                previous,
            )
        prefix = {d: value for d, value in previous.items() if start <= d <= end}
        if end < cutoff:
            return prefix
        report = compare(old, new)
        overlap = previous.keys() & current.keys()
        if (
            report["common_dates"] < 30
            or any("copre" not in reason for reason in report["reasons"])
            or not overlap
        ):
            raise BenchmarkUnavailable(
                "Cambio listing del benchmark: raccordo total return non verificabile; consulta separatamente i periodi prima e dopo "
                + cutoff.isoformat()
                + "."
            )
        anchor = max(overlap)
        factor = previous[anchor] / current[anchor]
        return {
            **prefix,
            **{d: value * factor for d, value in current.items() if cutoff <= d <= end},
        }
    return current


def composite_history(service, portfolio, start, end, analysis_key):
    """Preserve original model allocations; only rebase total-return at a verified overlap."""
    import pandas as pd

    from app.db.instrument_cards import get_instrument_card
    from app.services.errors import MarketDataError
    from app.services.listing_prices import compare

    if not portfolio.get("id"):
        return None
    for event in events(portfolio["id"]):
        cutoff = date.fromisoformat(event["effective_date"])
        if start >= cutoff:
            continue
        before = json.loads(event["before_json"])
        positions = [
            r
            for r in before["portfolio_positions"]
            if r["portfolio_id"] == portfolio["id"]
        ]
        if not any(r["card_id"] == event["source_id"] for r in positions):
            continue
        identities = json.loads(event["identities_json"])
        original = next(r for r in before["portfolios"] if r["id"] == portfolio["id"])
        original["positions"] = [
            {
                **(
                    identities.get(r["card_id"])
                    or get_instrument_card(r["card_id"])
                    or {}
                ),
                **r,
                "card_name": (
                    identities.get(r["card_id"])
                    or get_instrument_card(r["card_id"])
                    or {}
                ).get("name"),
            }
            for r in positions
        ]
        with frozen_event(event):
            old_frame, old_summary, old_parts = service._build_composite_series(
                original,
                analysis_key=analysis_key,
                start_date=start,
                end_date=min(end, cutoff - timedelta(days=1)),
            )
        if end < cutoff:
            return old_frame, old_summary, old_parts
        prices = json.loads(event["prices_json"])
        evidence = compare(*prices)
        if evidence["common_dates"] < 30 or any(
            "copre" not in reason for reason in evidence["reasons"]
        ):
            raise MarketDataError(
                "Cambio listing: raccordo total return non verificabile. Consulta separatamente i periodi prima e dopo "
                + cutoff.isoformat()
                + "."
            )
        token = _excluded.set(_excluded.get() | {event["id"]})
        try:
            frame, summary, parts = service._build_composite_series(
                portfolio, analysis_key=analysis_key, start_date=start, end_date=end
            )
        finally:
            _excluded.reset(token)
        old_values = old_frame.set_index("date")["price"]
        new_values = frame.set_index("date")["price"]
        common = old_values.index.intersection(new_values.index)
        if common.empty:
            raise MarketDataError(
                "Cambio listing: manca una data comune per raccordare il rendimento."
            )
        anchor = common.max()
        suffix = frame[frame["date"].dt.date >= cutoff].copy()
        suffix["price"] *= float(old_values.loc[anchor] / new_values.loc[anchor])
        combined = pd.concat([old_frame, suffix], ignore_index=True)
        summary.first_date = combined["date"].min().date()
        summary.last_date = combined["date"].max().date()
        summary.observations = len(combined)
        return combined, summary, parts
    return None
