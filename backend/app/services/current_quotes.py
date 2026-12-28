"""Il prezzo di adesso: dove si prende, dove si scrive, quando vale.

Il numero esisteva gia' -- «Leggi prezzo corrente» sulla scheda lo mostrava --
ma restava a schermo: non entrava in cache e non valorizzava niente. Chi voleva
sapere quanto vale il portafoglio adesso doveva scaricare dieci anni di storia
per ottenere la chiusura di ieri.

Qui la quotazione si scrive, in una tabella sua (`current_quotes`) che non e'
`prices`. La separazione non e' pignoleria: una chiusura e' il prezzo del
giorno, una quotazione e' il prezzo di un istante, e mescolarle farebbe entrare
un numero delle 11:20 di stamattina nel calcolo di TWR, volatilita' e drawdown
-- che si fanno sulle chiusure, e che darebbero un risultato diverso a ogni
sguardo.

Chi la usa e' `portfolios.resolve_latest_price`, e la usa a una condizione sola:
che sia piu' recente dell'ultima chiusura disponibile. Appena la chiusura del
giorno arriva, la quotazione di quel giorno ha finito il suo lavoro.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.core.diagnostics import diagnostics
from app.db.cache import get_current_quote
from app.services.acquisition_lock import card_operation
from app.services.borsa_italiana import (
    BorsaItalianaCertificateService,
    BorsaItalianaDataError,
)
from app.services.price_ingestion import persist_quote, price_attempt
from app.services.price_routing import PriceRoute, quote_route
from app.services.price_validation import validation_details
from app.services.provider_contract import ProviderFailure, provider_error_code
from app.services.quotes import QuoteService

#: Quanto resta valida una quotazione prima di essere solo un numero vecchio.
#: Ventiquattro ore: entro quel giro la quotazione di ieri sera e' ancora il
#: prezzo piu' recente che si conosca, oltre no -- e comunque a quel punto la
#: chiusura del giorno esiste, ed e' lei a vincere.
QUOTE_MAX_AGE_HOURS = 24

QuoteStatus = Literal["updated", "unavailable", "error"]


@dataclass(frozen=True)
class QuoteOutcome:
    """Com'e' andata la lettura del prezzo corrente di una scheda.

    'unavailable' non e' un errore ed e' importante che non lo sembri: di
    un'obbligazione il prezzo di adesso non esiste, e la posizione si valorizza
    all'ultima chiusura come ha sempre fatto.
    """

    status: QuoteStatus
    route: PriceRoute | None = None
    price: float | None = None
    message: str = ""
    validation: dict = field(default_factory=dict)
    error_code: str | None = None


@card_operation(activity="quotes")
def refresh_quote(card_id: str, card_like: dict[str, Any]) -> QuoteOutcome:
    """Chiede il prezzo di adesso alla fonte giusta per il tipo, e lo scrive."""
    route = quote_route(card_id, card_like)
    if route is None:
        return QuoteOutcome(
            status="unavailable",
            message=_no_quote_reason(str(card_like.get("instrument_type") or "etf")),
        )

    try:
        with price_attempt(route.provider, route.symbol, "quote"):
            if route.provider == "borsaitaliana":
                return _certificate_quote(route, card_like)
            return _yahoo_quote(route, card_like)
    except ProviderFailure as exc:
        diagnostics.emit(
            "refresh.quote_failed",
            level="ERROR",
            exc=exc,
            provider=route.provider,
            symbol=route.symbol,
            card_id=card_id,
            entity_type="card",
            entity_id=card_id,
            activity="quotes",
        )
        return QuoteOutcome(
            status="error",
            route=route,
            message=str(exc),
            validation=validation_details(exc),
            error_code=provider_error_code(exc),
        )


def current_quote_if_fresh(
    provider: str, symbol: str, now: datetime | None = None
) -> dict[str, Any] | None:
    """La quotazione in cache, se e' abbastanza recente da voler dire qualcosa."""
    quote = get_current_quote(provider, symbol)
    if quote is None:
        return None
    moment = now or datetime.now(UTC)
    fetched_at = _parse_moment(quote.get("fetched_at"))
    if fetched_at is None:
        return None
    if moment - fetched_at > timedelta(hours=QUOTE_MAX_AGE_HOURS):
        return None
    return quote


