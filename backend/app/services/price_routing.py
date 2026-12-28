"""Dove stanno i prezzi di una scheda: una risposta sola, per chi scrive e per
chi legge.

Prima erano due decisioni prese in due posti. `refresh_prices` sceglieva la
fonte da cui scaricare; `_price_providers` sceglieva l'ordine in cui cercare. Si
somigliavano abbastanza da sembrare la stessa cosa, e divergevano abbastanza da
non esserlo: un'azione senza `yahoo_symbol` esplicito veniva scritta sotto il
`primary_identifier` e cercata sotto il `canonical_symbol`, cioe' scritta in un
posto e letta in un altro. Il difetto non dava errore: dava una posizione che
diceva "nessun prezzo in cache" subito dopo un aggiornamento riuscito.

Qui la domanda e' una: *dove vive la serie di questa scheda?* Chi scrive prende
la prima risposta (`write_route`), chi legge le prova tutte in ordine
(`read_routes`), e chi vuole il prezzo di adesso chiede `quote_route`. Le tre
funzioni condividono la risoluzione dei simboli, quindi non possono piu'
allontanarsi in silenzio.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.services.instrument_search import normalize_isin
from app.services.isin import ISIN_SHAPE
from app.services.price_symbols import morningstar_symbol
from app.services.text import clean_text as _clean_text

#: Il suffisso che Yahoo attacca a un ticker per dire su che listino sta. La
#: mappa e' corta di proposito: copre i mercati su cui questa app compra
#: davvero, e un mercato che non c'e' fa ricadere sul ticker nudo -- che a volte
#: e' giusto (i titoli americani non hanno suffisso) e a volte no, ma in quel
#: caso la scheda ha un `yahoo_symbol` scritto a mano.
YAHOO_EXCHANGE_SUFFIXES = {
    "BORSA ITALIANA": ".MI",
    "MILAN": ".MI",
    "XMIL": ".MI",
    "XETRA": ".DE",
    "DEUTSCHE BOERSE XETRA": ".DE",
    "FRANKFURT": ".F",
    "LONDON STOCK EXCHANGE": ".L",
    "LSE": ".L",
    "EURONEXT PARIS": ".PA",
    "PARIS": ".PA",
    "EURONEXT AMSTERDAM": ".AS",
    "AMSTERDAM": ".AS",
    "SIX SWISS EXCHANGE": ".SW",
    "SWISS EXCHANGE": ".SW",
}

#: Le schede che *sono* la propria esposizione quotano per ISIN su Borsa
#: Italiana, e un ISIN come ticker Yahoo non vuol dire niente: senza un ticker
#: scritto a mano non c'e' niente da cercare.
_ISIN_QUOTED_TYPES = frozenset({"bond", "certificate"})

_PROVIDER_LABELS = {
    "morningstar": "Morningstar",
    "yahoo": "Yahoo Finance",
    "borsaitaliana": "Borsa Italiana",
    "manual": "prezzi registrati a mano",
    "computed": "rendimento fisso calcolato",
}


def provider_label(provider: str) -> str:
    return _PROVIDER_LABELS.get(provider, provider)


def _valid_isin(value: Any) -> str | None:
    """L'ISIN normalizzato, oppure niente se quello che c'e' non e' un ISIN.

    `normalize_isin` solleva, perche' nasce per la ricerca: chi digita un codice
    sbagliato deve sentirselo dire. Qui invece si sta solo chiedendo "questa
    scheda ha un ISIN?", e la risposta "no" e' legittima -- un'azione o un indice
    non ne hanno uno, e non e' un errore.
    """
    if not value:
        return None
    try:
        return normalize_isin(str(value))
    except ValueError:
        return None


def _isin_key(card_like: dict[str, Any]) -> str | None:
    """L'ISIN come *chiave di cache*, che e' una domanda diversa da "e' valido?".

    In cache c'e' quello che ci hanno scritto, codice di controllo o no. Chi
    legge deve ritrovarlo com'e': pretendere qui un ISIN valido significherebbe
    rendere invisibile una serie gia' scaricata, che e' esattamente il difetto
    che questo modulo esiste per chiudere. La validazione sta in write_route,
    dove serve davvero -- prima di chiamare una fonte esterna.

    Il ripiego sul `primary_identifier` vale solo se quello e' un ISIN: su
    un'azione e' il ticker, e 'ENI.MI' come chiave Borsa Italiana e' una rotta
    che non puo' contenere niente.
    """
    explicit = _clean_text(card_like.get("isin"))
    if explicit:
        return _normalized(explicit)

    identifier = _clean_text(card_like.get("primary_identifier"))
    if not identifier:
        return None
    identifier_type = str(card_like.get("primary_identifier_type") or "").lower()
    normalized = _normalized(identifier)
    if identifier_type == "isin" or ISIN_SHAPE.fullmatch(normalized):
        return normalized
    return None


def _normalized(value: str) -> str:
    return re.sub(r"[\s-]+", "", value).upper()


@dataclass(frozen=True)
class PriceRoute:
    """Una coppia (provider, simbolo) con il nome da mostrare a chi legge.

    E' la chiave della tabella `prices`: sotto questa coppia c'e' la serie, e
    sotto la stessa coppia c'e' l'eventuale quotazione corrente.
    """

    provider: str
    symbol: str

    @property
    def label(self) -> str:
        return provider_label(self.provider)

    def __str__(self) -> str:  # pragma: no cover - solo per i messaggi d'errore
        return f"{self.label} ({self.symbol})"


def yahoo_symbol_for_card(card_like: dict[str, Any]) -> str | None:
    """Il ticker Yahoo di una scheda, se ne ha uno ricavabile.

    Nell'ordine: quello scritto sulla scheda, che vince sempre perche' chi lo
    digita lo fa per correggere; poi il `primary_identifier`, ma solo quando non
    e' un ISIN, altrimenti si finirebbe a chiedere a Yahoo "IE00B4L5Y983"; poi
    il `canonical_symbol` con il suffisso del listino.
    """
    explicit = _clean_text(card_like.get("yahoo_symbol"))
    if explicit:
        return explicit.upper()

    instrument_type = str(card_like.get("instrument_type") or "etf")
    identifier = _clean_text(card_like.get("primary_identifier"))
    identifier_type = str(card_like.get("primary_identifier_type") or "").lower()
    if (
        identifier
        and instrument_type not in _ISIN_QUOTED_TYPES
        # Uno strumento identificato per nome (senza ISIN) non ha un ticker: il
        # nome come simbolo Yahoo sarebbe una richiesta a vuoto ogni giorno.
        and identifier_type not in {"isin", "name"}
        and _valid_isin(identifier) is None
    ):
        return identifier.upper()

    return _derived_yahoo_symbol(card_like)


def _derived_yahoo_symbol(card_like: dict[str, Any]) -> str | None:
    """Il ticker ricostruito dal simbolo canonico piu' il suffisso del listino."""
    symbol = _clean_text(card_like.get("canonical_symbol"))
    if not symbol:
        return None
    if "." in symbol:
        return symbol.upper()

    exchange = _clean_text(card_like.get("exchange"))
    suffix = YAHOO_EXCHANGE_SUFFIXES.get((exchange or "").upper())
    return f"{symbol.upper()}{suffix}" if suffix else symbol.upper()


