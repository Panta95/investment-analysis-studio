"""Quando la composizione di un fondo e' vecchia.

Sta accanto a price_freshness.py e per la stessa ragione: la soglia oltre la
quale uno snapshot holdings smette di essere "quello di adesso" se la chiedono
in tre posti diversi -- l'aggiornamento dei sottostanti, l'avviso sulle
posizioni di un portafoglio e il promemoria in testata -- e tre definizioni di
"vecchio" che divergono nel tempo darebbero tre risposte diverse alla stessa
domanda, nella stessa pagina.

E' un modulo suo e non una sezione di price_freshness perche' un prezzo e una
composizione invecchiano per motivi diversi: un prezzo di ieri e' vecchio di un
giorno, una composizione di ieri e' semplicemente quella corrente. Gli ETF
pubblicano gli holdings una volta al mese, i fondi anche piu' di rado.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

#: Quanto puo' avere uno snapshot holdings prima di valere la pena di
#: richiederlo. Trenta giorni: gli ETF pubblicano la composizione mensilmente,
#: quindi sotto il mese richiederla e' quasi sempre riscaricare le stesse
#: millecinquecento righe. Sopra, e' probabile che ne sia uscita una nuova.
SNAPSHOT_STALE_DAYS = 30

#: Quanto puo' avere prima che valga la pena *dirlo*. E' una soglia piu' alta
#: della prima, e non e' un'incoerenza: "conviene richiederla" e "questa non e'
#: piu' la composizione di quel fondo" sono due domande diverse. Una
#: composizione di quaranta giorni e' la normalita' (la fonte pubblica in
#: ritardo); una di quattro mesi vuol dire che quel fondo non lo si aggiorna
#: piu', e nel frattempo le distribuzioni di settore e paese lo raccontano
#: com'era. Accendere l'avviso alla prima soglia farebbe rumore su ogni
#: portafoglio, tutti i mesi, e coprirebbe il segnale.
SNAPSHOT_ALARM_DAYS = 120


def snapshot_age_days(moment: str | None, now: date | None = None) -> int | None:
    """Quanti giorni ha questo snapshot. None se la data non c'e' o non si legge.

    Accetta sia una data ISO (`as_of`, la data che la fonte dichiara) sia un
    istante completo (`fetched_at`, quando lo si e' scaricato): sono due campi
    diversi della stessa riga e chi chiama passa quello che ha.
    """
    if not moment:
        return None
    text = str(moment)
    try:
        if len(text) > 10:
            parsed = datetime.fromisoformat(text)
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(UTC)
            day = parsed.date()
        else:
            day = date.fromisoformat(text)
    except ValueError:
        return None
    return ((now or date.today()) - day).days


def is_snapshot_stale(snapshot: dict[str, Any] | None, now: date | None = None) -> bool:
    """La composizione ha passato la soglia: vale la pena richiederla.

    Nessuno snapshot e' "vecchio" per definizione -- non c'e' niente di piu'
    vecchio di un dato che manca.
    """
    if not snapshot:
        return True
    age = snapshot_age_days(snapshot.get("as_of") or snapshot.get("fetched_at"), now)
    if age is None:
        return True
    return age > SNAPSHOT_STALE_DAYS


def alarming_age(
    snapshot: dict[str, Any] | None, now: date | None = None
) -> int | None:
    """L'eta' della composizione, ma solo se e' tanta da doverlo dire.

    None vuol dire "niente da segnalare", ed e' la risposta anche quando lo
    snapshot non c'e' affatto: che una posizione non abbia composizione lo dice
    gia' un altro avviso, e ripeterlo qui sarebbe due righe per un fatto solo.
    """
    if not snapshot:
        return None
    age = snapshot_age_days(snapshot.get("as_of") or snapshot.get("fetched_at"), now)
    if age is None or age <= SNAPSHOT_ALARM_DAYS:
        return None
    return age


__all__ = [
    "SNAPSHOT_ALARM_DAYS",
    "SNAPSHOT_STALE_DAYS",
    "alarming_age",
    "is_snapshot_stale",
    "snapshot_age_days",
]
