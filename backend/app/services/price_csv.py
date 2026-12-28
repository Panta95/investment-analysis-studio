"""Una serie di prezzi da un CSV scritto a mano o esportato da un sito.

Due colonne, data e prezzo, in qualunque delle forme che si incontrano: virgola,
punto e virgola o tabulazione fra le colonne; date ISO o all'italiana; decimali
con la virgola o con il punto, anche con i separatori delle migliaia. Una riga
d'intestazione si riconosce perche' la prima colonna non e' una data.

Serve alla sezione Cripto per gli asset che nessuna fonte copre; e' scritto
senza riferimenti alle cripto, per le schede che lo aspettano nel backlog.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

MAX_ROWS = 20_000
_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d")


@dataclass
class ParsedPrices:
    rows: list[dict[str, object]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped_header: bool = False

    @property
    def first_date(self) -> str | None:
        return str(self.rows[0]["trade_date"]) if self.rows else None

    @property
    def last_date(self) -> str | None:
        return str(self.rows[-1]["trade_date"]) if self.rows else None


def parse_date(text: str) -> date | None:
    cleaned = text.strip().strip('"')
    # Un'esportazione con l'ora ("2024-01-05 00:00:00", "2024-01-05T00:00Z").
    cleaned = re.split(r"[ T]", cleaned, maxsplit=1)[0]
    for pattern in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, pattern).date()
        except ValueError:
            continue
    return None


def parse_number(text: str) -> float | None:
    cleaned = re.sub(r"[\s$€ '\"]", "", text)
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        # Il separatore che viene per ultimo e' quello dei decimali.
        decimal = "," if cleaned.rfind(",") > cleaned.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        cleaned = cleaned.replace(thousands, "").replace(decimal, ".")
    elif "," in cleaned:
        if cleaned.count(",") > 1:
            return None
        cleaned = cleaned.replace(",", ".")
    elif cleaned.count(".") > 1:
        cleaned = cleaned.replace(".", "")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return (
        value if value == value and value not in (float("inf"), float("-inf")) else None
    )


def _delimiter(text: str) -> str:
    sample = [line for line in text.splitlines() if line.strip()][:10]
    counts = {
        delimiter: sum(line.count(delimiter) for line in sample)
        for delimiter in (";", "\t", ",")
    }
    # La virgola puo' essere il decimale: vince solo se non c'e' altro.
    for delimiter in (";", "\t"):
        if counts[delimiter]:
            return delimiter
    return ","


def parse_price_csv(text: str, *, today: date | None = None) -> ParsedPrices:
    """Righe (trade_date, close) ordinate per data; gli errori dicono la riga."""
    result = ParsedPrices()
    if not text.strip():
        result.errors.append("Il file è vuoto.")
        return result
    reader = csv.reader(io.StringIO(text), delimiter=_delimiter(text))
    by_day: dict[str, float] = {}
    first = True
    for number, row in enumerate(reader, start=1):
        cells = [cell.strip() for cell in row if cell.strip()]
        if not cells:
            continue
        day = parse_date(cells[0])
        if day is None:
            if first:
                result.skipped_header = True
                first = False
                continue
            result.errors.append(f"Riga {number}: «{cells[0][:30]}» non è una data.")
            continue
        first = False
        if len(cells) < 2:
            result.errors.append(f"Riga {number}: manca il prezzo.")
            continue
        price = parse_number(cells[1])
        if price is None or price <= 0:
            result.errors.append(
                f"Riga {number}: «{cells[1][:30]}» non è un prezzo valido."
            )
            continue
        if today is not None and day > today:
            result.errors.append(
                f"Riga {number}: la data {day.isoformat()} è nel futuro."
            )
            continue
        key = day.isoformat()
        if key in by_day and by_day[key] != price:
            result.errors.append(f"Riga {number}: il {key} ha già un prezzo diverso.")
            continue
        by_day[key] = price
        if len(by_day) > MAX_ROWS:
            result.errors.append(f"Il file supera le {MAX_ROWS} righe.")
            break
    result.rows = [{"trade_date": day, "close": by_day[day]} for day in sorted(by_day)]
    if not result.rows and not result.errors:
        result.errors.append("Nessuna riga con data e prezzo.")
    return result