def default_price_provider(instrument_type: str) -> str:
    """Il provider sotto cui vivono di norma i prezzi di una scheda.

    Morningstar per ETF e fondi, Yahoo per indici e azioni, Borsa Italiana per
    obbligazioni e certificati. Il manuale non e' il default di nessuno: era il
    ripiego delle obbligazioni finche' non avevano una fonte.
    """
    if instrument_type in {"index", "stock"}:
        return "yahoo"
    if instrument_type in _ISIN_QUOTED_TYPES:
        return "borsaitaliana"
    return "morningstar"


def price_symbol_for_card(
    card_id: str, card_like: dict[str, Any], provider: str
) -> str | None:
    """La chiave `symbol` sotto cui la serie di una scheda vive per un provider."""
    if provider in {"manual", "computed"}:
        return card_id
    if provider == "borsaitaliana":
        # Borsa Italiana quota per ISIN -- il MOT le obbligazioni, SeDeX e
        # Cert-X i certificati -- e l'ISIN e' anche la chiave in cache: nessun
        # identificativo di listing di mezzo, a differenza di Morningstar.
        return _isin_key(card_like)
    if provider == "yahoo":
        return yahoo_symbol_for_card(card_like)
    if provider == "morningstar":
        # I prezzi vivono sotto il securityID del listing, non sotto l'ISIN: lo
        # stesso ISIN e' quotato in piu' valute (vedi price_symbols).
        isin = _isin_key(card_like)
        return morningstar_symbol({**card_like, "isin": isin}) or isin
    return None


