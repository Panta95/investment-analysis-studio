"""Calendari di listing: date di seduta e istanti sempre con fuso esplicito."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

from app.services.price_routing import yahoo_symbol_for_card

if TYPE_CHECKING:
    from app.schemas.automation import AutomationPolicy


@lru_cache(maxsize=1)
def calendar_names() -> tuple[str, ...]:
    return tuple(xcals.get_calendar_names())


@lru_cache(maxsize=128)
def calendar(name: str, year: int):
    # Esplicitare l'intervallo evita la finestra predefinita dipendente da oggi.
    return xcals.get_calendar(name, start=f"{year - 5}-01-01", end=f"{year + 2}-12-31")


_SUFFIX = {
    "MI": "XMIL",
    "DE": "XETR",
    "F": "XFRA",
    "L": "XLON",
    "PA": "XPAR",
    "AS": "XAMS",
    "SW": "XSWX",
    "TO": "XTSE",
    "HK": "XHKG",
    "T": "XTKS",
    "AX": "XASX",
    "BR": "XBRU",
    "MC": "XMAD",
}
_EXCHANGE = {
    "BORSA ITALIANA": "XMIL",
    "MILAN": "XMIL",
    "MIL": "XMIL",
    "XETRA": "XETR",
    "GER": "XETR",
    "FRANKFURT": "XFRA",
    "FRA": "XFRA",
    "LONDON STOCK EXCHANGE": "XLON",
    "LSE": "XLON",
    "LONDON": "XLON",
    "EURONEXT PARIS": "XPAR",
    "PARIS": "XPAR",
    "PAR": "XPAR",
    "EURONEXT AMSTERDAM": "XAMS",
    "AMSTERDAM": "XAMS",
    "AMS": "XAMS",
    "SIX SWISS EXCHANGE": "XSWX",
    "SWISS EXCHANGE": "XSWX",
    "NYSE": "XNYS",
    "NYQ": "XNYS",
    "NEW YORK STOCK EXCHANGE": "XNYS",
    "NASDAQ": "NASDAQ",
    "NMS": "NASDAQ",
    "NGM": "NASDAQ",
    "NCM": "NASDAQ",
    "NASDAQGS": "NASDAQ",
    "NASDAQGM": "NASDAQ",
    "NASDAQCM": "NASDAQ",
    "NYSEARCA": "XNYS",
    "PCX": "XNYS",
    "ASE": "XNYS",
}


@dataclass(frozen=True)
class ListingCalendar:
    name: str
    fallback: bool = False
    source: str = "listing"


def resolve_calendar(
    card: dict, policy: AutomationPolicy, *, quotes: bool = False
) -> ListingCalendar:
    override = policy.card_calendars.get(str(card["id"]))
    if override:
        return ListingCalendar(override, source="override")
    ticker = yahoo_symbol_for_card(card) or ""
    suffix = ticker.rsplit(".", 1)[-1] if "." in ticker else ""
    exchange = str(card.get("exchange") or "").strip().upper()
    by_exchange = _EXCHANGE.get(exchange) or (
        exchange if exchange in calendar_names() else None
    )
    yahoo_listing = (
        quotes
        or card.get("instrument_type") in {"stock", "index"}
        or (card.get("instrument_type") == "bond" and card.get("yahoo_symbol"))
    )
    if yahoo_listing and suffix in _SUFFIX:
        return ListingCalendar(_SUFFIX[suffix], source="yahoo")
    if (
        yahoo_listing
        and card.get("yahoo_symbol")
        and "." not in ticker
        and "=" not in ticker
        and not ticker.startswith("^")
    ):
        return ListingCalendar(
            by_exchange if by_exchange in {"XNYS", "NASDAQ"} else "XNYS", source="yahoo"
        )
    if by_exchange:
        return ListingCalendar(by_exchange)
    if suffix in _SUFFIX:
        return ListingCalendar(_SUFFIX[suffix], source="yahoo")
    if card.get("instrument_type") in {"bond", "certificate"} and not card.get(
        "yahoo_symbol"
    ):
        return ListingCalendar("XMIL", source="borsaitaliana")
    # Un ticker senza suffisso non prova da solo che il listing sia americano.
    return ListingCalendar(policy.default_calendar, fallback=True, source="default")


def daily_cutoff(now: datetime, policy: AutomationPolicy) -> datetime:
    local = now.astimezone(ZoneInfo(policy.timezone))
    cutoff = daily_due(policy.default_calendar, local.date(), policy)
    if now.astimezone(UTC) >= cutoff.astimezone(UTC):
        return cutoff
    return daily_due(policy.default_calendar, local.date() - timedelta(days=1), policy)


def expected_session(name: str, cutoff: datetime) -> date:
    """Seduta più recente già chiusa all'orario del giro giornaliero.

    Alle 19:00 è quella del giorno per Milano (chiude alle 17:30), la
    precedente per New York (chiude alle 22:00 italiane). Alle 10:00 è la
    seduta del giorno prima, per tutte le borse europee.
    """
    cal = calendar(name, cutoff.year)
    session = cal.date_to_session(pd.Timestamp(cutoff.date()), direction="previous")
    if cal.session_close(session) > pd.Timestamp(cutoff.astimezone(UTC)):
        session = cal.previous_session(session)
    return session.date()


def daily_due(name: str, day: date, policy: AutomationPolicy) -> datetime:
    local = datetime.combine(
        day, time.fromisoformat(policy.history_time), ZoneInfo(policy.timezone)
    )
    # fold=0 sceglie la prima occorrenza in autunno. Il round-trip sposta
    # avanti dell'ampiezza del salto un orario inesistente in primavera.
    return local.astimezone(UTC).astimezone(local.tzinfo)


def next_history(name: str, now: datetime, policy: AutomationPolicy) -> datetime:
    local = now.astimezone(ZoneInfo(policy.timezone))
    for offset in range(370):
        day = local.date() + timedelta(days=offset)
        due = daily_due(name, day, policy)
        # Il giro serve solo se da quello precedente si è chiusa una seduta.
        if due.astimezone(UTC) > now.astimezone(UTC) and expected_session(
            name, due
        ) > expected_session(name, daily_due(name, day - timedelta(days=1), policy)):
            return due
    raise ValueError("Nessuna seduta disponibile nel calendario.")


def weekly_cycle(cutoff: datetime, weekday: int) -> date:
    day = cutoff.date()
    return day - timedelta(days=(day.weekday() - weekday) % 7)


def holdings_due(name: str, cutoff: datetime, policy: AutomationPolicy) -> date | None:
    cycle = weekly_cycle(cutoff, policy.holdings_weekday)
    # La seduta precedente deve cadere almeno il giorno prima del ciclo:
    # un venerdì festivo sposta sabato al primo giorno dopo una nuova seduta.
    return (
        cycle if expected_session(name, cutoff) >= cycle - timedelta(days=1) else None
    )


def quote_slot(name: str, now: datetime, policy: AutomationPolicy) -> str | None:
    cal = calendar(name, now.year)
    minute = pd.Timestamp(now.astimezone(UTC)).floor("min")
    if not cal.is_open_on_minute(minute, ignore_breaks=False):
        return None
    session = cal.minute_to_session(minute)
    opening = cal.session_open(session).to_pydatetime()
    closing = cal.session_close(session).to_pydatetime()
    if now >= closing:
        return None
    window = policy.market_windows.get(name)
    if window:
        local = now.astimezone(cal.tz)
        start = datetime.combine(local.date(), time.fromisoformat(window.start), cal.tz)
        end = datetime.combine(local.date(), time.fromisoformat(window.end), cal.tz)
        if not start <= local < end:
            return None
        opening = max(opening, start)
    interval = timedelta(minutes=policy.quote_interval_minutes)
    slot = opening + ((now - opening) // interval) * interval
    return slot.astimezone(UTC).isoformat()


def next_quote(name: str, now: datetime, policy: AutomationPolicy) -> datetime | None:
    # Interrogazione per seduta, senza costruire una griglia di minuti per mesi.
    cal = calendar(name, now.year)
    for session in cal.sessions_in_range(
        pd.Timestamp(now.date() - timedelta(days=1)),
        pd.Timestamp(now.date() + timedelta(days=14)),
    ):
        opening = cal.session_open(session).to_pydatetime()
        closing = cal.session_close(session).to_pydatetime()
        window = policy.market_windows.get(name)
        if window:
            local_day = opening.astimezone(cal.tz).date()
            opening = max(
                opening,
                datetime.combine(local_day, time.fromisoformat(window.start), cal.tz),
            )
            closing = min(
                closing,
                datetime.combine(local_day, time.fromisoformat(window.end), cal.tz),
            )
        interval = timedelta(minutes=policy.quote_interval_minutes)
        candidate = (
            opening
            if now < opening
            else opening + (((now - opening) // interval) + 1) * interval
        )
        while candidate < closing:
            if quote_slot(name, candidate, policy):
                return candidate
            candidate += interval
    return None
