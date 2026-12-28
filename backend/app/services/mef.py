"""Anagrafiche storiche dai documenti pubblici del Dipartimento del Tesoro.

Il catalogo è esplicito: non è un archivio completo dei titoli italiani.
Nessuna richiesta parte da URL forniti dall'utente e nessun prezzo arriva qui.
"""

import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from threading import Lock
from typing import Any

import requests
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.core.application_warnings import diagnostic_warning
from app.services.instrument_search import normalize_isin


class MefDataError(Exception):
    pass


@dataclass(frozen=True)
class MefDocument:
    url: str
    as_of: str


DOCUMENTS = (
    MefDocument(
        "https://www.dt.mef.gov.it/export/sites/sitodt/modules/documenti_it/"
        "debito_pubblico/scadenze_titoli_suddivise_per_anno/"
        "Scadenze-suddivise-per-anno-aggiornamento-al-31.01.2024.pdf",
        "2024-01-31",
    ),
)

_ROW = re.compile(
    r"^\s*(?P<isin>[A-Z]{2}[A-Z0-9]{9}\d)\s+"
    r"(?P<kind>.*?)\s+(?P<issue>\d{2}/\d{2}/\d{4})\s+"
    r"(?P<maturity>\d{2}/\d{2}/\d{4})\s+"
    r"(?P<coupon>.*?)\s+(?P<currency>[A-Z]{3})\s+[\d.,]+\s*$"
)


def parse_document(text: str, document: MefDocument) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    ambiguous: set[str] = set()
    for line in text.splitlines():
        match = _ROW.fullmatch(line)
        if not match:
            continue
        row = match.groupdict()
        try:
            isin = normalize_isin(row["isin"])
            maturity = datetime.strptime(row["maturity"], "%d/%m/%Y").date()
            issue = datetime.strptime(row["issue"], "%d/%m/%Y").date()
        except ValueError:
            continue
        if maturity < issue:
            continue
        kind = " ".join(re.sub(r"\([^)]*\)", "", row["kind"]).split())
        if not kind:
            continue
        coupon_text = " ".join(row["coupon"].split())
        profile: dict[str, Any] = {
            "isin": isin,
            "name": f"{kind} {row['maturity']} {row['currency']}",
            "currency": row["currency"],
            "maturity_date": maturity.isoformat(),
        }
        if kind.startswith(("BTP", "BOT", "CCT")) or kind in {
            "GLOBAL",
            "EMTN",
            "EUROBOND",
        }:
            profile.update(
                issuer="Repubblica Italiana", issuer_type="government", country="Italia"
            )
        fixed_btp = re.fullmatch(r"BTP (?:\d+|Short)", kind) is not None
        if fixed_btp and re.fullmatch(r"\d+,\d+", coupon_text):
            rate = float(coupon_text.replace(",", "."))
            profile.update(coupon_rate=rate, coupon_frequency="semiannual")
            profile["name"] = f"BTP {rate:g}% {row['maturity']} {row['currency']}"
        elif kind.startswith("BOT") or (
            fixed_btp and coupon_text.lower() == "zero coupon"
        ):
            profile["coupon_rate"] = 0.0
        warnings = []
        if "coupon_rate" not in profile:
            warnings.append(
                diagnostic_warning(
                    "mef.il_documento_mef_non_consente.680639",
                    "Il documento MEF non consente di ricavare una cedola annua fissa: completa le condizioni del titolo a mano.",
                )
            )
        profile["raw_sources"] = {
            "mef": {
                "url": document.url,
                "as_of": document.as_of,
                "isin": isin,
                "instrument_type": kind,
                "issue_date": issue.isoformat(),
                "coupon_or_spread": coupon_text,
                "warnings": warnings,
            }
        }
        if isin in index and index[isin] != profile:
            ambiguous.add(isin)
        index[isin] = profile
    return {isin: profile for isin, profile in index.items() if isin not in ambiguous}


class MefDataService:
    def __init__(self, documents: tuple[MefDocument, ...] = DOCUMENTS) -> None:
        self.documents = documents
        self._indexes: dict[MefDocument, dict[str, dict[str, Any]]] = {}
        self._lock = Lock()

    def fetch_profile(self, isin: str) -> dict[str, Any]:
        isin = normalize_isin(isin)
        errors = []
        # Il documento più recente prevale. Si memorizzano solo download riusciti.
        for document in sorted(
            self.documents, key=lambda item: item.as_of, reverse=True
        ):
            try:
                with self._lock:
                    if document not in self._indexes:
                        self._indexes[document] = self._download(document)
                    found = self._indexes[document].get(isin)
                if found:
                    return deepcopy(found)
            except MefDataError as exc:
                errors.append(str(exc))
        if errors:
            raise MefDataError("; ".join(errors))
        return {}

    @staticmethod
    def _download(document: MefDocument) -> dict[str, dict[str, Any]]:
        try:
            response = requests.get(document.url, timeout=30)
            response.raise_for_status()
            reader = PdfReader(BytesIO(response.content))
            text = "\n".join(
                page.extract_text(extraction_mode="layout") for page in reader.pages
            )
            index = parse_document(text, document)
        except (requests.RequestException, PdfReadError, ValueError, OSError) as exc:
            raise MefDataError(
                "Archivio MEF non raggiungibile o documento non leggibile."
            ) from exc
        if not index:
            raise MefDataError(
                "Il documento MEF non contiene righe anagrafiche riconoscibili."
            )
        return index
