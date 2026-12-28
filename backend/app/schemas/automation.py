"""Configurazione condivisa dell'acquisizione automatica."""

from __future__ import annotations

from datetime import time
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from app.schemas.base import BaseModel


class MarketWindow(BaseModel):
    start: str = "09:00"
    end: str = "17:30"

    @field_validator("start", "end")
    @classmethod
    def valid_time(cls, value: str) -> str:
        parsed = time.fromisoformat(value)
        if parsed.tzinfo or len(value) != 5:
            raise ValueError("Usa un orario HH:MM senza fuso.")
        return parsed.strftime("%H:%M")

    @model_validator(mode="after")
    def ordered(self):
        if self.start >= self.end:
            raise ValueError("La fine della fascia deve seguire l'inizio.")
        return self


class RetentionPolicy(BaseModel):
    weekly_months: int = Field(default=1, ge=1, le=120)
    monthly_months: int = Field(default=3, ge=1, le=120)
    quarterly_years: int = Field(default=3, ge=1, le=100)

    @model_validator(mode="after")
    def ordered(self):
        if not self.weekly_months <= self.monthly_months <= self.quarterly_years * 12:
            raise ValueError("Le soglie di conservazione devono essere crescenti.")
        return self


class AutomationPolicy(BaseModel):
    enabled: bool = False
    history_enabled: bool = True
    quotes_enabled: bool = True
    fx_enabled: bool = True
    holdings_enabled: bool = True
    # Le chiusure di Milano escono entro sera: la seduta si scarica il giorno
    # stesso, e una chiusura ancora assente si ritenta ogni history_retry_minutes.
    # Due ore: i NAV Morningstar arrivano il giorno dopo, e ogni tentativo apre
    # il browser.
    history_time: str = "19:00"
    history_retry_minutes: int = Field(default=120, ge=15, le=1440)
    timezone: str = "Europe/Rome"
    # Solo con un utente collegato: all'arrivo e poi a ogni intervallo di borsa aperta.
    quote_interval_minutes: int = Field(default=15, ge=5, le=1440)
    holdings_weekday: int = Field(default=5, ge=0, le=6)
    # Cripto: un giro al giorno, anche nel fine settimana; solo se qualcuno ha
    # la sezione accesa.
    crypto_prices_enabled: bool = True
    crypto_balances_enabled: bool = True
    crypto_time: str = "07:00"
    default_calendar: str = "XMIL"
    market_windows: dict[str, MarketWindow] = Field(default_factory=dict)
    card_calendars: dict[str, str] = Field(default_factory=dict)
    retention: RetentionPolicy = Field(default_factory=RetentionPolicy)

    @field_validator("history_time", "crypto_time")
    @classmethod
    def valid_time(cls, value: str) -> str:
        return MarketWindow.valid_time(value)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Fuso orario IANA non riconosciuto.") from exc
        return value

    @model_validator(mode="after")
    def valid_calendars(self):
        from app.services.market_calendar import calendar_names

        names = set(calendar_names())
        used = {
            self.default_calendar,
            *self.market_windows,
            *self.card_calendars.values(),
        }
        if not used <= names:
            raise ValueError("Calendario di borsa non riconosciuto.")
        return self


class AutomationActivity(BaseModel):
    target: str
    item_key: str
    status: str
    last_attempt_at: str | None = None
    last_success_at: str | None = None
    message: str | None = None


class AutomationCardStatus(BaseModel):
    holdings_download_policy: Literal["enabled", "paused", "not_applicable"] = "enabled"
    card_id: str
    name: str
    instrument_type: str
    history_calendar: str
    quote_calendar: str
    fallback: bool
    calendar_error: str | None = None
    next_history_at: str | None = None
    next_quote_at: str | None = None
    next_holdings_at: str | None = None
    activities: list[AutomationActivity]


class DaySpan(BaseModel):
    start: str
    end: str


class MarketSession(DaySpan):
    #: La fascia dei prezzi correnti dentro la seduta (uguale senza fascia).
    quotes_start: str
    quotes_end: str


class DayMarket(BaseModel):
    calendar: str
    sessions: list[MarketSession]


class DayMark(BaseModel):
    at: str
    status: str


class DayHistory(BaseModel):
    #: Il giro di oggi, se deve ancora arrivare.
    at: str | None = None
    #: I ritentativi delle chiusure in ritardo da qui a mezzanotte.
    retries: list[str] = Field(default_factory=list)


class AutomationDay(BaseModel):
    """La giornata nel fuso delle Automazioni, da mezzanotte a mezzanotte."""

    date: str
    start: str
    end: str
    now: str
    markets: list[DayMarket]
    presence: list[DaySpan]
    #: I giri eseguiti oggi per tipo, uno per minuto con l'esito peggiore.
    runs: dict[str, list[DayMark]]
    history: DayHistory


class AutomationSummary(BaseModel):
    """L'ultimo esito delle voci di un tipo: quante per stato, e quando."""

    target: str
    at: str | None = None
    counts: dict[str, int]
    #: Per i cambi, le valute.
    keys: list[str] = Field(default_factory=list)


class AutomationBackup(BaseModel):
    enabled: bool = False
    time: str = "03:00"
    timezone: str = "Europe/Rome"
    next_at: str | None = None
    last_at: str | None = None
    last_status: str | None = None
    last_message: str | None = None


class MarketHours(BaseModel):
    open: str
    close: str
    timezone: str


class AutomationCrypto(BaseModel):
    """Il giro quotidiano delle cripto: c'e' se qualcuno ha la sezione accesa."""

    users: int = 0
    time: str = "07:00"
    next_at: str | None = None
    prices: AutomationActivity | None = None
    balances: list[AutomationActivity] = Field(default_factory=list)


class AutomationOverview(BaseModel):
    policy: AutomationPolicy
    #: La seduta regolare delle borse in uso, nell'ora locale della borsa.
    market_hours: dict[str, MarketHours] = Field(default_factory=dict)
    users_present: bool = False
    day: AutomationDay | None = None
    summary: list[AutomationSummary] = Field(default_factory=list)
    next_quote_at: str | None = None
    backup: AutomationBackup | None = None
    crypto: AutomationCrypto | None = None
    calendars: list[str]
    cards: list[AutomationCardStatus]
    pending_count: int
    running_count: int
    fx: list[AutomationActivity]


class AutomationRun(BaseModel):
    id: str
    target: str
    item_key: str
    label: str
    due_key: str
    expected_date: str | None = None
    calendar: str | None = None
    status: str
    started_at: str
    finished_at: str | None = None
    result: dict


class AutomationRunList(BaseModel):
    results: list[AutomationRun]
