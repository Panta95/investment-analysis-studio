"""Mascheratura degli identificativi per l'assistente (giro A2).

Con un token che la chiede, le risposte delle Cripto arrivano con indirizzi,
xpub, hash di transazione, riferimenti di origine e IP accorciati: inizio e
fine, separati da «…» (0x9f3C…7f3a). Bastano a distinguerli, non a cercarli su
un block explorer. Il resto (nomi, etichette, contratti dei token, quantita',
importi) arriva com'e'.

Due modi:
- per campo: i campi che contengono solo un identificativo (KEY_FIELDS, e
  value/display di un indirizzo) si accorciano sempre, qualunque forma abbiano;
- nel testo: in ogni altra stringa si accorciano solo le forme riconosciute
  (indirizzi EVM, bech32, xpub, hash, IPv4, base58 lunghi). Le note restano
  leggibili.

Le scritture non si mascherano. restore() evita che un valore accorciato,
rimandato indietro cosi' com'era, sostituisca quello salvato.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any

#: Il segno dell'accorciamento.
MARK = "…"

#: Campi che contengono solo un identificativo.
KEY_FIELDS = frozenset({"address", "source_ref", "ips", "xpub"})
#: Campi di un indirizzo (riconosciuto dalla chiave «family») con il valore.
ADDRESS_FIELDS = frozenset({"value", "display"})
#: Campi in chiaro anche se hanno la forma di un identificativo: i contratti dei
#: token sono pubblici e servono a riconoscerli; gli id sono interni.
SAFE_FIELDS = frozenset({"id", "contract", "contract_address", "contracts", "digest"})

_IPV4_PART = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
_IPV4 = re.compile(rf"(?<![\w.]){_IPV4_PART}(?:\.{_IPV4_PART}){{3}}(?![\w.])")
_PATTERNS = (
    # xpub, ypub, zpub e le versioni di test.
    re.compile(r"\b[xyztuvXYZTUV]pub[1-9A-HJ-NP-Za-km-z]{90,120}\b"),
    # Indirizzi EVM e hash di transazione EVM.
    re.compile(r"\b0x[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?\b"),
    # Hash di transazione Bitcoin e Cosmos.
    re.compile(r"\b[0-9a-fA-F]{64}\b"),
    # Bech32: Bitcoin (bc1...) e catene Cosmos (cosmos1..., osmo1...).
    re.compile(r"\b[a-z]{2,15}1[02-9ac-hj-np-z]{38,90}\b"),
    # Base58 lunghi (Solana, Bitcoin legacy, firme): cifre, maiuscole e minuscole.
    re.compile(
        r"\b(?=[1-9A-HJ-NP-Za-km-z]*\d)(?=[1-9A-HJ-NP-Za-km-z]*[A-HJ-NP-Z])"
        r"(?=[1-9A-HJ-NP-Za-km-z]*[a-km-z])[1-9A-HJ-NP-Za-km-z]{32,90}\b"
    ),
)


def is_masked(value: str) -> bool:
    return MARK in value


def mask_identifier(value: str) -> str:
    """Un identificativo accorciato: inizio e fine."""
    text = value.strip()
    if not text or is_masked(text):
        return value
    if _IPV4.fullmatch(text):
        parts = text.split(".")
        return f"{parts[0]}.{MARK}.{parts[-1]}"
    if len(text) >= 14:
        head, tail = 6, 4
    else:
        head, tail = max(1, len(text) // 4), max(1, len(text) // 5)
        if head + tail >= len(text):
            return MARK
    return f"{text[:head]}{MARK}{text[-tail:]}"


def mask_text(value: str) -> str:
    """Il testo con le sole forme riconosciute accorciate."""
    if not value:
        return value
    text = _IPV4.sub(lambda match: mask_identifier(match.group(0)), value)
    for pattern in _PATTERNS:
        text = pattern.sub(lambda match: mask_identifier(match.group(0)), text)
    return text


def _mask_field(value: Any) -> Any:
    if isinstance(value, str):
        return mask_identifier(value)
    if isinstance(value, list):
        return [_mask_field(item) for item in value]
    return mask_json(value)


def _safe(key: str) -> bool:
    return key in SAFE_FIELDS or key.endswith("_id") or key.endswith("_ids")


def mask_json(value: Any) -> Any:
    """Una risposta JSON con gli identificativi accorciati."""
    if isinstance(value, dict):
        address = "family" in value
        result: dict[str, Any] = {}
        for key, item in value.items():
            if key in KEY_FIELDS or (address and key in ADDRESS_FIELDS):
                result[key] = _mask_field(item)
            elif _safe(key):
                result[key] = item
            else:
                result[key] = mask_json(item)
        return result
    if isinstance(value, list):
        return [mask_json(item) for item in value]
    if isinstance(value, str):
        return mask_text(value)
    return value


def mask_csv(text: str) -> str:
    """Un CSV con intestazione: per colonna come mask_json."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return text
    header = rows[0]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows[1:]:
        writer.writerow(
            [
                cell
                if index < len(header) and _safe(header[index])
                else mask_identifier(cell)
                if index < len(header) and header[index] in KEY_FIELDS
                else mask_text(cell)
                for index, cell in enumerate(row)
            ]
        )
    return buffer.getvalue()


def restore(incoming: Any, stored: Any) -> Any:
    """Il valore salvato, se quello in arrivo e' la sua versione accorciata.

    Un assistente che legge una nota mascherata e la rimanda indietro non deve
    sostituire gli indirizzi veri con quelli accorciati.
    """
    if (
        isinstance(incoming, str)
        and isinstance(stored, str)
        and incoming != stored
        and is_masked(incoming)
        and incoming in (mask_text(stored), mask_identifier(stored))
    ):
        return stored
    return incoming
