"""Prezzi e anagrafica di obbligazioni e certificati quotati in Italia.

Morningstar copre fondi ed ETF, Yahoo indici e azioni, e in mezzo restavano le
obbligazioni e i certificati: nessuna delle due li quota per ISIN, e la scheda
si compilava a mano. Borsa Italiana li pubblica entrambi, ma non dallo stesso
rubinetto, e la differenza non e' un dettaglio di implementazione:

- le **obbligazioni** stanno sul servizio grafici storico (JSON), che dei
  certificati non sa niente -- interrogato con qualunque chiave risponde zero
  righe, non un errore;
- i **certificati** stanno sull'API che alimenta il grafico interattivo, che a
  sua volta di alcune obbligazioni ha meno storia: su un titolo del segmento
  professionale di ExtraMOT la serie si ferma tre anni prima di quella del
  servizio storico -- e si ferma li' anche sul sito, quindi non e' un modo
  sbagliato di chiedere.

Ognuna delle due fonti copre quello che l'altra non ha. Per questo il tipo di
strumento sceglie il canale una volta sola, e non si ripiega dall'uno all'altro:
un ripiego renderebbe non deterministica la provenienza di una serie, proprio
mentre 'resolve_price_series' e' scritto apposta per non mescolare due fonti
sullo stesso giorno della curva.

L'anagrafica viaggia su un terzo canale ancora, le pagine HTML del sito, con
etichette che cambiano da un mercato all'altro.

Nessuno di questi endpoint e' documentato: sono quelli che alimentano il sito.
Vivono qui, in un modulo solo, cosi' che a cambiare sia un modulo solo -- lo
stesso confinamento che 'morningstar.py' fa per mstarpy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import requests

from app.services.borsa_italiana_parsing import (
    coupon_frequency,
    iso_date,
    italian_number,
    maturity_date,
    page_fields,
    pick,
)
from app.services.instrument_metadata import normalize_currency
from app.services.price_validation import (
    PriceValidation,
    source_today,
    validate_identity,
    validate_quote,
    validate_window,
    validated_prices,
)
from app.services.text import clean_text as _clean_string


class BorsaItalianaDataError(Exception):
    def __init__(self, message: str, *, http_status: int | None = None):
        super().__init__(message)
        #: Lo stato HTTP della fonte, per la diagnostica.
        self.http_status = http_status


class BorsaItalianaNotFoundError(BorsaItalianaDataError):
    """La fonte risponde, ma non espone l'anagrafica richiesta."""


_CHART_URL = (
    "https://charts.borsaitaliana.it/charts/services/ChartWService.asmx/"
    "GetPricesWithVolume"
)

#: Il segmento dopo '/obbligazioni/' e' decorativo: la stessa pagina risponde per
#: un governativo canadese su ExtraMOT e per un BTP Italia. Verificato su tutti e
#: tre -- non serve sapere in anticipo di che titolo si tratta per costruire l'URL.
_PROFILE_URL = (
    "https://www.borsaitaliana.it/borsa/obbligazioni/mot/btp/scheda/{isin}.html"
)

_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
_TIMEOUT = 30

#: Il suffisso del mercato nella chiave del grafico. Vale per il MOT e per
#: l'ExtraMOT: un titolo del Tesoro canadese risponde con la stessa chiave.
_BOND_MARKET = "MOT"

#: Le finestre che il servizio accetta, dalla piu' stretta. Oltre i dieci anni la
#: risposta e' un oggetto vuoto, non un errore: chi chiede piu' storia di cosi'
#: riceve tutto quello che c'e', e il chiamante vede da se' dove parte la serie.
_TIMEFRAMES: tuple[tuple[str, int], ...] = (
    ("1y", 365),
    ("3y", 3 * 365),
    ("5y", 5 * 365),
    ("10y", 10 * 365),
)

#: Posizione dei campi nella riga del grafico:
#: [timestamp_ms, riferimento, apertura, massimo, minimo, ultimo, volume].
#:
#: Le colonne 1 e 5 sono DUE prezzi diversi, non un doppione: coincidono in circa
#: tre giorni su quattro e sono entrambe dentro il minimo/massimo di giornata. La
#: 1 e' il prezzo di riferimento -- confrontato con quello pubblicato sulla scheda
#: coincide al centesimo -- ed e' quello con cui a fine giornata si valorizzano le
#: posizioni. La 5 e' l'ultimo contratto, che puo' essere sottile e isolato, e per
#: valorizzare vale meno.
_TS, _REFERENCE, _OPEN, _HIGH, _LOW, _LAST, _VOLUME = range(7)


@dataclass(frozen=True)
class BorsaItalianaHistoryPayload:
    isin: str
    #: La finestra effettivamente richiesta: serve a spiegare, quando la serie
    #: parte piu' tardi del voluto, che il limite e' della fonte e non nostro.
    timeframe: str
    rows: list[dict[str, str | float | None]]
    instrument: dict[str, Any] = field(default_factory=dict)


