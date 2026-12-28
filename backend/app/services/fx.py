from __future__ import annotations

from datetime import date, timedelta
from functools import wraps
from typing import Any

from app.core.diagnostics import diagnostics
from app.db.cache import (
    get_latest_price,
    get_price_coverage,
    get_valuation_prices,
)
from app.services.acquisition_lock import card_lock
from app.services.download_activity import download_activity
from app.services.errors import ServiceError
from app.services.network_env import provider_network_env
from app.services.price_freshness import (
    MIN_REFETCH_MINUTES,
    SkipReason,
    asked_recently,
    skip_reason,
)
from app.services.price_ingestion import persist_history, price_attempt
from app.services.price_validation import validation_details
from app.services.provider_contract import ProviderFailure, provider_error_code
from app.services.providers import get_provider


def _serialize_fx(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with card_lock("__fx__"):
            return function(*args, **kwargs)

    return wrapped


class FxError(ServiceError):
    pass


# Tutti i controvalori dell'app sono espressi in questa valuta.
BASE_CURRENCY = "EUR"

# I tassi vivono nella cache prezzi come qualunque altra serie Yahoo: il simbolo
# 'USDEUR=X' quota gli euro necessari a comprare un dollaro.
FX_PROVIDER = "yahoo"
_FX_PROVIDER = FX_PROVIDER

# Giorni di storico richiesti a Yahoo: bastano a superare weekend e festivi.
_LOOKBACK_DAYS = 10


def normalize_currency(value: Any) -> str | None:
    text = str(value or "").strip().upper()
    return text or None


def fx_symbol(currency: str) -> str:
    return f"{currency.upper()}EUR=X"


def get_rate(currency: Any) -> dict[str, Any] | None:
    """Euro per un'unita' della valuta indicata, dalla cache locale.

    Ritorna None se il tasso non e' ancora stato scaricato: chi valorizza deve
    escludere la posizione e segnalarlo, non assumere 1:1.
    """
    normalized = normalize_currency(currency)
    if normalized is None or normalized == BASE_CURRENCY:
        # Una scheda senza valuta e' trattata come gia' espressa in euro.
        return {"currency": BASE_CURRENCY, "rate": 1.0, "rate_date": None}

    price = get_latest_price(_FX_PROVIDER, fx_symbol(normalized))
    if price is None or not price.get("price"):
        return None
    return {
        "currency": normalized,
        "rate": float(price["price"]),
        "rate_date": str(price["trade_date"]),
    }


def convert_to_eur(amount: float, currency: Any) -> float | None:
    """Converte un importo in euro, o None se manca il tasso in cache."""
    rate = get_rate(currency)
    if rate is None:
        return None
    return float(amount) * float(rate["rate"])


@_serialize_fx
def refresh_rates(
    currencies: list[str],
    start_date: date | None = None,
    *,
    force: bool = False,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    """Scarica i tassi verso l'euro per le valute indicate.

    Come per i prezzi, il download avviene solo su richiesta esplicita: il resto
    dell'app legge unicamente la cache. 'start_date' serve a chi ha bisogno
    dello storico (la curva del valore di un portafoglio) e non solo del tasso
    di oggi.

    E come i prezzi, cio' che e' gia' all'ultima seduta non si richiede. Prima
    non era cosi', e la riga dei cambi diceva "aggiornato" accanto a dodici
    righe che dicevano "non richiesto", nello stesso pannello e sulla stessa
    pressione: la sola voce che affermava di aver fatto qualcosa era quella che
    non aveva niente da fare.
    """
    wanted = _distinct_foreign_currencies(currencies)
    if not wanted:
        return []

    provider = get_provider(_FX_PROVIDER)
    end_date = end_date or date.today()
    results: list[dict[str, Any]] = []

    for currency in wanted:
        symbol = fx_symbol(currency)
        before = get_price_coverage(_FX_PROVIDER, symbol)
        skipped = _skipped_rate(currency, before, start_date, force=force)
        if skipped is not None:
            results.append(skipped)
            continue

        download_start = _download_start(symbol, start_date, end_date)
        try:
            with (
                download_activity.track("fx", label=f"{currency}/EUR"),
                price_attempt(_FX_PROVIDER, symbol),
            ):
                with provider_network_env():
                    payload = provider.download_history(
                        symbol, download_start, end_date, 0
                    )
                validation = persist_history(
                    _FX_PROVIDER,
                    symbol,
                    payload.metadata,
                    payload.prices,
                    expected={"currency": "EUR"},
                )
        except ProviderFailure as exc:
            diagnostics.emit(
                "provider.failed",
                level="ERROR",
                provider=_FX_PROVIDER,
                symbol=symbol,
                exc=exc,
            )
            results.append(
                {
                    "currency": currency,
                    "status": "error",
                    "error_code": provider_error_code(exc),
                    "message": str(exc),
                    **validation_details(exc),
                }
            )
            continue

        if not payload.prices:
            results.append(
                {
                    "currency": currency,
                    "status": "error",
                    "message": f"Nessun tasso di cambio disponibile per {currency}/EUR.",
                }
            )
            continue

        after = get_price_coverage(_FX_PROVIDER, symbol)
        rate = get_rate(currency)
        # 'Il fornitore ha risposto' e 'e' arrivato un tasso nuovo' sono due
        # fatti diversi, qui come per i prezzi: si guarda se la serie e'
        # avanzata, non se la chiamata e' andata a buon fine.
        advanced = bool(after.get("max_date")) and str(after.get("max_date")) > str(
            before.get("max_date") or ""
        )
        results.append(
            {
                "currency": currency,
                "status": "updated" if advanced else "unchanged",
                **validation.public(),
                "rate": rate["rate"] if rate else None,
                "rate_date": rate["rate_date"] if rate else None,
                "message": (
                    "Tasso aggiornato in cache."
                    if advanced
                    else "Nessun tasso nuovo: l'ultimo resta quello in cache."
                ),
            }
        )

    # Si fallisce solo se e' fallito tutto. Un tasso gia' a posto o senza novita'
    # e' un esito legittimo -- il piu' comune -- e trattarlo come errore
    # accenderebbe un banner rosso su una richiesta andata a buon fine.
    if results and all(result["status"] == "error" for result in results):
        details = "; ".join(
            f"{result['currency']}: {result.get('message')}" for result in results
        )
        error = FxError(details or "Aggiornamento dei tassi di cambio non riuscito.")
        codes = {result.get("error_code", "provider_error") for result in results}
        error.error_code = codes.pop() if len(codes) == 1 else "provider_error"
        error.results = results
        raise error

    return results


def _skipped_rate(
    currency: str,
    coverage: dict[str, Any],
    start_date: date | None,
    *,
    force: bool,
) -> dict[str, Any] | None:
    """L'esito di un tasso che non si e' chiesto, o None se va chiesto.

    C'e' una condizione che i prezzi non hanno: qui la richiesta puo' voler
    *allargare la storia all'indietro* -- e' cio' che fa la curva del valore
    quando si registra un'operazione piu' vecchia di tutti i tassi in cache. In
    quel caso la serie e' aggiornata in coda e monca in testa, e la regola del
    calendario ("sei all'ultima seduta") direbbe di saltare, lasciando la curva
    senza cambio proprio nel tratto che si voleva coprire.

    Il freno breve invece vale anche li', ed e' il motivo per cui i due casi si
    distinguono invece di annullare il salto in blocco: se la testa non e'
    arrivata due minuti fa non arriva adesso, e senza questo ogni pressione
    riscaricherebbe una storia che la fonte non ha.
    """
    if force:
        return None
    min_date = coverage.get("min_date")
    if not min_date:
        return None

    if start_date and start_date < date.fromisoformat(str(min_date)):
        # Manca la testa: qui il calendario non ha voce -- essere all'ultima
        # seduta non dice niente su quanto indietro arriva la serie -- e decide
        # il solo freno breve.
        if not asked_recently(coverage):
            return None
        reason: SkipReason = "just_asked"
    else:
        found = skip_reason(coverage)
        if found is None:
            return None
        reason = found

    last = coverage.get("max_date")
    return {
        "currency": currency,
        "status": "skipped",
        "rate": (get_rate(currency) or {}).get("rate"),
        "rate_date": str(last) if last else None,
        "message": (
            f"Già aggiornato al {last}: nessuna seduta nuova da scaricare."
            if reason == "up_to_date"
            else f"Chiesto meno di {MIN_REFETCH_MINUTES} minuti fa: la fonte non "
            f"aveva ancora niente dopo il {last}."
        ),
    }


def _download_start(symbol: str, start_date: date | None, end_date: date) -> date:
    """Da quale data riscaricare un tasso, dato cio' che c'e' gia' in cache.

    Un tasso di cambio passato non viene mai riscritto: l'EUR/USD del 3 marzo
    2024 resta quello per sempre, quindi basta scaricare la coda mancante.
    NON vale per i prezzi: Yahoo ricalcola 'adj_close' all'indietro su tutta la
    serie a ogni stacco di dividendo, ed e' il motivo per cui _download_history
    riscarica sempre l'intero intervallo. Regole opposte, per una differenza
    reale nel dato: non uniformarle.
    """
    coverage = get_price_coverage(_FX_PROVIDER, symbol)
    min_date = coverage.get("min_date")
    max_date = coverage.get("max_date")

    if not max_date or not min_date:
        return start_date or (end_date - timedelta(days=_LOOKBACK_DAYS))
    if start_date and start_date < date.fromisoformat(str(min_date)):
        # Serve piu' storia di quella che abbiamo: una sola chiamata copre tutto.
        # Solo una richiesta esplicita allarga all'indietro: il lookback di
        # default serve a rinfrescare il tasso di oggi, non a rifare la serie.
        return start_date
    return date.fromisoformat(str(max_date))


def get_rate_on(currency: Any, day: date, start_date: date) -> float | None:
    """get_rate_series(currency, start_date, day).get(day), senza costruire la serie."""
    normalized = normalize_currency(currency)
    if normalized is None or normalized == BASE_CURRENCY:
        return 1.0 if start_date <= day else None
    price = get_latest_price(_FX_PROVIDER, fx_symbol(normalized), until=day)
    earliest = start_date - timedelta(days=_LOOKBACK_DAYS)
    if (
        day < start_date
        or price is None
        or not price.get("price")
        or str(price["trade_date"]) < earliest.isoformat()
    ):
        return None
    return float(price["price"])


def get_rate_series(
    currency: Any,
    start_date: date,
    end_date: date,
    *,
    max_age_days: int | None = None,
) -> dict[date, float]:
    """Euro per un'unita' di valuta, giorno per giorno, dalla cache locale.

    L'ultimo tasso noto vale anche per i giorni senza quotazione (weekend e
    festivi). All'indietro invece non si riporta nulla: prima del primo tasso
    disponibile la data semplicemente non compare, e chi valorizza deve
    escludere la posizione, non assumere 1:1.
    """
    days = _days_between(start_date, end_date)
    normalized = normalize_currency(currency)
    if normalized is None or normalized == BASE_CURRENCY:
        return dict.fromkeys(days, 1.0)

    # Si parte un po' prima: il tasso del venerdi' precedente vale per il lunedi'.
    rows = get_valuation_prices(
        _FX_PROVIDER,
        fx_symbol(normalized),
        start_date - timedelta(days=_LOOKBACK_DAYS),
        end_date,
    )
    known = {
        date.fromisoformat(str(row["date"])): float(row["price"])
        for row in rows
        if row.get("price")
    }

    series: dict[date, float] = {}
    last_known: float | None = None
    last_date: date | None = None
    for day in _days_between(start_date - timedelta(days=_LOOKBACK_DAYS), end_date):
        if day in known:
            last_known = known[day]
            last_date = day
        fresh = max_age_days is None or (
            last_date is not None and (day - last_date).days <= max_age_days
        )
        if last_known is not None and day >= start_date and fresh:
            series[day] = last_known
    return series


def _days_between(start_date: date, end_date: date) -> list[date]:
    return [
        start_date + timedelta(days=offset)
        for offset in range((end_date - start_date).days + 1)
    ]


def list_rates(currencies: list[str] | None = None) -> list[dict[str, Any]]:
    """Tassi in cache per le valute indicate, con quelli mancanti a rate None."""
    wanted = _distinct_foreign_currencies(currencies or [])
    rates: list[dict[str, Any]] = [
        {"currency": BASE_CURRENCY, "rate": 1.0, "rate_date": None}
    ]
    for currency in wanted:
        rate = get_rate(currency)
        rates.append(rate or {"currency": currency, "rate": None, "rate_date": None})
    return rates


def currencies_in_use(user_id: str) -> list[str]:
    """Valute che l'app deve saper convertire: quelle delle schede e dei conti."""
    from app.db.accounts import list_account_currencies
    from app.db.instrument_cards import list_card_currencies

    return _distinct_foreign_currencies(
        [*list_card_currencies(), *list_account_currencies(user_id)]
    )


def _distinct_foreign_currencies(currencies: list[str]) -> list[str]:
    seen: list[str] = []
    for value in currencies:
        normalized = normalize_currency(value)
        if normalized and normalized != BASE_CURRENCY and normalized not in seen:
            seen.append(normalized)
    return sorted(seen)