def write_route(card_id: str, card_like: dict[str, Any]) -> PriceRoute | None:
    """Dove va scritta la serie di questa scheda quando si aggiornano i prezzi.

    Una sola risposta: la fonte propria del tipo. Il ripiego -- un ETF che
    Morningstar non copre e che si va a prendere da Yahoo -- non sta qui, perche'
    non si sceglie in anticipo: si sceglie guardando l'errore della prima fonte.
    Quello che conta e' che la rotta scelta sia una di quelle che poi si leggono,
    ed e' l'invariante che i test verificano.

    L'unica eccezione al tipo e' l'obbligazione con un ticker Yahoo scritto a
    mano: chi lo scrive lo fa perche' quel titolo su Yahoo c'e' e sul MOT no, e
    la sua serie e' migliore. Non vale per i certificati, che su Yahoo non
    esistono: li' un ticker rimasto sulla scheda dirotterebbe la scrittura su
    una fonte vuota.
    """
    # Un rendimento fisso vince su tutto: la serie si calcola, non si scarica
    # (fixed_yield.sync_prices).
    if card_like.get("fixed_yield") is not None:
        return PriceRoute(provider="computed", symbol=card_id)
    pinned = card_like.get("price_provider")
    if pinned in {"yahoo", "morningstar", "borsaitaliana"}:
        symbol = price_symbol_for_card(card_id, card_like, pinned)
        return PriceRoute(provider=pinned, symbol=symbol) if symbol else None
    instrument_type = str(card_like.get("instrument_type") or "etf")
    if instrument_type == "bond":
        explicit = _clean_text(card_like.get("yahoo_symbol"))
        if explicit:
            return PriceRoute(provider="yahoo", symbol=explicit.upper())

    provider = default_price_provider(instrument_type)
    if provider == "borsaitaliana":
        # Qui si sta per chiamare Borsa Italiana, che interroga per ISIN: un
        # codice di controllo sbagliato non e' una serie da cercare, e' una
        # scheda da correggere. Meglio nessuna rotta e un messaggio chiaro che
        # una richiesta a vuoto.
        isin = _valid_isin(card_like.get("isin") or card_like.get("primary_identifier"))
        return PriceRoute(provider=provider, symbol=isin) if isin else None

    symbol = price_symbol_for_card(card_id, card_like, provider)
    return PriceRoute(provider=provider, symbol=symbol) if symbol else None


def quote_route(card_id: str, card_like: dict[str, Any]) -> PriceRoute | None:
    """Dove si prende il prezzo di *adesso* di questa scheda, se esiste.

    Non e' la stessa rotta della serie storica, e non e' una svista: un ETF ha
    il NAV su Morningstar, che e' di ieri, e un prezzo di mercato su Yahoo, che
    e' di adesso. Sono due numeri diversi e la scheda li vuole entrambi.

    Un'obbligazione non ce l'ha: il servizio grafici del MOT una riga per oggi
    non la pubblica proprio -- verificato, e scritto nella docstring di
    borsa_italiana._is_provisional. Restituire None qui e' la risposta giusta,
    non una mancanza: si valorizza con l'ultima chiusura.
    """
    instrument_type = str(card_like.get("instrument_type") or "etf")
    if instrument_type == "certificate":
        isin = _valid_isin(card_like.get("isin") or card_like.get("primary_identifier"))
        return PriceRoute(provider="borsaitaliana", symbol=isin) if isin else None
    if instrument_type == "bond":
        return None

    symbol = yahoo_symbol_for_card(card_like)
    return PriceRoute(provider="yahoo", symbol=symbol) if symbol else None


def read_routes(card_id: str, card_like: dict[str, Any]) -> list[PriceRoute]:
    """Dove cercare i prezzi di una scheda, dal piu' attendibile in giu'.

    Morningstar per primo, sotto il securityID del listing. Poi Yahoo. Poi Borsa
    Italiana, che quota per ISIN ed e' l'unica fonte di obbligazioni e
    certificati.

    Il manuale chiude la fila, ed e' li' che deve stare: e' cio' che si scrive
    quando nessuna fonte copre il titolo, o quando la fonte e' ferma. Anteporlo
    farebbe vincere un singolo prezzo digitato su una serie intera; chi legge
    (portfolios._source_chain) lo usa solo dopo l'ultima chiusura delle altre.
    """
    routes: list[PriceRoute] = []
    if card_like.get("fixed_yield") is not None:
        routes.append(PriceRoute(provider="computed", symbol=card_id))
    pinned = card_like.get("price_provider")
    providers = (
        (pinned,)
        if pinned in {"morningstar", "yahoo", "borsaitaliana"}
        else ("morningstar", "yahoo", "borsaitaliana")
    )
    for provider in providers:
        symbol = price_symbol_for_card(card_id, card_like, provider)
        if symbol:
            routes.append(PriceRoute(provider=provider, symbol=symbol))
    routes.append(PriceRoute(provider="manual", symbol=card_id))
    return routes
