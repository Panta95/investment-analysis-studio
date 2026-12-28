"""Anagrafica delle obbligazioni da simpletoolsforinvestors.eu.

Borsa Italiana non dice a che prezzo un titolo è stato emesso né a quale
rimborsa; questo sito sì, nella pagina di dettaglio di ogni obbligazione
quotata su Borsa Italiana (MOT, EuroMOT, ExtraMOT, EuroTLX).

La pagina si apre con un identificativo interno del sito, non con l'ISIN. La
corrispondenza sta nel file dei flussi di cassa (circa 240 KB compressi), che
si scarica solo quando serve e resta in memoria una settimana. Poi una
richiesta per titolo. Nessun download periodico: l'anagrafica non cambia.

Il sito non dichiara licenze né limiti d'uso; lo si interroga di rado e solo
su richiesta. Gli errori non entrano in cache: la richiesta successiva riprova.
"""

from __future__ import annotations

import csv
import re
from datetime import UTC, datetime, timedelta
from io import BytesIO, TextIOWrapper
from threading import Lock
from typing import Any
from zipfile import BadZipFile, ZipFile

import requests

from app.services.borsa_italiana_parsing import (
    coupon_frequency,
    iso_date,
    italian_number,
    page_fields,
    pick,
)
from app.services.instrument_search import normalize_isin

#: I campi in cui questa fonte prevale su Borsa Italiana: la scadenza ha qui
#: l'anno a quattro cifre, la' a due.
SIMPLETOOLS_FIRST = ("maturity_date",)


class SimpleToolsDataError(Exception):
    def __init__(self, message: str, *, http_status: int | None = None):
        super().__init__(message)
        #: Lo stato HTTP del sito, per la diagnostica.
        self.http_status = http_status


class SimpleToolsNotFoundError(SimpleToolsDataError):
    """Il sito risponde, ma non conosce il titolo."""


_BASE_URL = "https://www.simpletoolsforinvestors.eu/"
_DOWNLOADS_URL = _BASE_URL + "documentivari.php"
#: Il nome che il file dei flussi ha oggi: ripiego se la pagina dei download
#: cambia forma. Il nome è un codice e potrebbe cambiare; lo si rilegge dalla
#: pagina a ogni rinnovo dell'indice.
_CASHFLOWS_PATH = "data/export/8DB5FEA2CEB2E4B5AA3BA1E8978B2DB1.csv.zip"
_CASHFLOWS_LINK = re.compile(
    r"""href=['"]\.?/?(data/export/[0-9A-Fa-f]+\.csv\.zip)['"][^>]*>\s*Cashflow\s*<"""
)
#: Il mercato nell'indirizzo non cambia l'anagrafica: verificato con titoli
#: del MOT e dell'EuroMOT.
_DETAILS_URL = _BASE_URL + "details.php?bondid={bond_id}&marketcode=MOT"
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
_TIMEOUT = 30
_INDEX_MAX_AGE = timedelta(days=7)


class SimpleToolsDataService:
    provider_name = "simpletools"

    def __init__(self) -> None:
        self._index: dict[str, str] | None = None
        self._loaded_at: datetime | None = None
        self._lock = Lock()

    def fetch_profile(self, isin: str) -> dict[str, Any]:
        """I campi della scheda strumento, nei nomi che usa l'app."""
        isin = normalize_isin(isin)
        bond_id = self.bond_id(isin)
        if bond_id is None:
            raise SimpleToolsNotFoundError(
                f"{isin} non è fra le obbligazioni di simpletoolsforinvestors."
            )
        url = _DETAILS_URL.format(bond_id=bond_id)
        fields = _detail_fields(self._get(url).text)
        found = pick(fields, "codiceisin")
        if not found:
            raise SimpleToolsDataError(
                "La pagina di dettaglio non contiene l'anagrafica: il sito "
                "potrebbe essere cambiato."
            )
        if found.strip().upper() != isin:
            raise SimpleToolsDataError(
                f"La pagina di dettaglio riporta {found}, non corrisponde a {isin}."
            )
        return profile_from_fields(fields, isin=isin, bond_id=bond_id, url=url)

    def bond_id(self, isin: str) -> str | None:
        with self._lock:
            now = datetime.now(UTC)
            if (
                self._index is None
                or self._loaded_at is None
                or now - self._loaded_at > _INDEX_MAX_AGE
            ):
                self._index = self._download_index()
                self._loaded_at = now
            return self._index.get(isin)

    def _download_index(self) -> dict[str, str]:
        path = _CASHFLOWS_PATH
        try:
            match = _CASHFLOWS_LINK.search(self._get(_DOWNLOADS_URL).text)
            if match:
                path = match.group(1)
        except SimpleToolsDataError:
            pass  # resta il nome noto: se è cambiato, l'errore arriva sotto
        return cashflow_index(self._get(_BASE_URL + path).content)

    @staticmethod
    def _get(url: str) -> requests.Response:
        try:
            response = requests.get(
                url, headers={"User-Agent": _USER_AGENT}, timeout=_TIMEOUT
            )
        except requests.RequestException as exc:
            raise SimpleToolsDataError(
                f"simpletoolsforinvestors non raggiungibile: {exc}"
            ) from exc
        if response.status_code != 200:
            raise SimpleToolsDataError(
                f"simpletoolsforinvestors ha risposto HTTP {response.status_code}.",
                http_status=response.status_code,
            )
        return response