class BorsaItalianaDataService:
    provider_name = "borsaitaliana"

    def fetch_history(
        self,
        isin: str,
        *,
        start_date: date,
        end_date: date,
    ) -> BorsaItalianaHistoryPayload:
        cleaned = _normalized_isin(isin)
        if end_date < start_date:
            raise BorsaItalianaDataError(
                "La data finale deve essere successiva a quella iniziale."
            )

        timeframe = _timeframe_for(start_date, end_date)
        raw = self._post_chart(cleaned, timeframe)
        rows = _price_records(raw, symbol=cleaned)
        if rows:
            validate_window(rows.validation, start_date, end_date)
        if not rows:
            eurotlx = self._eurotlx_history(
                cleaned, start_date=start_date, end_date=end_date
            )
            if eurotlx is not None:
                return eurotlx
            raise BorsaItalianaDataError(
                f"Nessuna quotazione disponibile su Borsa Italiana per {cleaned}: "
                "il titolo non risulta quotato sul MOT ne' su EuroTLX, oppure e' "
                "scaduto da piu' di dieci anni (oltre quel limite la fonte non "
                "conserva lo storico). Controlla l'ISIN sulla scheda."
            )

        instrument = self._profile_quietly(cleaned)
        validate_identity(rows.validation, instrument, {"isin": cleaned})
        return BorsaItalianaHistoryPayload(
            isin=cleaned,
            timeframe=timeframe,
            rows=rows,
            # L'anagrafica sta su un'altra pagina e vale una richiesta in piu':
            # senza la valuta, un titolo in dollari verrebbe trattato come se
            # fosse gia' in euro. Se la pagina non risponde si prosegue lo
            # stesso -- i prezzi ci sono, ed e' quello che era stato chiesto.
            instrument=instrument,
        )

    def _eurotlx_history(
        self, isin: str, *, start_date: date, end_date: date
    ) -> BorsaItalianaHistoryPayload | None:
        """Lo storico di un'obbligazione quotata su EuroTLX invece che sul MOT.

        Il servizio grafici del MOT, interrogato su un titolo di EuroTLX, risponde
        zero righe: e' il caso di molte obbligazioni estere (Treasury, emissioni
        bancarie in euro di emittenti stranieri). Lo storico c'e' lo stesso, sulla
        stessa API che serve i certificati, con i prezzi in percentuale del
        nominale come sul MOT. None se il titolo non e' su EuroTLX: allora resta
        l'errore di prima.
        """
        listing = resolve_listing(isin)
        if listing is None or listing.mic != _EUROTLX:
            return None
        service = BorsaItalianaCertificateService()
        exchange, token = service._chart_key(isin, listing.mic)
        period = certificate_period_for(start_date, end_date)
        payload = service._get_history(isin, exchange, token, period=period)
        rows = _certificate_records(payload, symbol=isin)
        if not rows:
            return None
        validate_window(rows.validation, start_date, end_date)
        # La valuta la dichiara la risposta dei prezzi: un Treasury quota in
        # dollari, e darlo per euro ne falserebbe il controvalore.
        currency = (
            normalize_currency(payload.get("currency"))
            if isinstance(payload, dict)
            else None
        )
        instrument = {
            "isin": isin,
            "exchange": "EuroTLX",
            **({"currency": currency} if currency else {}),
        }
        validate_identity(rows.validation, instrument, {"isin": isin})
        return BorsaItalianaHistoryPayload(
            isin=isin, timeframe=period, rows=rows, instrument=instrument
        )

    def fetch_profile(self, isin: str) -> dict[str, Any]:
        """Anagrafica del titolo dalla pagina scheda. Solleva se non e' leggibile."""
        cleaned = _normalized_isin(isin)
        try:
            response = requests.get(
                _PROFILE_URL.format(isin=cleaned),
                headers={"User-Agent": _USER_AGENT},
                timeout=_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise BorsaItalianaDataError(
                f"Scheda Borsa Italiana non raggiungibile per {cleaned}: {exc}"
            ) from exc

        if response.status_code == 404 or "ricerca-avanzata.html" in getattr(
            response, "url", ""
        ):
            raise BorsaItalianaNotFoundError(
                f"Anagrafica Borsa Italiana non trovata per {cleaned}."
            )
        if response.status_code != 200:
            raise BorsaItalianaDataError(
                f"Scheda Borsa Italiana non disponibile per {cleaned} "
                f"(HTTP {response.status_code}).",
                http_status=response.status_code,
            )

        fields = page_fields(response.text)
        if not fields:
            raise BorsaItalianaDataError(
                f"La scheda Borsa Italiana di {cleaned} non contiene i dati attesi: "
                "la pagina potrebbe essere cambiata."
            )
        profile = _profile_from_fields(fields)
        if profile.get("isin") != cleaned:
            raise BorsaItalianaDataError(
                f"L'ISIN della scheda Borsa Italiana non corrisponde a {cleaned}."
            )
        return profile

    # ------------------------------------------------------------------

    def _post_chart(self, isin: str, timeframe: str) -> Any:
        payload = {
            "request": {
                "SampleTime": "1d",
                "TimeFrame": timeframe,
                "RequestedDataSetType": "ohlc",
                "ChartPriceType": "price",
                "Key": f"{isin}.{_BOND_MARKET}",
                "OffSet": 0,
                # Ignorati dal servizio -- la finestra la decide TimeFrame -- ma
                # attesi nel corpo della richiesta.
                "FromDate": None,
                "ToDate": None,
                "UseDelay": False,
                "KeyType": "Topic",
                "KeyType2": "topic",
                "Language": "it-IT",
            }
        }
        try:
            response = requests.post(
                _CHART_URL,
                json=payload,
                headers={
                    "User-Agent": _USER_AGENT,
                    "Content-Type": "application/json",
                },
                timeout=_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise BorsaItalianaDataError(
                f"Download da Borsa Italiana fallito per {isin}: {exc}"
            ) from exc

        if response.status_code != 200:
            raise BorsaItalianaDataError(
                f"Borsa Italiana ha risposto HTTP {response.status_code} per {isin}.",
                http_status=response.status_code,
            )
        try:
            return response.json().get("d")
        except ValueError as exc:
            raise BorsaItalianaDataError(
                f"Risposta di Borsa Italiana non leggibile per {isin}: {exc}"
            ) from exc

    def _profile_quietly(self, isin: str) -> dict[str, Any]:
        try:
            return self.fetch_profile(isin)
        except BorsaItalianaDataError:
            return {}


def _normalized_isin(isin: Any) -> str:
    cleaned = (_clean_string(isin) or "").upper()
    if not cleaned:
        raise BorsaItalianaDataError(
            "Per i prezzi da Borsa Italiana serve l'ISIN del titolo."
        )
    return cleaned


def _timeframe_for(start_date: date, end_date: date) -> str:
    """La finestra piu' stretta che copre l'intervallo richiesto.

    Il servizio ignora FromDate e ToDate: l'unico modo di chiedere meno storia e'
    scegliere una finestra piu' corta. Quindi l'incrementale ha la granularita'
    della finestra, non del giorno -- un aggiornamento dopo due settimane scarica
    comunque un anno, che resta un decimo di quello che scaricherebbe altrimenti.
    """
    span = (end_date - start_date).days
    for timeframe, covered in _TIMEFRAMES:
        if span <= covered:
            return timeframe
    return _TIMEFRAMES[-1][0]


def _price_records(
    raw: Any, *, symbol: str = "borsaitaliana"
) -> list[dict[str, str | float | None]]:
    if raw is None or raw == {}:
        return []  # documented empty MOT response, not a malformed observation
    if not isinstance(raw, list):
        return validated_prices("borsaitaliana", symbol, [raw])

    fetched_at = datetime.now(UTC).isoformat()
    records: list[dict[str, str | float | None]] = []
    for row in raw:
        if not isinstance(row, (list, tuple)) or len(row) <= _VOLUME:
            records.append(row)
            continue
        trade_date = _date_from_epoch_ms(row[_TS])
        close = row[_REFERENCE]
        records.append(
            {
                "trade_date": trade_date.isoformat() if trade_date else None,
                "open": row[_OPEN],
                "high": row[_HIGH],
                "low": row[_LOW],
                "close": close,
                # Un'obbligazione non ha una serie total return: le cedole sono
                # operazioni del portafoglio, non un aggiustamento del prezzo.
                # Lasciare adj_close vuoto renderebbe la scheda inservibile come
                # riferimento nell'analisi, che quella colonna la legge.
                "adj_close": close,
                "volume": row[_VOLUME],
                "fetched_at": fetched_at,
            }
        )
    return validated_prices("borsaitaliana", symbol, records)


def _date_from_epoch_ms(value: Any) -> date | None:
    try:
        if isinstance(value, bool):
            return None
        return datetime.fromtimestamp(float(value) / 1000, UTC).date()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


# ----------------------------------------------------------------------
# Pagina scheda


def _profile_from_fields(fields: dict[str, str]) -> dict[str, Any]:
    """L'anagrafica del titolo, nei nomi che usa la scheda strumento.

    Ogni campo e' indipendente e opzionale: e' HTML di un sito che cambia, e una
    scheda compilata a meta' resta piu' utile di un errore. Cio' che manca si
    scrive a mano, come si faceva per tutto fino a ieri.
    """
    frequency, payments_per_year = coupon_frequency(pick(fields, "periodicitcedola"))
    return {
        "name": pick(fields, "denominazione"),
        "issuer": pick(fields, "emittente"),
        "currency": _currency(pick(fields, "valutadinegoziazioneliquidazione")),
        "exchange": pick(fields, "mercato"),
        "isin": pick(fields, "codiceisin"),
        "maturity_date": maturity_date(
            pick(fields, "scadenza"), pick(fields, "denominazione")
        ),
        "coupon_frequency": frequency,
        "coupon_rate": _annual_coupon(fields, payments_per_year),
        "min_lot": italian_number(pick(fields, "lottominimo")),
        "issuer_type": _issuer_type(pick(fields, "tipologia")),
        "day_count_convention": pick(fields, "basedicalcolo"),
        "quotation_mode": _quotation_mode(pick(fields, "modalitdinegoziazione")),
        "bond_structure": pick(fields, "strutturabond"),
    }


def _annual_coupon(
    fields: dict[str, str], payments_per_year: int | None
) -> float | None:
    """Il tasso annuo, da qualunque delle due caselle sia valorizzata.

    La scheda ne compila una sola: un BTP dichiara la cedola periodale (0,85 per
    un 1,7% semestrale) e lascia vuota l'annua, un eurobond fa l'opposto. Chi ne
    leggesse una soltanto perderebbe meta' dei titoli -- e prendendo il periodale
    per annuo dimezzerebbe la cedola di tutti gli altri.
    """
    annual = italian_number(pick(fields, "tassocedolasubaseannua"))
    if annual is not None:
        return annual
    periodic = italian_number(pick(fields, "tassocedolaperiodale"))
    if periodic is None or not payments_per_year:
        return None
    return round(periodic * payments_per_year, 6)


def _issuer_type(value: str | None) -> str | None:
    """Solo cio' che la scheda dice senza ambiguita'.

    La tipologia e' una categoria del sito, non un dato del titolo, e su un
    governativo estero arriva a dire "Eurobonds Republic of Italy" -- che per un
    titolo del Tesoro canadese e' semplicemente falso. Quando non e' chiara resta
    None, cioe' "non lo so": l'aliquota suggerita ricade sul 26%, e correggerla
    sulla scheda e' un attimo. Indovinare l'emittente dal nome sarebbe peggio.
    """
    if not value:
        return None
    if "titoli di stato" in value.lower():
        return "government"
    return None


def _quotation_mode(value: str | None) -> str | None:
    """'Corso Secco' -> clean, 'Tel Quel' -> dirty.

    Distingue chi quota al netto del rateo (che quindi va sommato al prezzo) da
    chi lo ha gia' dentro (e sommarlo lo conterebbe due volte).
    """
    if not value:
        return None
    text = value.strip().lower()
    if "secco" in text:
        return "clean"
    if "tel quel" in text or "telquel" in text:
        return "dirty"
    return None


def _currency(value: str | None) -> str | None:
    """'EUR/EUR' -> 'EUR'. La scheda riporta negoziazione e liquidazione insieme."""
    if not value:
        return None
    return normalize_currency(value.split("/")[0])


# ----------------------------------------------------------------------
# Dove e' quotato un ISIN

#: Il motore di ricerca del sito, l'unico posto che risponde "questo ISIN dove
#: sta" senza sapere in anticipo che strumento sia. La pagina elenca i listing
#: come link a una scheda generica, ed e' li' dentro che c'e' il mercato.
_SEARCH_URL = "https://www.borsaitaliana.it/borsa/searchengine/search.html"

_LISTING_PATTERN = re.compile(
    r"/borsa/search/scheda\.html\?code=([A-Z0-9]+)&(?:amp;)?mic=([A-Z0-9]+)",
    re.IGNORECASE,
)

#: I mercati su cui vive un certificato: SeDeX di Borsa Italiana e Cert-X di
#: EuroTLX. Gli altri codici che il motore restituisce (MOTX, XMOT, ETFP, XAMS)
#: sono obbligazioni ed ETF, e prendono un'altra strada.
#: EuroTLX: certificati (segmento Cert-X) e obbligazioni, sotto lo stesso MIC.
_EUROTLX = "ETLX"
CERTIFICATE_MARKETS = frozenset({"SEDX", _EUROTLX})


@dataclass(frozen=True)
class BorsaItalianaListing:
    isin: str
    #: Il MIC come lo scrive il sito: 'SEDX', 'ETLX', 'MOTX', 'XMOT', 'ETFP'...
    mic: str


def resolve_listing(isin: str) -> BorsaItalianaListing | None:
    """Su che mercato e' quotato un ISIN. None se il sito non lo conosce.

    None non e' un errore: e' la risposta "qui non e' quotato", e chi chiama la
    sa usare meglio di un'eccezione -- distingue il titolo che non c'e' dalla
    rete che non risponde, che invece solleva.

    Del primo listing, non di tutti: un certificato sta su un mercato solo. Un
    ETF ne ha due (Milano e Amsterdam) ma per quelli questa strada non si
    percorre, i prezzi arrivano da Morningstar.
    """
    cleaned = _normalized_isin(isin)
    try:
        response = requests.get(
            _SEARCH_URL,
            params={"q": cleaned},
            headers={"User-Agent": _USER_AGENT},
            timeout=_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise BorsaItalianaDataError(
            f"Ricerca su Borsa Italiana non riuscita per {cleaned}: {exc}"
        ) from exc

    if response.status_code != 200:
        raise BorsaItalianaDataError(
            f"Ricerca su Borsa Italiana non disponibile per {cleaned} "
            f"(HTTP {response.status_code}).",
            http_status=response.status_code,
        )

    for code, mic in _LISTING_PATTERN.findall(response.text):
        if code.upper() == cleaned:
            return BorsaItalianaListing(isin=cleaned, mic=mic.upper())
    return None


# ----------------------------------------------------------------------
# Certificati

#: La pagina del grafico interattivo. Non ci interessa il grafico: ci interessa
#: che dichiari, nell'HTML, il codice mercato e il token con cui il sito stesso
#: interroga la propria API dei prezzi.
_CHART_PAGE_URL = "https://grafici.borsaitaliana.it/interactive-chart/{isin}-{mic}"

_HISTORY_URL = (
    "https://grafici.borsaitaliana.it/api/instruments/{isin},{exchange},ISIN/"
    "history/period"
)

#: Tutto lo storico che la fonte conserva. Resta il default, perche' e' cio' che
#: serve la prima volta e quando non si sa cosa manca.
_HISTORY_PERIOD = "MAX"

#: Le finestre che l'API accetta, e quanti giorni coprono. Un intervallo di date
#: non lo accetta: come per le obbligazioni, l'unico modo di chiedere meno storia
#: e' scegliere una finestra piu' corta, quindi l'incrementale ha la granularita'
#: della finestra e non del giorno. Un aggiornamento quotidiano chiede '1M' --
#: qualche decina di righe invece di milleduecento.
_CERTIFICATE_PERIODS: tuple[tuple[str, int], ...] = (
    ("1M", 31),
    ("3M", 92),
    ("1Y", 366),
    ("2Y", 731),
    ("5Y", 1827),
)


def certificate_period_for(start_date: date, end_date: date) -> str:
    """La finestra piu' stretta che copre l'intervallo richiesto.

    Sopra i cinque anni si torna a MAX: e' l'unica finestra piu' larga che la
    fonte offre, e chiederla non lascia buchi in mezzo.
    """
    span = (end_date - start_date).days
    for period, covered in _CERTIFICATE_PERIODS:
        if span <= covered:
            return period
    return _HISTORY_PERIOD


#: 'exchcode' e 'token' dalla pagina del grafico. Il codice mercato NON e' il
#: MIC -- SeDeX risponde 'XMIL' -- e dedurlo da una tabella nostra vorrebbe dire
#: tenerla allineata a mano: meglio leggere quello che il sito usa davvero.
_CHART_ATTRIBUTE = r'(?<![\w-]){name}\s*=\s*"([^"]+)"'

#: Il token e' un JWT anonimo con scadenza lontanissima, uguale per tutti i
#: titoli: si rilegge quando serve, non a ogni richiesta. Non e' un contratto,
#: pero', ed e' per questo che un 401 lo butta via invece di arrendersi.
_chart_token: str | None = None


@dataclass(frozen=True)
class BorsaItalianaCertificatePayload:
    isin: str
    mic: str
    rows: list[dict[str, str | float | None]]
    instrument: dict[str, Any] = field(default_factory=dict)


class BorsaItalianaCertificateService:
    provider_name = "borsaitaliana"

    def fetch_history(
        self,
        isin: str,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> BorsaItalianaCertificatePayload:
        """Lo storico di un certificato, nella finestra piu' stretta che basta.

        Senza date si chiede MAX, che e' quello che serve la prima volta. Con le
        date si chiede la finestra che le copre: questa fonte non corregge il
        passato, quindi ripassare da capo su tutta la serie non aggiungerebbe
        niente a quello che c'e' gia'.
        """
        cleaned = _normalized_isin(isin)
        listing = self._certificate_listing(cleaned)
        exchange, token = self._chart_key(cleaned, listing.mic)

        period = (
            certificate_period_for(start_date, end_date or date.today())
            if start_date
            else _HISTORY_PERIOD
        )
        payload = self._get_history(cleaned, exchange, token, period=period)
        rows = _certificate_records(payload, symbol=cleaned)
        validate_window(
            rows.validation, start_date, end_date or source_today("Europe/Rome")
        )
        if not rows:
            raise BorsaItalianaDataError(
                f"Nessuna quotazione disponibile su Borsa Italiana per {cleaned}: "
                f"il titolo risulta quotato su {listing.mic} ma la fonte non ne "
                "pubblica lo storico."
            )

        instrument = self._profile_quietly(cleaned, listing.mic, payload)
        validate_identity(rows.validation, instrument, {"isin": cleaned})
        validate_identity(
            rows.validation,
            payload,
            {"isin": cleaned, "currency": instrument.get("currency")},
        )
        return BorsaItalianaCertificatePayload(
            isin=cleaned,
            mic=listing.mic,
            rows=rows,
            # Come per le obbligazioni: la valuta sta sull'anagrafica, e senza
            # un titolo in dollari verrebbe trattato come se fosse gia' in euro.
            # Qui c'e' una rete in piu' -- la risposta dei prezzi la valuta la
            # dichiara -- ma l'anagrafica porta anche tutto il resto.
            instrument=instrument,
        )

    def fetch_quote(self, isin: str) -> dict[str, Any] | None:
        """Il prezzo di adesso di un certificato. None se la seduta non e' aperta.

        Non serve un endpoint nuovo: e' esattamente la riga che _is_provisional
        scarta dallo storico. A seduta aperta questa API pubblica gia' una riga
        per oggi, e il suo 'closePx' e' il prezzo del momento -- quello che li'
        e' un problema (scriverlo fra le chiusure lo farebbe passare per la
        chiusura del giorno) qui e' esattamente cio' che si cerca.

        Il segnale resta 'setPx': finche' e' vuoto la giornata non e' chiusa e
        quel numero e' una quotazione corrente. Quando arriva, la riga diventa
        storia e questa funzione non ha piu' niente da dire -- il prezzo del
        giorno sta gia' in cache.
        """
        cleaned = _normalized_isin(isin)
        listing = self._certificate_listing(cleaned)
        exchange, token = self._chart_key(cleaned, listing.mic)
        payload = self._get_history(cleaned, exchange, token, period="1M")
        return _certificate_quote(payload, source_today("Europe/Rome"), symbol=cleaned)

    def fetch_profile(self, isin: str) -> dict[str, Any]:
        """Anagrafica del certificato. Solleva se il titolo non e' leggibile."""
        cleaned = _normalized_isin(isin)
        listing = self._certificate_listing(cleaned)
        profile = self._profile(cleaned, listing.mic)
        if profile.get("currency"):
            return profile
        # SeDeX la valuta non la scrive da nessuna parte: ne' sulla scheda, ne'
        # sull'anagrafica, ne' sui dati di mercato (verificato su tutte e tre).
        # La dichiara solo la risposta dei prezzi, e vale una richiesta corta:
        # senza, la scheda resta senza valuta e viene trattata come se fosse in
        # euro -- il che qui e' pure vero, ma per omissione invece che perche'
        # qualcuno l'ha letto. Su un Quanto in dollari sarebbe falso.
        currency = self._declared_currency(cleaned, listing.mic)
        return {**profile, "currency": currency} if currency else profile

    # ------------------------------------------------------------------

    def _certificate_listing(self, isin: str) -> BorsaItalianaListing:
        listing = resolve_listing(isin)
        if listing is None:
            raise BorsaItalianaNotFoundError(
                f"{isin} non risulta quotato su Borsa Italiana: controlla l'ISIN "
                "sulla scheda."
            )
        if listing.mic not in CERTIFICATE_MARKETS:
            raise BorsaItalianaDataError(
                f"{isin} e' quotato su {listing.mic}, che non e' un mercato di "
                "certificati (SeDeX o Cert-X): controlla il tipo della scheda."
            )
        return listing

    def _chart_key(self, isin: str, mic: str) -> tuple[str, str]:
        global _chart_token

        try:
            response = requests.get(
                _CHART_PAGE_URL.format(isin=isin, mic=mic),
                headers={"User-Agent": _USER_AGENT},
                timeout=_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise BorsaItalianaDataError(
                f"Pagina del grafico non raggiungibile per {isin}: {exc}"
            ) from exc

        if response.status_code != 200:
            raise BorsaItalianaDataError(
                f"Pagina del grafico non disponibile per {isin} "
                f"(HTTP {response.status_code}).",
                http_status=response.status_code,
            )

        exchange = _chart_attribute(response.text, "exchcode")
        token = _chart_attribute(response.text, "token")
        validate_identity(
            PriceValidation("borsaitaliana", isin),
            {"isin": _chart_attribute(response.text, "code")},
            {"isin": isin},
        )
        if not exchange or not token:
            raise BorsaItalianaDataError(
                f"La pagina del grafico di {isin} non dichiara il mercato e il "
                "token attesi: la fonte potrebbe essere cambiata."
            )
        _chart_token = token
        return exchange, token

    def _declared_currency(self, isin: str, mic: str) -> str | None:
        """La valuta che l'API dei prezzi dichiara. None se non si riesce a leggerla.

        Chiede la finestra piu' corta: interessa l'intestazione della risposta,
        non le righe.
        """
        try:
            exchange, token = self._chart_key(isin, mic)
            payload = self._get_history(isin, exchange, token, period="1M")
        except BorsaItalianaDataError:
            return None
        if not isinstance(payload, dict):
            return None
        return normalize_currency(payload.get("currency"))

    def _get_history(
        self, isin: str, exchange: str, token: str, period: str = _HISTORY_PERIOD
    ) -> Any:
        try:
            response = requests.get(
                _HISTORY_URL.format(isin=isin, exchange=exchange),
                params={
                    "period": period,
                    "adjustment": "true",
                    "add-last-price": "true",
                },
                headers={
                    "User-Agent": _USER_AGENT,
                    "Authorization": f"Bearer {token}",
                },
                timeout=_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise BorsaItalianaDataError(
                f"Download da Borsa Italiana fallito per {isin}: {exc}"
            ) from exc

        if response.status_code != 200:
            raise BorsaItalianaDataError(
                f"Borsa Italiana ha risposto HTTP {response.status_code} per {isin}.",
                http_status=response.status_code,
            )
        try:
            return response.json().get("history")
        except ValueError as exc:
            raise BorsaItalianaDataError(
                f"Risposta di Borsa Italiana non leggibile per {isin}: {exc}"
            ) from exc

    def _profile(self, isin: str, mic: str) -> dict[str, Any]:
        """L'anagrafica, dalle pagine che il mercato usa per pubblicarla.

        SeDeX ne usa due e non per capriccio: l'anagrafica ha il sottostante, le
        barriere e il nominale ma non il lotto minimo, che sta sulla scheda. Chi
        ne leggesse una sola perderebbe un campo per intero.
        """
        fields: dict[str, str] = {}
        errors: list[str] = []
        for template in _CERTIFICATE_PROFILE_URLS[mic]:
            try:
                page = self._page(template.format(isin=isin, mic=mic))
            except BorsaItalianaDataError as exc:
                errors.append(str(exc))
                continue
            on_page = page_fields(page)
            declared = _pick_certificate(on_page, "codiceisin") or _pick_certificate(
                on_page, "isin"
            )
            if declared and declared.upper() != isin:
                raise BorsaItalianaDataError(
                    f"L'ISIN della scheda Borsa Italiana non corrisponde a {isin}."
                )
            # La prima pagina vince sui campi che ripete: l'anagrafica e' la
            # fonte piu' completa, la scheda serve a completarla.
            for label, value in on_page.items():
                fields.setdefault(label, value)

        if not fields:
            raise BorsaItalianaDataError(
                "; ".join(errors)
                or (
                    f"La scheda Borsa Italiana di {isin} non contiene i dati "
                    "attesi: la pagina potrebbe essere cambiata."
                )
            )
        # L'identità è già stata verificata dal listing esatto restituito dal motore.
        return {**_certificate_profile_from_fields(fields, mic), "isin": isin}

    def _page(self, url: str) -> str:
        try:
            response = requests.get(
                url, headers={"User-Agent": _USER_AGENT}, timeout=_TIMEOUT
            )
        except requests.RequestException as exc:
            raise BorsaItalianaDataError(
                f"Scheda Borsa Italiana non raggiungibile: {exc}"
            ) from exc

        if response.status_code != 200:
            raise BorsaItalianaDataError(
                f"Scheda Borsa Italiana non disponibile (HTTP {response.status_code}).",
                http_status=response.status_code,
            )
        return response.text

    def _profile_quietly(self, isin: str, mic: str, payload: Any) -> dict[str, Any]:
        try:
            profile = self._profile(isin, mic)
        except BorsaItalianaDataError:
            profile = {}
        # La valuta la dichiara anche la risposta dei prezzi: se la pagina non
        # risponde e' l'unica che resta, e senza di lei un titolo in valuta
        # estera verrebbe contato come se fosse gia' in euro.
        if not profile.get("currency") and isinstance(payload, dict):
            currency = normalize_currency(payload.get("currency"))
            if currency:
                profile = {**profile, "currency": currency}
        return profile


def _chart_attribute(page: str, name: str) -> str | None:
    match = re.search(_CHART_ATTRIBUTE.format(name=name), page)
    return match.group(1).strip() if match else None


def _certificate_records(
    payload: Any, *, symbol: str = "borsaitaliana"
) -> list[dict[str, str | float | None]]:
    """Le righe giornaliere, dal formato dell'API a quello della cache.

    'closePx' e non 'lastPx': sono due prezzi diversi, e la distinzione e' la
    stessa gia' fatta per le obbligazioni. Il primo e' il prezzo di riferimento
    -- confrontato col "Prezzo di Riferimento di Chiusura" del listino ufficiale
    coincide al centesimo -- ed e' quello con cui si valorizzano le posizioni.
    Il secondo e' l'ultimo contratto, che su un certificato puo' essere un
    singolo scambio sottile. 'setPx', che pure c'e', e' il prezzo ufficiale:
    un terzo numero ancora, e non e' questo.
    """
    if not isinstance(payload, dict):
        return validated_prices("borsaitaliana", symbol, [None])
    rows = payload.get("historyDt")
    if not isinstance(rows, list):
        return validated_prices("borsaitaliana", symbol, [None])

    fetched_at = datetime.now(UTC).isoformat()
    today = source_today("Europe/Rome")
    excluded = 0
    records: list[dict[str, str | float | None]] = []
    for row in rows:
        if not isinstance(row, dict):
            records.append(row)
            continue
        trade_date = _date_from_compact(row.get("dt"))
        close = row.get("closePx")
        if trade_date == today and _is_provisional(row, trade_date, today):
            excluded += 1
            continue
        records.append(
            {
                "trade_date": trade_date.isoformat() if trade_date else None,
                "open": row.get("openPx"),
                "high": row.get("highPx"),
                "low": row.get("lowPx"),
                "close": close,
                # Un certificato non ha una serie total return: i premi sono
                # operazioni del portafoglio, non un aggiustamento del prezzo.
                # Stesso motivo per cui le obbligazioni fanno lo stesso.
                "adj_close": close,
                "volume": row.get("qty"),
                "fetched_at": fetched_at,
            }
        )
    return validated_prices("borsaitaliana", symbol, records, excluded=excluded)


def _certificate_quote(
    payload: Any, today: date, *, symbol: str = "quote"
) -> dict[str, Any] | None:
    """La riga provvisoria di oggi, letta come quotazione corrente.

    Il rovescio esatto di _certificate_records: quella scarta la riga che questa
    cerca. Fuori dalle ore di contrattazione non c'e' -- oppure c'e' ma ha gia'
    il suo 'setPx', ed e' storia -- e in quel caso non c'e' un prezzo di adesso
    da dare: chi chiama valorizzera' con l'ultima chiusura, che e' il
    comportamento giusto e non un ripiego.
    """
    report = PriceValidation("borsaitaliana", symbol, basis="quote")
    if not isinstance(payload, dict) or not isinstance(payload.get("historyDt"), list):
        report.issue("invalid_row", "row")
        report.require_valid()
    validate_identity(report, payload, {"isin": symbol if symbol != "quote" else None})
    found = None
    for row in payload["historyDt"]:
        if not isinstance(row, dict):
            report.issue("invalid_row", "row")
            continue
        trade_date = _date_from_compact(row.get("dt"))
        if trade_date is None or trade_date > today:
            report.issue("invalid_date", "trade_date")
            continue
        if not _is_provisional(row, trade_date, today):
            continue
        validate_quote(
            "borsaitaliana",
            symbol,
            {
                "price": row.get("closePx"),
                "previous_close": row.get("prevPx"),
                "currency": payload.get("currency"),
            },
        )
        price = float(row["closePx"])
        previous_close = float(row["prevPx"]) if row.get("prevPx") is not None else None
        candidate = {
            "price": price,
            "previous_close": previous_close,
            "change_pct": round((price / previous_close - 1) * 100, 4)
            if previous_close
            else None,
            "currency": normalize_currency(payload.get("currency")),
        }
        if found is not None and candidate != found:
            report.issue("conflicting_duplicate", "price", trade_date.isoformat())
        found = candidate
    report.require_valid()
    # La pagina non dice l'ora dell'ultimo scambio: l'istante e' quello della
    # lettura, e come tale va salvato, non come orario di mercato.
    return {**found, "fetched_at": datetime.now(UTC).isoformat()} if found else None


def _is_provisional(row: dict[str, Any], trade_date: date, today: date) -> bool:
    """La giornata di oggi, finche' non ha un prezzo ufficiale, non e' una chiusura.

    A seduta aperta questa API una riga per oggi ce l'ha gia', e il suo 'closePx'
    e' il prezzo del momento: scriverlo in cache lo farebbe passare per la
    chiusura del giorno, e li' resterebbe finche' qualcuno non riaggiorna dopo le
    17:30. Il servizio che serve le obbligazioni una riga per oggi non la
    pubblica proprio -- verificato sullo stesso BTP alla stessa ora -- quindi
    tenerla renderebbe i certificati diversi dai bond su un punto che riguarda
    la valorizzazione di tutte le posizioni.

    Il segnale e' 'setPx', il prezzo ufficiale, che viene fissato a fine giornata.
    Vale pero' solo per oggi: capitano giornate passate senza prezzo ufficiale
    (una ogni qualche anno, sui titoli piu' diversi) che un prezzo di riferimento
    ce l'hanno eccome, e buttarle vorrebbe dire perdere storia vera per prudenza
    mal riposta.
    """
    return trade_date >= today and row.get("setPx") is None


def _date_from_compact(value: Any) -> date | None:
    """'20260723' -> date(2026, 7, 23)."""
    text = str(value or "").strip()
    if len(text) != 8 or not text.isdigit():
        return None
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:]))
    except ValueError:
        return None


# ----------------------------------------------------------------------
# Anagrafica di un certificato

_CERTIFICATE_PROFILE_URLS: dict[str, tuple[str, ...]] = {
    "SEDX": (
        (
            "https://www.borsaitaliana.it/borsa/cw-e-certificates/"
            "dati-anagrafici.html?isin={isin}&mic={mic}&lang=it"
        ),
        # Il lotto minimo vive solo qui.
        (
            "https://www.borsaitaliana.it/borsa/cw-e-certificates/"
            "scheda/{isin}-{mic}.html?lang=it"
        ),
    ),
    "ETLX": (
        (
            "https://www.borsaitaliana.it/borsa/cw-e-certificates/eurotlx/"
            "dati-completi.html?isin={isin}&mic={mic}&lang=it"
        ),
    ),
}

#: Le due pagine dicono le stesse cose con parole diverse, e non e' un capriccio
#: del sito: sono due mercati con due schede. Tenerle in una mappa per mercato
#: -- invece di cercare l'una e poi l'altra sulla stessa pagina -- evita che
#: un'etichetta di SeDeX peschi per sbaglio un valore di Cert-X che si chiama
#: quasi uguale e vuol dire un'altra cosa.
_CERTIFICATE_LABELS: dict[str, dict[str, str]] = {
    "SEDX": {
        "name": "denominazione",
        "issuer": "emittente",
        "underlying": "sottostante",
        "certificate_type": "tipologiaacepi",
        "certificate_class": "classeacepi",
        "capital_barrier_pct": "barrieracapitale",
        "nominal_value": "valorenominale",
        "strike": "valoreiniziale",
        "min_lot": "lottominimo",
        "maturity_date": "scadenza",
        "first_trading_date": "datainizionegoziazioni",
        "last_trading_date": "ultimogiornonegoziazione",
        "autocallable": "autocallable",
    },
    "ETLX": {
        "name": "descrizione",
        "issuer": "emittente",
        "underlying": "sottostante",
        "certificate_type": "tipologiaacepi",
        "certificate_class": "tipologiastrumento",
        "currency": "valutadinegoziazione",
        "strike": "strike",
        "min_lot": "lottominimo",
        "maturity_date": "datadiscadenza",
    },
}

#: Le caselle che il sito lascia scritte cosi' quando non c'e' niente da dire.
#: Salvarle vorrebbe dire mettere la stringa "N.D." dove ci si aspetta un
#: numero, e mostrarla sulla scheda come se fosse un dato.
_NOT_AVAILABLE = {"nd", "na", "nondisponibile"}


def _certificate_profile_from_fields(
    fields: dict[str, str], mic: str
) -> dict[str, Any]:
    """L'anagrafica del certificato, nei nomi che usa la scheda strumento.

    Ogni campo e' indipendente e opzionale, per la stessa ragione dei bond: e'
    HTML di un sito che cambia, e una scheda compilata a meta' resta piu' utile
    di un errore.
    """
    labels = _CERTIFICATE_LABELS.get(mic, {})

    def value(key: str) -> str | None:
        label = labels.get(key)
        return _available(_pick_certificate(fields, label)) if label else None

    profile: dict[str, Any] = {
        "name": value("name"),
        "issuer": value("issuer"),
        "currency": _currency(value("currency")),
        "exchange": _CERTIFICATE_EXCHANGES.get(mic),
        "listing_market": mic,
        "underlying": value("underlying"),
        "certificate_type": _titled(value("certificate_type")),
        "certificate_class": _titled(value("certificate_class")),
        "capital_barrier_pct": italian_number(value("capital_barrier_pct")),
        "nominal_value": italian_number(value("nominal_value")),
        "strike": italian_number(value("strike")),
        "min_lot": italian_number(value("min_lot")),
        "maturity_date": iso_date(value("maturity_date")),
        "first_trading_date": iso_date(value("first_trading_date"), past=True),
        "last_trading_date": iso_date(value("last_trading_date")),
        "autocallable": _yes_no(value("autocallable")),
    }
    return {key: item for key, item in profile.items() if item is not None}


#: Come si chiama il mercato sulla scheda strumento. Il MIC e' un codice, e in
#: 'exchange' ci va un nome leggibile: e' il campo che si vede in elenco.
_CERTIFICATE_EXCHANGES = {"SEDX": "SeDeX", "ETLX": "Cert-X"}


def _pick_certificate(fields: dict[str, str], key: str) -> str | None:
    """Come 'pick', ma la tolleranza vale in una direzione sola.

    Un'etichetta puo' allungarsi da un titolo all'altro ('Valuta di
    Negoziazione' contro 'Valuta di Negoziazione/ Liquidazione'), e quella
    tolleranza serve anche qui. Non puo' pero' accorciarsi fino a diventare
    un'altra etichetta: la scheda Cert-X ha sia 'Tipologia ACEPI' -- la classe
    del certificato -- sia 'Tipologia', che vale 'CERT-X' e dice solo su che
    mercato siamo. Col confronto simmetrico dei bond, il giorno in cui la prima
    manca la seconda ne prende il posto, e la scheda dichiara come tipologia del
    prodotto il nome del segmento. Meglio un campo vuoto.
    """
    exact = fields.get(key)
    if exact:
        return exact
    for label, value in fields.items():
        if label.startswith(key):
            return value
    return None


def _available(value: str | None) -> str | None:
    """None su 'N.D.' e sulle sue varianti: non e' un valore, e' una casella vuota."""
    if not value:
        return None
    if re.sub(r"[^a-z]", "", value.lower()) in _NOT_AVAILABLE:
        return None
    return value


def _titled(value: str | None) -> str | None:
    """'EQUITY PROTECTION' -> 'Equity Protection'.

    Cert-X grida le tipologie in maiuscolo e SeDeX no: la stessa categoria
    finirebbe scritta in due modi, e in elenco sembrerebbero due cose diverse.
    """
    if not value:
        return None
    return value.title() if value.isupper() else value


def _yes_no(value: str | None) -> bool | None:
    """'Si'/'No' -> True/False. None quando la scheda non lo dice."""
    if not value:
        return None
    text = value.strip().lower()
    if text.startswith(("si", "sì", "yes")):
        return True
    if text.startswith("no"):
        return False
    return None
