"""Strict, network-free CSV/provider parsers. All stored returns are decimals."""

import calendar
import csv
import io
import math
import re
import zipfile
from datetime import date

from app.schemas.factors import (
    INDEX_KINDS,
    FactorImportRequest,
    FactorMetadata,
    FactorObservation,
)
from app.services.errors import ServiceError

MAX_OBSERVATIONS = 20_000


def validate_observations(
    metadata: FactorMetadata, points: list[FactorObservation]
) -> list[FactorObservation]:
    if not points or len(points) > MAX_OBSERVATIONS:
        raise ServiceError(f"Servono da 1 a {MAX_OBSERVATIONS} osservazioni.")
    seen = set()
    for point in points:
        if point.date in seen:
            raise ServiceError(f"Data duplicata: {point.date.isoformat()}.")
        seen.add(point.date)
        if point.date > date.today() or point.date.year < 1900:
            raise ServiceError(
                f"Data fuori intervallo 1900–oggi: {point.date.isoformat()}."
            )
        if (
            metadata.frequency == "monthly"
            and point.date.day
            != calendar.monthrange(point.date.year, point.date.month)[1]
        ):
            raise ServiceError(
                "Le osservazioni mensili devono indicare la fine del mese (o YYYY-MM)."
            )
        if metadata.frequency == "weekly" and point.date.weekday() != 4:
            raise ServiceError(
                "Le osservazioni settimanali devono indicare il venerdì."
            )
        value = point.value
        if value is None:
            continue
        if not math.isfinite(value):
            raise ServiceError("NaN e infinito non sono valori ammessi.")
        if metadata.kind in INDEX_KINDS and value <= 0:
            raise ServiceError("I livelli di indice/prezzo devono essere positivi.")
        if metadata.kind == "risk_free_return" and value <= -1:
            raise ServiceError("Un rendimento monetario deve essere maggiore di -100%.")
    if not any(p.value is not None for p in points):
        raise ServiceError("La serie contiene soltanto valori mancanti.")
    return sorted(points, key=lambda p: p.date)


def parse_csv(
    request: FactorImportRequest, source: dict[date, str] | None = None
) -> list[FactorObservation]:
    """Legge il CSV; se `source` è dato, vi registra il valore com'è nel file."""
    reader = csv.reader(
        io.StringIO(request.csv_text.lstrip("\ufeff")),
        delimiter=request.delimiter,
        strict=True,
    )
    points = []
    try:
        header = next(reader, [])
        if [h.strip().lower() for h in header] != ["date", "value"]:
            raise ServiceError(
                "Il CSV deve avere esattamente le colonne date,value (oppure date;value)."
            )
        for line, row in enumerate(reader, start=2):
            if not row or all(not cell.strip() for cell in row):
                continue
            if len(row) != 2:
                raise ServiceError(f"Riga {line}: attese due colonne.")
            raw_date, raw_value = (cell.strip() for cell in row)
            try:
                if request.metadata.frequency == "monthly" and re.fullmatch(
                    r"\d{4}-\d{2}", raw_date
                ):
                    year, month = map(int, raw_date.split("-"))
                    day = date(year, month, calendar.monthrange(year, month)[1])
                else:
                    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
                        raise ValueError("date")
                    day = date.fromisoformat(raw_date)
                if raw_value.upper() in {"", "NA", "N/A", "NULL", "."}:
                    value = None
                else:
                    mark = re.escape(request.decimal_separator)
                    if not re.fullmatch(
                        rf"[+-]?(?:\d+(?:{mark}\d*)?|{mark}\d+)(?:[eE][+-]?\d+)?",
                        raw_value,
                    ):
                        raise ValueError("value")
                    value = float(raw_value.replace(request.decimal_separator, "."))
                    if not math.isfinite(value):
                        raise ValueError("finite")
                    if request.metadata.unit == "percent":
                        value /= 100
                points.append(FactorObservation(date=day, value=value))
                if source is not None:
                    source[day] = raw_value
                if len(points) > MAX_OBSERVATIONS:
                    raise ServiceError(f"Il CSV supera {MAX_OBSERVATIONS} righe dati.")
            except (ValueError, OverflowError) as exc:
                raise ServiceError(
                    f"Riga {line}: data ISO o numero non valido; verifica il separatore decimale. Non usare separatori delle migliaia."
                ) from exc
    except csv.Error as exc:
        raise ServiceError(
            "CSV non valido: controlla virgolette e separatori."
        ) from exc
    return validate_observations(request.metadata, points)


def parse_french(
    payload: bytes, momentum: bool = False
) -> dict[str, list[FactorObservation]]:
    expected = ["WML"] if momentum else ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"]
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            members = [
                m for m in archive.infolist() if m.filename.lower().endswith(".csv")
            ]
            if len(members) != 1 or members[0].file_size > 4_000_000:
                raise ServiceError("Archivio French inatteso o troppo grande.")
            text = archive.read(members[0]).decode("utf-8-sig")
    except (zipfile.BadZipFile, UnicodeError, RuntimeError) as exc:
        raise ServiceError(
            "La fonte French non ha restituito un archivio CSV valido."
        ) from exc
    result: dict[str, list[FactorObservation]] = {key: [] for key in expected}
    started = False
    header = False
    try:
        for row in csv.reader(io.StringIO(text)):
            cells = [cell.strip() for cell in row]
            if not header:
                if cells == ["", *expected]:
                    header = True
                continue
            if not cells or not cells[0]:
                if started:
                    break  # Annual table follows; never append it to monthly data.
                continue
            if not re.fullmatch(r"\d{6}", cells[0]):
                if started and (len(cells) == 1 or re.fullmatch(r"\d{4}", cells[0])):
                    break
                raise ValueError("monthly date")
            if len(cells) != len(expected) + 1:
                raise ValueError("columns")
            started = True
            year, month = int(cells[0][:4]), int(cells[0][4:])
            day = date(year, month, calendar.monthrange(year, month)[1])
            for key, value in zip(expected, cells[1:], strict=True):
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError("finite")
                result[key].append(
                    FactorObservation(
                        date=day,
                        value=None if number in {-99.99, -999.0} else number / 100,
                    )
                )
    except (ValueError, csv.Error, OverflowError) as exc:
        raise ServiceError(
            "Tabella mensile French non valida; nessuna serie aggiornata."
        ) from exc
    if not started:
        raise ServiceError(
            "Tabella mensile French non trovata; verifica il formato della fonte."
        )
    return result


def parse_ecb(payload: bytes) -> list[FactorObservation]:
    points = []
    try:
        reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig")))
        if not {
            "KEY",
            "TIME_PERIOD",
            "OBS_VALUE",
            "UNIT_MEASURE",
            "UNIT_MULT",
        }.issubset(reader.fieldnames or []):
            raise ValueError("header")
        for row in reader:
            if (
                row["KEY"] != "EST.B.EU000A2QQF08.CI"
                or row["UNIT_MEASURE"] != "IX"
                or row["UNIT_MULT"] != "0"
            ):
                raise ValueError("series or units")
            day = date.fromisoformat(row["TIME_PERIOD"])
            if day < date(2019, 10, 1):
                raise ValueError("pre-ESTR")
            raw = row["OBS_VALUE"].strip()
            value = None if not raw else float(raw)
            if value is not None and not math.isfinite(value):
                raise ValueError("finite")
            points.append(FactorObservation(date=day, value=value))
    except (UnicodeError, ValueError, csv.Error, KeyError, AttributeError) as exc:
        raise ServiceError(
            "Risposta BCE non valida: atteso l'indice €STR composto in punti indice."
        ) from exc
    return points
