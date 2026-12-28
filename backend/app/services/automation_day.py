"""La giornata delle Automazioni: sedute, presenza, giri eseguiti e previsti.

Solo letture: calendari e appuntamenti sono gli stessi che usa il
coordinatore (automation.py), qui messi su un asse di 24 ore nel fuso delle
Automazioni.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from app.db.connection import get_connection
from app.schemas.automation import AutomationPolicy
from app.services.market_calendar import calendar, daily_due

#: I tipi della giornata e dei riepiloghi, nell'ordine in cui si mostrano.
TARGETS = ("history", "quotes", "fx", "holdings", "crypto_prices", "crypto_balances")

#: Quante borse si disegnano al massimo: le più usate dalle schede.
MAX_MARKETS = 4

#: Gravità di un esito, per riassumere più giri nello stesso minuto.
_WORST = {
    "error": 5,
    "interrupted": 4,
    "pending": 3,
    "running": 2,
    "updated": 1,
    "unchanged": 0,
    "skipped": 0,
    "unavailable": 3,
}


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def day_bounds(now: datetime, policy: AutomationPolicy) -> tuple[datetime, datetime]:
    zone = ZoneInfo(policy.timezone)
    start = datetime.combine(now.astimezone(zone).date(), time(0), zone)
    end = datetime.combine(start.date() + timedelta(days=1), time(0), zone)
    return start, end


def market_sessions(
    names: list[str], start: datetime, end: datetime, policy: AutomationPolicy
) -> list[dict]:
    """Le sedute della giornata per borsa, con la fascia dei prezzi correnti."""
    result = []
    for name in names:
        try:
            cal = calendar(name, start.year)
            sessions = cal.sessions_in_range(
                pd.Timestamp(start.date() - timedelta(days=1)),
                pd.Timestamp(end.date()),
            )
        except (ValueError, KeyError):
            continue
        spans = []
        for session in sessions:
            opening = cal.session_open(session).to_pydatetime()
            closing = cal.session_close(session).to_pydatetime()
            if closing <= start or opening >= end:
                continue
            window = policy.market_windows.get(name)
            quotes_from, quotes_to = opening, closing
            if window:
                local_day = opening.astimezone(cal.tz).date()
                quotes_from = max(
                    opening,
                    datetime.combine(
                        local_day, time.fromisoformat(window.start), cal.tz
                    ),
                )
                quotes_to = min(
                    closing,
                    datetime.combine(local_day, time.fromisoformat(window.end), cal.tz),
                )
            spans.append(
                {
                    "start": _iso(opening),
                    "end": _iso(closing),
                    "quotes_start": _iso(quotes_from),
                    "quotes_end": _iso(quotes_to),
                }
            )
        result.append({"calendar": name, "sessions": spans})
    return result


def regular_hours(names: list[str], now: datetime) -> dict[str, dict]:
    """L'orario della seduta regolare (di oggi o della prossima), nell'ora della borsa."""
    result = {}
    for name in names:
        try:
            cal = calendar(name, now.year)
            session = cal.date_to_session(pd.Timestamp(now.date()), direction="next")
            opening = cal.session_open(session).tz_convert(cal.tz)
            closing = cal.session_close(session).tz_convert(cal.tz)
        except (ValueError, KeyError):
            continue
        result[name] = {
            "open": opening.strftime("%H:%M"),
            "close": closing.strftime("%H:%M"),
            "timezone": str(cal.tz),
        }
    return result


def runs_between(start: datetime, end: datetime) -> list[dict]:
    with get_connection() as db:
        rows = db.execute(
            """SELECT target, status, started_at FROM automation_runs
            WHERE started_at >= ? AND started_at < ? ORDER BY started_at""",
            (_iso(start), _iso(end)),
        ).fetchall()
    return [dict(row) for row in rows]


def run_marks(runs: list[dict]) -> dict[str, list[dict]]:
    """I giri per tipo, uno per minuto con l'esito peggiore."""
    marks: dict[str, dict[str, str]] = {}
    for run in runs:
        minute = datetime.fromisoformat(run["started_at"]).replace(
            second=0, microsecond=0
        )
        key = _iso(minute)
        slot = marks.setdefault(run["target"], {})
        previous = slot.get(key)
        if previous is None or _WORST.get(run["status"], 0) > _WORST.get(previous, 0):
            slot[key] = run["status"]
    return {
        target: [{"at": at, "status": status} for at, status in sorted(items.items())]
        for target, items in marks.items()
    }


def planned_history(
    now: datetime, end: datetime, policy: AutomationPolicy, states: dict
) -> dict:
    """Il giro dello storico di oggi, se deve ancora arrivare, e i ritentativi."""
    if not (policy.enabled and (policy.history_enabled or policy.fx_enabled)):
        return {"at": None, "retries": []}
    local = now.astimezone(ZoneInfo(policy.timezone))
    due = daily_due(policy.default_calendar, local.date(), policy)
    at = _iso(due) if due > now else None
    retries = []
    pending = [
        datetime.fromisoformat(state["last_attempt_at"])
        for (target, _key), state in states.items()
        if target in {"history", "fx"}
        and state.get("status") == "pending"
        and state.get("last_attempt_at")
    ]
    if pending:
        step = timedelta(minutes=policy.history_retry_minutes)
        candidate = max(pending) + step
        while candidate < end and len(retries) < 24:
            if candidate > now and (at is None or candidate < due):
                retries.append(_iso(candidate))
            candidate += step
    return {"at": at, "retries": retries}


def summary(
    states: dict,
    cards: list[dict],
    currencies: list[str],
    crypto_users: list[str] | None = None,
) -> list[dict]:
    """L'ultimo esito di ogni voce ancora esistente, contato per tipo.

    Le cripto compaiono solo se qualcuno ha la sezione accesa.
    """
    card_ids = {str(card["id"]) for card in cards}
    keys_of = {
        "fx": set(currencies),
        "crypto_prices": {"registry"} if crypto_users else set(),
        "crypto_balances": set(crypto_users or ()),
    }
    result = []
    for target in TARGETS:
        if target.startswith("crypto_") and not crypto_users:
            continue
        keys = keys_of.get(target, card_ids)
        items = [
            state
            for (kind, key), state in states.items()
            if kind == target and key in keys
        ]
        attempts = [
            state["last_attempt_at"] for state in items if state.get("last_attempt_at")
        ]
        result.append(
            {
                "target": target,
                "at": max(attempts) if attempts else None,
                "counts": dict(Counter(state["status"] for state in items)),
                "keys": sorted(state["item_key"] for state in items)
                if target == "fx"
                else [],
            }
        )
    return result


def day_view(
    now: datetime,
    policy: AutomationPolicy,
    markets: list[str],
    states: dict,
    presence_periods: list[tuple[datetime, datetime]],
) -> dict:
    start, end = day_bounds(now, policy)
    return {
        "date": start.date().isoformat(),
        "start": _iso(start),
        "end": _iso(end),
        "now": _iso(now),
        "markets": market_sessions(markets, start, end, policy),
        "presence": [
            {"start": _iso(begin), "end": _iso(finish)}
            for begin, finish in presence_periods
        ],
        "runs": run_marks(runs_between(start, end)),
        "history": planned_history(now, end, policy, states),
    }
