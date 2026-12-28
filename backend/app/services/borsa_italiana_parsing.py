"""Lettura delle schede di Borsa Italiana: tabelle, numeri e date all'italiana.

Condivisa con simpletools, che legge pagine con le stesse convenzioni.
"""

from __future__ import annotations

import html
import re
from datetime import date

_ROW_PATTERN = re.compile(r"<tr[^>]*>(.*?)</tr>", re.IGNORECASE | re.DOTALL)
_CELL_PATTERN = re.compile(r"<t[hd][^>]*>(.*?)</t[hd]>", re.IGNORECASE | re.DOTALL)
_TAG_PATTERN = re.compile(r"<[^>]+>")


def page_fields(page: str) -> dict[str, str]:
    """Etichetta -> valore, dalle tabelle della scheda.

    L'estrazione e' ancorata alla riga, e non e' un dettaglio di stile. Cercando
    la coppia etichetta/valore su tutto il testo, una cella vuota non fa perdere
    il proprio campo: fa scivolare l'accoppiamento, e l'etichetta si porta a casa
    il valore -- o peggio l'etichetta -- della riga successiva. La scheda le
    celle vuote ce le ha davvero, e non a caso: quando un titolo dichiara il
    tasso cedolare annuo lascia vuoto il periodale, e viceversa. Un dato
    sbagliato in silenzio e' peggio di un dato che manca.

    Le etichette arrivano dal sito e non sono un contratto: alcune hanno gli
    accenti codificati male nella pagina stessa. Per questo la chiave e'
    normalizzata invece di essere confrontata per intero.
    """
    fields: dict[str, str] = {}
    for row in _ROW_PATTERN.findall(page):
        cells = _CELL_PATTERN.findall(row)
        if len(cells) < 2:
            continue
        label = _normalize_label(_cell_text(cells[0]))
        value = _cell_text(cells[1])
        if not label or not value or label in fields:
            continue
        # Un trattino e' una casella non valorizzata, non un valore.
        if not re.sub(r"[\s\-–]", "", value):
            continue
        fields[label] = value
    return fields


def _cell_text(cell: str) -> str:
    return html.unescape(_TAG_PATTERN.sub(" ", cell)).strip()


def _normalize_label(value: str) -> str:
    """Etichetta ridotta a lettere e cifre minuscole.

    'Periodicita' cedola', 'Periodicit? cedola' e 'PERIODICITA  CEDOLA' devono
    essere la stessa chiave: la pagina non e' coerente nemmeno con se stessa
    sulla codifica degli accenti, e confrontare il testo grezzo significherebbe
    perdere un campo per un carattere.
    """
    return re.sub(r"[^a-z0-9]+", "", value.strip().lower())


#: 'Semestrale' -> quello che la scheda strumento chiama coupon_frequency.
_COUPON_FREQUENCIES = {
    "annuale": ("annual", 1),
    "semestrale": ("semiannual", 2),
    "trimestrale": ("quarterly", 4),
}


def coupon_frequency(value: str | None) -> tuple[str | None, int | None]:
    if not value:
        return None, None
    match = _COUPON_FREQUENCIES.get(value.strip().lower())
    return match if match else (None, None)


def iso_date(value: str | None, *, past: bool = False) -> str | None:
    """'01/09/51' -> '2051-09-01'.

    La scheda scrive l'anno con due cifre e non dice il secolo. Una scadenza
    (o un'ultima negoziazione) e' sempre del 2000: un titolo scaduto prima non
    ha piu' una scheda, mentre le scadenze lunghe arrivano oltre il 2070 (OAT
    0,5% maggio '72, BTP marzo '72). Una data gia' trascorsa (``past``:
    emissione, inizio delle negoziazioni) e' del 2000 se non cade dopo l'anno
    in corso, altrimenti del 1900 (emissione '97 -> 1997). Le date a quattro
    cifre passano intatte.
    """
    if not value:
        return None
    match = re.match(r"^\s*(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\s*$", value)
    if not match:
        return None
    day, month, year = (int(part) for part in match.groups())
    if year < 100:
        year += 2000
        if past and year > date.today().year:
            year -= 100
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def maturity_date(value: str | None, name: str | None) -> str | None:
    """La scadenza di Borsa Italiana, con il secolo preso dal nome se c'e'.

    La data ha l'anno a due cifre, ma il nome a volte lo scrive intero:
    'Austria Tf 0,85% Gn2120 Eur' scade il 30/06/20, cioe' nel 2120, non nel
    2020. Senza un anno intero nel nome che finisca con le stesse due cifre
    vale la regola di ``iso_date``.
    """
    parsed = iso_date(value)
    if not parsed or not name:
        return parsed
    year = parsed[:4]
    for full in re.findall(r"(?<!\d)(\d{4})(?!\d)", name):
        if full[2:] == year[2:] and full != year and 2000 <= int(full) < 2200:
            return full + parsed[4:]
    return parsed


def italian_number(value: str | None) -> float | None:
    """'1.000' -> 1000, '0,85' -> 0.85. Punto migliaia, virgola decimali."""
    if not value:
        return None
    cleaned = re.sub(r"[^\d.,-]", "", value).replace(".", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def pick(fields: dict[str, str], key: str) -> str | None:
    """Il valore di un'etichetta, tollerando le sue varianti.

    Il confronto e' per prefisso perche' alcune etichette cambiano coda fra un
    titolo e l'altro ('Valuta di Negoziazione/ Liquidazione' contro 'Valuta di
    Negoziazione'): un uguale secco perderebbe il campo senza dirlo.
    """
    exact = fields.get(key)
    if exact:
        return exact
    for label, value in fields.items():
        if label.startswith(key) or key.startswith(label):
            return value
    return None
