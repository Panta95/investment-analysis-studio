"""Quando un prezzo e' vecchio, e quando invece e' morto.

Sono due cose diverse e vanno dette diverse -- e' la regola che la app applica gia'
alle posizioni di un portafoglio (flag_stale_prices in position_freshness.py). Le
soglie stanno qui perche' la stessa domanda se la pone anche l'aggiornamento dei
prezzi, e due definizioni di "vecchio" che divergono nel tempo sono peggio di una
definizione sbagliata: darebbero due risposte diverse alla stessa domanda, nella
stessa pagina.

Nel portafoglio il segnale e' il *confronto con i pari*: se gli altri titoli quotano
e lui no, lui e' morto. Nell'aggiornamento i pari non ci sono -- si scarica un titolo
alla volta -- e il segnale disponibile e' un altro: il fornitore risponde, ma la serie
non avanza da troppo tempo. Diverso il segnale, identiche le soglie e le parole.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from app.schemas.market import PriceRefreshResult

_EXPECTED_SESSION: ContextVar[date | None] = ContextVar(
    "expected_price_session", default=None
)


@contextmanager
def expected_price_session(day: date):
    token = _EXPECTED_SESSION.set(day)
    try:
        yield
    finally:
        _EXPECTED_SESSION.reset(token)


#: Quanto puo' restare indietro il prezzo di un titolo rispetto agli ALTRI titoli del
#: portafoglio prima che sia sospetto. Dieci giorni coprono un ponte, una borsa chiusa,
#: un fondo che pubblica il NAV in ritardo; oltre, qualcosa non torna.
#:
#: E' anche la tolleranza che si concede a una serie che non avanza durante un
#: aggiornamento: sotto, e' semplicemente mercato chiuso.
PEER_LAG_DAYS = 10

#: Quanto possono essere vecchi i prezzi PIU' RECENTI del portafoglio prima di dire che
#: il controvalore non e' di oggi. E' un'altra domanda: qui non e' il titolo a essere
#: morto, sei tu che non hai aggiornato.
STALE_DAYS = 7

#: L'ora dopo la quale la seduta di oggi si considera chiusa e il prezzo di
#: chiusura pubblicato. Le borse europee chiudono alle 17:30, i dati definitivi
#: arrivano piu' tardi: le 19 danno il margine, e sbagliare per eccesso costa una
#: chiamata in piu', non un prezzo mancante.
SESSION_CLOSE_HOUR = 19

#: Quanto deve passare prima di richiedere una serie che la richiesta precedente
#: ha lasciato indietro. Un quarto d'ora: il tempo entro cui una fonte che non
#: aveva ancora il dato quasi certamente non lo ha nemmeno adesso.
MIN_REFETCH_MINUTES = 15

#: Perche' un aggiornamento non si e' fatto. Sono due ragioni diverse e vanno
#: dette diverse: la prima e' "non c'e' niente da prendere", la seconda e' "ho
#: appena guardato".
SkipReason = Literal["up_to_date", "just_asked"]


def days_between(start: str, end: str) -> int:
    """Giorni fra due date ISO. Zero se una delle due non e' leggibile: un dato
    illeggibile non deve diventare un allarme."""
    try:
        return (date.fromisoformat(end) - date.fromisoformat(start)).days
    except (TypeError, ValueError):
        return 0


def days_since(day: str | None) -> int | None:
    """Quanti giorni ha questa data. None se la data non c'e'."""
    if not day:
        return None
    return days_between(str(day), date.today().isoformat())


def is_dormant(last_date: str | None) -> bool:
    """La serie e' ferma da tanto da far sospettare che il titolo non quoti piu'.

    Non e' una certezza e non pretende di esserlo: un fondo puo' pubblicare il NAV con
    settimane di ritardo. Ma e' abbastanza per dirlo, invece di lasciar credere che il
    prezzo sia di oggi.
    """
    age = days_since(last_date)
    return age is not None and age > PEER_LAG_DAYS


def last_expected_session(now: datetime | None = None) -> date:
    """L'ultima seduta di borsa che ci si aspetta di trovare gia' in cache.

    Serve a rispondere a una domanda sola: *questo scarico puo' portare qualcosa
    di nuovo?* Se la serie arriva gia' a questa data, la risposta e' no, e la
    chiamata si puo' risparmiare.

    Sabato e domenica non sono sedute. La seduta di oggi conta solo dopo
    SESSION_CLOSE_HOUR, perche' prima il prezzo di chiusura non esiste ancora.

    Non c'e' nessun calendario dei festivi, ed e' deliberato: tenerlo allineato a
    mano per ogni borsa sarebbe un lavoro senza fine, e sbagliarlo per difetto
    farebbe saltare un aggiornamento che serviva. Cosi' invece si salta *solo
    quando si e' certi*: il lunedi' di Pasquetta si fa una chiamata di troppo,
    che torna 'unchanged' e non fa danno.
    """
    if _EXPECTED_SESSION.get() is not None:
        return _EXPECTED_SESSION.get()
    moment = now or datetime.now()
    day = moment.date()
    if moment.hour < SESSION_CLOSE_HOUR:
        day -= timedelta(days=1)
    # 5 = sabato, 6 = domenica.
    while day.weekday() > 4:
        day -= timedelta(days=1)
    return day


def is_up_to_date(coverage: dict[str, Any], now: datetime | None = None) -> bool:
    """La serie arriva gia' all'ultima seduta attesa: riscaricarla non aggiunge niente.

    Guarda la data del dato, non `last_fetched_at`: quanto tempo fa si e'
    chiesto non c'entra: quello che conta e' fin dove si e' arrivati. Una serie
    scaricata cinque minuti fa e ferma a marzo va richiesta ancora; una scaricata
    ieri sera che arriva a ieri, no.
    """
    max_date = coverage.get("max_date")
    if not max_date:
        return False
    try:
        return date.fromisoformat(str(max_date)) >= last_expected_session(now)
    except ValueError:
        return False


def asked_recently(coverage: dict[str, Any], now: datetime | None = None) -> bool:
    """Si e' chiesto da pochissimo, e quel che e' tornato e' quello che c'e'.

    Serve dove la regola del calendario non arriva. Un ETF valorizzato sul NAV
    Morningstar e' *legittimamente* indietro di un giorno: il NAV di venerdi'
    esce sabato o lunedi', quindi `is_up_to_date` dice giustamente di no e ogni
    pressione del pulsante riscarica l'intera serie -- anche due click a un
    minuto di distanza, che e' il caso piu' comune di tutti.

    Non e' il throttle puro che si era scartato («non aggiornare piu' di una
    volta ogni N minuti»), che di lunedi' mattina puo' far saltare un
    aggiornamento che serviva davvero: qui e' un secondo filtro, e si arriva a
    guardarlo solo dopo che il calendario ha gia' detto che la serie e'
    indietro. Se e' indietro *e* si e' appena chiesto, allora e' indietro perche'
    la fonte non ha ancora niente.

    Guarda `last_fetched_at`, cioe' quando la fonte ha risposto: e' l'unica cosa
    che dice "ho gia' provato". Se non c'e' -- cache vuota, o una risposta che
    non ha scritto niente -- non si salta.
    """
    if coverage.get("last_attempt_status") in {"error", "running"}:
        return False
    fetched_at = coverage.get("last_success_at") or coverage.get("last_fetched_at")
    if not fetched_at:
        return False
    try:
        moment = datetime.fromisoformat(str(fetched_at))
    except ValueError:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    reference = now.astimezone(UTC) if now else datetime.now(UTC)
    return reference - moment < timedelta(minutes=MIN_REFETCH_MINUTES)


def skip_reason(
    coverage: dict[str, Any], now: datetime | None = None
) -> SkipReason | None:
    """Se questo scarico si puo' risparmiare, e perche'. None se va fatto.

    L'ordine conta: prima il calendario, che e' una certezza, poi il freno
    breve, che e' una scommessa ragionevole.
    """
    if is_up_to_date(coverage, now):
        return "up_to_date"
    if asked_recently(coverage, now):
        return "just_asked"
    return None


def skipped_result(
    symbol: str,
    coverage: dict[str, Any],
    reason: SkipReason = "up_to_date",
) -> PriceRefreshResult:
    """L'esito di un aggiornamento che non si e' fatto perche' non serviva.

    E' un esito a se' e non un 'unchanged': 'unchanged' vuol dire "ho chiesto e
    non c'era niente", questo vuol dire "non ho chiesto". La differenza si vede
    nel tempo che ci mette un portafoglio da dodici titoli premuto due volte di
    fila, e va detta a chi guarda.
    """
    last_date = coverage.get("max_date")
    if reason == "just_asked":
        message = (
            f"Chiesto meno di {MIN_REFETCH_MINUTES} minuti fa: la fonte non aveva "
            f"ancora niente dopo il {last_date}. Riprova piu' tardi, o «Riscarica "
            "comunque»."
        )
    else:
        message = f"Già aggiornato al {last_date}: nessuna seduta nuova da scaricare."
    return PriceRefreshResult(
        symbol=symbol,
        status="skipped",
        rows_received=0,
        new_rows=0,
        last_date=str(last_date) if last_date else None,
        stale_days=days_since(last_date),
        dormant=False,
        before=coverage,
        after=coverage,
        message=message,
    )


def refresh_result(
    symbol: str,
    rows_received: int,
    before: dict[str, Any],
    after: dict[str, Any],
) -> PriceRefreshResult:
    """L'esito di un aggiornamento, letto dalla copertura della cache prima e dopo.

    E' l'unico posto che decide se un aggiornamento ha aggiornato qualcosa, e serve che
    sia uno solo: la stessa domanda se la pongono il refresh di una scheda, quello
    dell'analisi e quello di un portafoglio intero.

    La chiave e' che 'il fornitore ha risposto' e 'sono arrivati prezzi nuovi' sono due
    fatti diversi. I prezzi si scrivono in upsert: un titolo delistato che restituisce
    ancora il suo vecchio storico fa arrivare tremila righe e non sposta di un giorno la
    data piu' recente. Prima era 'aggiornato: tremila righe ricevute'. Adesso e' fermo,
    e lo dice.
    """
    last_date = after.get("max_date")
    previous_date = before.get("max_date")
    new_rows = max(
        int(after.get("row_count") or 0) - int(before.get("row_count") or 0), 0
    )
    stale_days = days_since(last_date)
    advanced = bool(last_date) and (
        not previous_date or str(last_date) > str(previous_date)
    )
    dormant = not advanced and is_dormant(last_date)

    if advanced:
        status = "updated"
        message = f"Prezzi aggiornati fino al {last_date}"
        message += f": {new_rows} righe nuove." if new_rows else "."
    elif dormant:
        # Il fornitore risponde, ma la serie non si muove da troppo. Le stesse parole
        # dell'avviso sulle posizioni (position_freshness.flag_stale_prices), perche' e'
        # lo stesso sospetto: qui il titolo non e' vecchio, e' fermo.
        status = "unchanged"
        message = (
            f"{symbol} non pubblica un prezzo dal {last_date} ({stale_days} giorni): il "
            "fornitore risponde, ma la serie e' ferma. Se non quota piu' (delisting, "
            "scadenza), registra l'operazione di rimborso per chiudere la posizione."
        )
    else:
        status = "unchanged"
        message = (
            f"Nessuna quotazione nuova: l'ultima resta quella del {last_date}. "
            "Fuori dai giorni di borsa e' la norma."
            if last_date
            else "Nessuna quotazione in cache per questo simbolo."
        )

    return PriceRefreshResult(
        symbol=symbol,
        status=status,
        rows_received=rows_received,
        new_rows=new_rows,
        last_date=str(last_date) if last_date else None,
        stale_days=stale_days,
        dormant=dormant,
        before=before,
        after=after,
        message=message,
    )
