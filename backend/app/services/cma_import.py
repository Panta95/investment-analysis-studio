"""Local, conservative readers for JPM EUR assumption matrices; never run macros."""

import base64
import hashlib
import io
import math
import re
import zipfile

import numpy as np
from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string
from pypdf import PdfReader

from app.core.application_warnings import diagnostic_warning
from app.db.construction import encode, save_edition
from app.schemas.construction import CmaAsset, CmaData
from app.services.errors import ConflictError, ServiceError


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def decode_file(payload):
    try:
        raw = base64.b64decode(payload.content_base64, validate=True)
    except ValueError as exc:
        raise ServiceError("File base64 non valido.") from exc
    if not raw or len(raw) > 6 * 1024 * 1024:
        raise ServiceError("Scegli un file fino a 6 MiB.")
    suffix = payload.filename.lower().rsplit(".", 1)[-1]
    if suffix not in {"pdf", "xlsx"}:
        raise ServiceError("Sono supportati XLSX e PDF testuali J.P. Morgan EUR.")
    return raw, suffix


def workbook(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if (
                sum(z.file_size for z in archive.infolist()) > 40 * 1024 * 1024
                or len(archive.infolist()) > 1000
            ):
                raise ServiceError("Il foglio Excel supera i limiti di lettura.")
        return load_workbook(
            io.BytesIO(raw), data_only=True, read_only=True, keep_links=False
        )
    except (ValueError, KeyError, zipfile.BadZipFile, OSError) as exc:
        raise ServiceError("Il file non è un Excel XLSX leggibile.") from exc


def inspect_file(payload):
    raw, suffix = decode_file(payload)
    if suffix == "pdf":
        return {"sheets": [], "rows": [], "format": suffix}
    book = workbook(raw)
    try:
        sheet = (
            book[payload.sheet]
            if payload.sheet in book.sheetnames
            else book.worksheets[0]
        )
        return {
            "format": suffix,
            "sheets": book.sheetnames,
            "selected_sheet": sheet.title,
            "rows": [
                [str(v)[:180] if v is not None else "" for v in row]
                for row in sheet.iter_rows(
                    min_row=1, max_row=20, max_col=12, values_only=True
                )
            ],
        }
    finally:
        book.close()


def group_for(name):
    name = name.lower()
    if name == "euro inflation":
        return "inflation"
    if any(
        s in name
        for s in (
            "private",
            "venture",
            "hedge fund",
            "direct lending",
            "core real",
            "value-added",
            "commercial mortgage",
            "infrastructure",
            "timberland",
            "transport",
        )
    ):
        return "excluded"
    if name == "gold":
        return "gold"
    if "commodit" in name:
        return "commodities"
    if "cash" in name:
        return "cash"
    if any(s in name for s in ("equity", "large cap", "small cap", "reit")):
        return "equity"
    if any(
        s in name for s in ("bond", "debt", "treasur", "credit", "loan", "convertible")
    ):
        return "bonds"
    return "excluded"


def asset(name, compound, arithmetic, volatility):
    name = re.sub(r"\s+", " ", name).strip()
    identifier = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return CmaAsset(
        id=identifier,
        name=name,
        group=group_for(name),
        compound_pct=compound,
        arithmetic_pct=arithmetic,
        volatility_pct=volatility,
        benchmark=name,
        hedging="EUR hedged"
        if re.search(r"\bhedged\b", name, re.IGNORECASE)
        else "Secondo la classe della fonte; non dedotto dalla quotazione",
    )


def _number(value):
    if isinstance(value, bool) or value is None:
        raise ServiceError("Valore numerico mancante o non valido nella matrice.")
    try:
        result = float(
            str(value).replace("−", "-").replace(",", ".").replace("%", "").strip()
        )
    except ValueError as exc:
        raise ServiceError(
            f"Valore numerico non riconosciuto: {str(value)[:60]}."
        ) from exc
    if not math.isfinite(result):
        raise ServiceError("La matrice contiene valori non finiti.")
    return result


def _validate_currency_year(text):
    if not re.search(
        r"Euro assumptions|Assumption matrix\s*:\s*Euro|\bEUR\b", text, re.IGNORECASE
    ):
        raise ServiceError(
            "La matrice deve dichiarare esplicitamente EUR / Euro assumptions."
        )
    years = re.findall(
        r"(?:Compound|Arithmetic)\s+return\s+(20\d{2})", text, re.IGNORECASE
    )
    if not years or not re.search(r"annuali[sz]ed\s+volatility", text, re.IGNORECASE):
        raise ServiceError(
            "Formato CMA non riconosciuto: servono rendimento composto, aritmetico e volatilità annualizzata."
        )
    year = max(map(int, years))
    if not re.search(
        rf"Arithmetic\s+return\s+{year}", text, re.IGNORECASE
    ) or not re.search(rf"Compound\s+return\s+{year}", text, re.IGNORECASE):
        raise ServiceError(
            "Le colonne dei rendimenti non appartengono alla stessa edizione."
        )
    return year


def _matrix(rows, n):
    # Both the full and lower triangular official layouts are supported.
    triangular = all(len(row) == i + 1 for i, row in enumerate(rows))
    full = all(len(row) == n for row in rows)
    if not (triangular or full):
        raise ServiceError(
            "Matrice incompleta: il numero delle correlazioni non coincide con le classi."
        )
    matrix = np.eye(n)
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            matrix[i, j] = value
            if triangular:
                matrix[j, i] = value
    if (
        not np.isfinite(matrix).all()
        or np.max(np.abs(matrix)) > 1
        or not np.allclose(matrix, matrix.T, atol=1e-10, rtol=0)
        or not np.allclose(np.diag(matrix), 1, atol=1e-10, rtol=0)
    ):
        raise ServiceError(
            "Correlazioni non valide: controlla intervallo, simmetria e diagonale."
        )
    return matrix.tolist()


def parse_pdf(raw):
    try:
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted or len(reader.pages) > 10:
            raise ServiceError(
                "Usa la sola matrice EUR, PDF testuale non cifrato di massimo 10 pagine."
            )
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except ServiceError:
        raise
    except Exception as exc:
        raise ServiceError(
            "PDF non leggibile. Non sono supportate scansioni o OCR."
        ) from exc
    year = _validate_currency_year(text)
    # Official 2026 order: current compound, current arithmetic, volatility,
    # previous compound, then lower triangular correlations. Rotated column
    # headings have a different extraction order and must not determine this.
    if not re.search(rf"Compound\s+return\s+{year - 1}", text, re.IGNORECASE):
        raise ServiceError(
            "Layout PDF non riconosciuto: manca la colonna dell’edizione precedente."
        )
    assets, correlations = [], []
    for line in text.splitlines():
        match = re.match(
            r"^([A-Za-z][A-Za-z0-9 .&/()'’+–-]*?)\s+(-?\d+[.,]\d+\s+.*)$", line.strip()
        )
        if not match:
            continue
        name, values = match.groups()
        if not re.fullmatch(r"[\d.,\s−-]+", values):
            continue
        numbers = [_number(v) for v in values.split()]
        if len(numbers) < 5:
            continue
        assets.append(asset(name, numbers[0], numbers[1], numbers[2]))
        correlations.append(numbers[4:])
    if len(assets) < 2 or assets[0].name != "Euro Inflation":
        raise ServiceError(
            "Tabella PDF incompleta o formato non supportato: nessun dato è stato importato."
        )
    axis = re.search(
        rf"Compound\s+return\s+{year - 1}\s*\(%\)\s*(.*?)Annualized\s+volatility",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if axis is None or re.sub(r"\s+", " ", axis.group(1)).strip() != " ".join(
        a.name for a in assets
    ):
        raise ServiceError(
            "Le classi estratte dal PDF non coincidono con tutte le intestazioni della matrice. Importazione rifiutata."
        )
    # Detect lost/reordered rows with the triangular lengths and diagonal.
    return year, assets, _matrix(correlations, len(assets))


_RETURN_KEYS = ("compound", "arithmetic", "volatility")


def _return_patterns(year):
    return (
        ("compound", rf"compound return {year}\b"),
        ("arithmetic", rf"arithmetic return {year}\b"),
        ("volatility", r"annuali[sz]ed volatility"),
    )


def _excel_sheet(book, payload):
    if payload.sheet and payload.sheet not in book.sheetnames:
        raise ServiceError("Foglio non trovato: scegli un foglio dall’anteprima.")
    sheet = book[payload.sheet] if payload.sheet else book.worksheets[0]
    if sheet.max_row > 600 or sheet.max_column > 160:
        raise ServiceError(
            "Scegli il foglio della sola matrice CMA (massimo 600 righe e 160 colonne)."
        )
    return sheet


def _return_columns(cells, year):
    """Le colonne di rendimenti e volatilita' dell'edizione, e l'ultima riga di intestazione."""
    found = {}
    header_row = None
    for ri, row in enumerate(cells):
        for ci, cell in enumerate(row):
            label = re.sub(r"\s+", " ", str(cell.value or "")).lower()
            for key, pattern in _return_patterns(year):
                if re.search(pattern, label):
                    found[key] = ci
                    header_row = max(header_row or 0, ri)
    if not all(k in found for k in _RETURN_KEYS):
        raise ServiceError("Intestazioni dei rendimenti non riconosciute.")
    return found, header_row


def _apply_column_choices(found, columns, sheet):
    """Le colonne indicate a mano, in lettere Excel, prevalgono su quelle trovate."""
    allowed = {"name", *_RETURN_KEYS, "correlation"}
    if not set(columns) <= allowed:
        raise ServiceError("Selettori di colonna non riconosciuti.")
    for key, letter in columns.items():
        if not letter.strip():
            continue
        try:
            found[key] = column_index_from_string(letter.upper().strip()) - 1
        except ValueError as exc:
            raise ServiceError(
                "Specifica le colonne con lettere Excel, per esempio B o AF."
            ) from exc
        if found[key] >= sheet.max_column:
            raise ServiceError("Colonna fuori dal foglio.")


def _check_column_editions(cells, found, header_row, year):
    """Una colonna scelta a mano non puo' reinterpretare i dati di un altro anno."""
    for key, pattern in _return_patterns(year):
        labels = " ".join(
            str(row[found[key]].value or "").replace("\n", " ")
            for row in cells[: header_row + 1]
        ).lower()
        if not re.search(pattern, labels):
            raise ServiceError(
                f"La colonna {key} non ha l’intestazione dell’edizione {year}."
            )


def _first_asset_row(cells, found, header_row):
    """La riga di Euro Inflation sotto le intestazioni; la sua colonna e' quella dei nomi."""
    for ri, row in enumerate(cells):
        if ri <= header_row:
            continue
        for ci, cell in enumerate(row):
            if str(cell.value or "").strip() == "Euro Inflation":
                found.setdefault("name", ci)
                return ri
    raise ServiceError("Prima riga Euro Inflation non trovata sotto le intestazioni.")


def _correlation_column(cells, found, start, max_column):
    """La prima colonna delle correlazioni: quella intestata Euro Inflation, dopo i rendimenti."""
    if "correlation" in found:
        return found["correlation"]
    for ci in range(max(found[k] for k in _RETURN_KEYS) + 1, max_column):
        if any(
            str(row[ci].value or "").strip() == "Euro Inflation"
            for row in cells[:start]
        ):
            return ci
    raise ServiceError("Indica la prima colonna delle correlazioni (Euro Inflation).")


def _percent(cell):
    """Un valore della matrice in punti percentuali, anche se la cella e' formattata in %."""
    value = _number(cell.value)
    numeric_format = re.sub(r'"[^"]*"|\\.', "", cell.number_format)
    if isinstance(cell.value, (float, int)) and "%" in numeric_format:
        return value * 100
    return value


def _asset_rows(cells, found, start):
    """Le classi con rendimenti e volatilita', e le loro righe di correlazioni."""
    assets, matrix_rows = [], []
    for row in cells[start:]:
        name = str(row[found["name"]].value or "").strip()
        values = [row[found[k]].value for k in _RETURN_KEYS]
        if not any(v is not None for v in values):
            continue
        if not name or not all(v is not None for v in values):
            raise ServiceError("Riga CMA incompleta: nome o rendimento mancante.")
        assets.append(asset(name, *(_percent(row[found[k]]) for k in _RETURN_KEYS)))
        tail = [c.value for c in row[found["correlation"] :]]
        while tail and tail[-1] is None:
            tail.pop()
        matrix_rows.append([_number(v) for v in tail])
    return assets, matrix_rows


def _check_axis(cells, found, start, assets):
    """Si verificano le intestazioni, invece di accettare un riordino numericamente valido."""
    n = len(assets)
    axis = None
    for row in cells[:start]:
        labels = [
            re.sub(r"\s+", " ", str(c.value or "")).strip()
            for c in row[found["correlation"] : found["correlation"] + n]
        ]
        if labels and labels[0] == "Euro Inflation":
            axis = labels
    if axis != [a.name for a in assets]:
        raise ServiceError(
            "Le intestazioni delle correlazioni non coincidono con l’ordine delle classi."
        )


def parse_excel(raw, payload):
    book = workbook(raw)
    try:
        sheet = _excel_sheet(book, payload)
        cells = list(sheet.iter_rows())
        text = "\n".join(
            str(c.value).replace("\n", " ")
            for row in cells
            for c in row
            if c.value is not None
        )
        year = _validate_currency_year(text)
        found, header_row = _return_columns(cells, year)
        _apply_column_choices(found, payload.columns, sheet)
        _check_column_editions(cells, found, header_row, year)
        start = _first_asset_row(cells, found, header_row)
        found["correlation"] = _correlation_column(
            cells, found, start, sheet.max_column
        )
        assets, matrix_rows = _asset_rows(cells, found, start)
        _check_axis(cells, found, start, assets)
        return year, assets, _matrix(matrix_rows, len(assets))
    finally:
        book.close()


def preview(payload):
    raw, suffix = decode_file(payload)
    try:
        year, assets, correlation = (
            parse_pdf(raw) if suffix == "pdf" else parse_excel(raw, payload)
        )
        if len({a.id for a in assets}) != len(assets):
            raise ServiceError("Classi CMA duplicate.")
        data = CmaData(
            name=f"J.P. Morgan {year} · EUR",
            edition_year=year,
            as_of=payload.as_of,
            source_url=payload.source_url,
            assets=assets,
            correlation=correlation,
        ).model_dump(mode="json")
    except ServiceError:
        raise
    except (ValueError, IndexError, TypeError) as exc:
        raise ServiceError(
            "Matrice non valida: controlla formato, colonne e valori."
        ) from exc
    # The complete source can include redundant indices and illiquid assets.
    # Do not alter or reject usable submatrices because of rounding elsewhere.
    minimum_eigenvalue = float(np.linalg.eigvalsh(np.array(correlation)).min())
    file_hash = hashlib.sha256(raw).hexdigest()
    token = digest({"file_hash": file_hash, "data": data})
    return {
        "data": data,
        "file_hash": file_hash,
        "preview_token": token,
        "matrix_min_eigenvalue": minimum_eigenvalue,
        "warnings": [
            diagnostic_warning(
                "cma_import.la_data_dei_dati_quella.df0d48",
                "La data dei dati è quella indicata nell’anteprima: verificarla nella pubblicazione.",
            ),
            diagnostic_warning(
                "cma_import.le_correlazioni_originali_sono_conservate.48176a",
                "Le correlazioni originali sono conservate; le eventuali rettifiche sono valutate sul sottoinsieme usato nella simulazione.",
            ),
        ],
    }


def confirm(payload):
    result = preview(payload)
    if result["preview_token"] != payload.preview_token:
        raise ConflictError(
            "File o parametri cambiati: ripeti l’anteprima.", code="cma_preview_changed"
        )
    raw, _ = decode_file(payload)
    return save_edition(
        result["data"],
        raw,
        result["preview_token"],
        result["file_hash"],
        payload.filename,
    )