def _yahoo_quote(route: PriceRoute, expected: dict | None = None) -> QuoteOutcome:
    result = QuoteService().get_quotes([route.symbol]).results[0]
    if result.error or result.price is None:
        error = ProviderFailure(
            result.error or "Nessun prezzo corrente disponibile.",
            code=getattr(result, "error_code", None) or "empty_data",
        )
        error.results = [result.model_dump()]
        raise error

    validation = persist_quote(
        route.provider,
        route.symbol,
        {
            "price": result.price,
            "previous_close": result.previous_close,
            "change_pct": result.change_pct,
            "currency": result.currency,
            # Solo l'orario di mercato: se Yahoo non lo dice, resta vuoto e il
            # giorno si ricava dalla lettura, senza spacciarla per l'ora dello
            # scambio.
            "quoted_at": result.quoted_at,
            "fetched_at": result.fetched_at,
        },
        expected={"currency": (expected or {}).get("currency")},
    )
    return QuoteOutcome(
        status="updated",
        validation=validation.public(),
        route=route,
        price=result.price,
        message=f"Prezzo corrente {result.price} ({route.label}).",
    )


def _certificate_quote(route: PriceRoute, expected: dict | None = None) -> QuoteOutcome:
    try:
        quote = BorsaItalianaCertificateService().fetch_quote(route.symbol)
    except BorsaItalianaDataError as exc:
        diagnostics.emit(
            "provider.failed",
            level="ERROR",
            provider=route.provider,
            symbol=route.symbol,
            exc=exc,
        )
        raise ProviderFailure(
            "Lettura della quotazione Borsa Italiana non riuscita."
        ) from exc

    if quote is None:
        # Fuori dalle contrattazioni non c'e' un prezzo di adesso, e non e' un
        # guasto: c'e' la chiusura, che e' meglio.
        return QuoteOutcome(
            status="unavailable",
            route=route,
            message="Mercato chiuso: vale l'ultima chiusura.",
        )

    validation = persist_quote(
        route.provider,
        route.symbol,
        quote,
        expected={"currency": (expected or {}).get("currency")},
    )
    return QuoteOutcome(
        status="updated",
        validation=validation.public(),
        route=route,
        price=float(quote["price"]),
        message=f"Prezzo corrente {quote['price']} ({route.label}).",
    )


def _no_quote_reason(instrument_type: str) -> str:
    if instrument_type == "bond":
        return (
            "Borsa Italiana non pubblica un prezzo infragiornaliero per le "
            "obbligazioni: la posizione vale l'ultima chiusura."
        )
    return (
        "Nessun ticker da cui leggere il prezzo corrente: la posizione vale "
        "l'ultima chiusura."
    )


def _parse_moment(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    # Le date scritte senza fuso sono UTC: e' cosi' che le scriviamo noi.
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def quote_day(value: Any) -> str | None:
    """Il giorno di una quotazione, nel fuso di chi guarda.

    Le quotazioni si scrivono in UTC, ma il giorno con cui vanno confrontate --
    la data di una seduta di borsa -- e' un giorno locale. Prendere i primi
    dieci caratteri dell'istante UTC mescolava i due: fra mezzanotte e le due
    del mattino, in Italia, una quotazione appena letta risultava "di ieri" e
    perdeva contro la chiusura di ieri. Due ore di prezzo sbagliato al giorno, e
    una suite di test che passava o falliva a seconda dell'ora in cui la si
    lanciava.
    """
    moment = _parse_moment(value)
    return moment.astimezone().date().isoformat() if moment else None