def cashflow_index(content: bytes) -> dict[str, str]:
    """ISIN -> identificativo del sito, dallo zip dei flussi di cassa."""
    try:
        archive = ZipFile(BytesIO(content))
        name = next(item for item in archive.namelist() if item.endswith(".csv"))
        with archive.open(name) as raw:
            rows = csv.DictReader(TextIOWrapper(raw, encoding="utf-8"), delimiter=";")
            index: dict[str, str] = {}
            for row in rows:
                isin = (row.get("isincode") or "").strip().upper()
                bond_id = (row.get("securityid") or "").strip()
                if isin and bond_id.isdigit():
                    index.setdefault(isin, bond_id)
    except (BadZipFile, StopIteration, UnicodeDecodeError, csv.Error) as exc:
        raise SimpleToolsDataError(
            f"File dei flussi di simpletoolsforinvestors non leggibile: {exc}"
        ) from exc
    if not index:
        raise SimpleToolsDataError(
            "Il file dei flussi di simpletoolsforinvestors è vuoto o ha cambiato forma."
        )
    return index


def _detail_fields(page: str) -> dict[str, str]:
    """Le righe della tabella "Dati Obbligazione", e solo quelle.

    La pagina ha altre tabelle con etichette simili, come la descrizione dei
    flussi di cassa: leggere tutto mescolerebbe i campi.
    """
    start = page.find("Dati Obbligazione")
    if start < 0:
        return {}
    end = page.find("</table>", start)
    return page_fields(page[start : end if end > 0 else None])


def profile_from_fields(
    fields: dict[str, str], *, isin: str, bond_id: str, url: str
) -> dict[str, Any]:
    frequency, _ = coupon_frequency(pick(fields, "periodicitcedola"))
    tax = italian_number(pick(fields, "tassazioneapplicata"))
    profile = {
        "isin": isin,
        "name": pick(fields, "descrizione"),
        "currency": (pick(fields, "divisadiemissione") or "").strip().upper() or None,
        "min_lot": italian_number(pick(fields, "tagliominimo")),
        "issue_date": iso_date(pick(fields, "dataemissione"), past=True),
        "issue_price": italian_number(pick(fields, "prezzoemissione")),
        "maturity_date": iso_date(pick(fields, "datarimborso")),
        "redemption_price": italian_number(pick(fields, "prezzorimborso")),
        "coupon_rate": italian_number(pick(fields, "tassocedolare")),
        "coupon_frequency": frequency,
        "day_count_convention": pick(fields, "convenzionecalcolorateo"),
        # Il 12,5% vale per i titoli di Stato e i sovranazionali: per l'aliquota
        # l'app non li distingue, e un emittente ignoto ricadrebbe sul 26%.
        "issuer_type": "government" if tax == 12.5 else None,
        "raw_sources": {
            "simpletools": {
                "url": url,
                "bond_id": bond_id,
                "isin": isin,
                "read_at": datetime.now(UTC).isoformat(),
                "bond_type": pick(fields, "tipotitolo"),
                "discount_convention": pick(fields, "convenzionecalcolodisaggio"),
                "tax_rate": tax,
            }
        },
    }
    return {
        key: value
        for key, value in profile.items()
        if value is not None and value != ""
    }
