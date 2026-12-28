"""Lettori locali Fineco e Directa. Nessuna scrittura e nessuna inferenza fiscale.

I PDF Fineco hanno etichette vettoriali: usiamo le celle relative all'ancora
operazione, validando forma e riconciliazione, non l'ordine del testo estratto.
Le Note Informative Directa hanno righe di testo intere: le leggiamo per
etichetta e le validiamo con la stessa riconciliazione degli importi.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from zipfile import ZipFile

from openpyxl import load_workbook
from pypdf import PageObject, PdfReader
from pypdf.generic import DictionaryObject, NameObject

from app.core.diagnostics import diagnostics, request_id
from app.services.errors import ServiceError
from app.services.isin import ISIN_SHAPE

CURRENCY_SHAPE = re.compile(r"[A-Z]{3}")
CURRENCY_SUFFIX = re.compile(r" ([A-Z]{3})$")

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_ROWS = 5000
PARSER_VERSION = "fineco-7"
DIRECTA_PARSER_VERSION = "directa-2"
ZURICH_PARSER_VERSION = "zurich-2"
PDF_VERSIONS = {
    "fineco": PARSER_VERSION,
    "directa": DIRECTA_PARSER_VERSION,
    "zurich": ZURICH_PARSER_VERSION,
}


class PdfParseError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


HEADERS = [
    "Operazione",
    "Data valuta",
    "Descrizione",
    "Titolo",
    "Isin",
    "Segno",
    "Quantita",
    "Divisa",
    "Prezzo",
    "Cambio",
    "Controvalore",
    "Commissioni amministrato",
]
FEE_HEADERS = [
    "Commissioni amministrato",
    "Commissioni Fondi Sw/Ingr/Uscita",
    "Commissioni Fondi Banca Corrispondente",
    "Spese Fondi Sgr",
]


def normalized_text(value) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def xlsx_columns(values: list[str]) -> dict[str, int] | None:
    known = {name.casefold(): name for name in HEADERS + FEE_HEADERS}
    columns = {}
    duplicates = set()
    for index, value in enumerate(values):
        name = known.get(normalized_text(value).casefold())
        if name:
            if name in columns:
                duplicates.add(name)
            columns[name] = index
    if not set(HEADERS[:-1]).issubset(columns) or not any(
        name in columns for name in FEE_HEADERS[:2]
    ):
        return None
    if duplicates:
        raise ValueError("Intestazioni Excel duplicate")
    return columns


def decimal_number(value) -> Decimal:
    if isinstance(value, (int, float, Decimal)):
        result = Decimal(str(value))
    else:
        # Gli importi delle contabili portano la valuta: "9835,52 USD".
        text = CURRENCY_SUFFIX.sub("", str(value).strip())
        if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d+)?", text):
            raise ValueError("Numero italiano non valido")
        try:
            result = Decimal(text.replace(".", "").replace(",", "."))
        except InvalidOperation as exc:
            raise ValueError("Numero non valido") from exc
    if not result.is_finite() or abs(result) > Decimal("1e14"):
        raise ValueError("Importo non valido")
    return result


def number(value) -> float:
    return float(decimal_number(value))


def day(value) -> str:
    if isinstance(value, (date, datetime)):
        return (
            value.date().isoformat()
            if isinstance(value, datetime)
            else value.isoformat()
        )
    return datetime.strptime(str(value).strip()[:10], "%d/%m/%Y").date().isoformat()


def base_row(**fields):
    return {
        "parser": PARSER_VERSION,
        "excluded": None,
        "errors": [],
        "details": {},
        "payload": {},
        **fields,
    }


OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")


def read_workbook(data: bytes) -> list[dict]:
    """Un .xlsx Fineco (foglio «Movimenti Dossier Titoli») o uno storico Zurich."""
    with ZipFile(BytesIO(data)) as archive:
        if sum(item.file_size for item in archive.infolist()) > 40 * 1024 * 1024:
            raise ValueError("Excel troppo grande dopo decompressione")
    book = load_workbook(BytesIO(data), read_only=True, keep_links=False)
    try:
        fineco = "Movimenti Dossier Titoli" in book.sheetnames
    finally:
        book.close()
    if fineco:
        return read_xlsx(data)
    from app.services.imports.zurich import read_zurich_xlsx

    rows = read_zurich_xlsx(data)
    if rows is None:
        raise ValueError("Foglio Movimenti Dossier Titoli non trovato")
    return rows


def read_xlsx(data: bytes) -> list[dict]:
    with ZipFile(BytesIO(data)) as archive:
        if sum(item.file_size for item in archive.infolist()) > 40 * 1024 * 1024:
            raise ValueError("Excel troppo grande dopo decompressione")
    book = load_workbook(
        BytesIO(data), read_only=True, data_only=False, keep_links=False
    )
    try:
        if "Movimenti Dossier Titoli" not in book.sheetnames:
            raise ValueError("Foglio Movimenti Dossier Titoli non trovato")
        sheet = book["Movimenti Dossier Titoli"]
        rows = []
        columns = None
        for index, cells in enumerate(sheet.iter_rows(values_only=True), 1):
            if index > MAX_ROWS + 50:
                raise ValueError("Troppi movimenti nel file")
            values = [str(c).strip() if c is not None else "" for c in cells]
            if columns is None:
                columns = xlsx_columns(values)
                continue
            if not any(values):
                continue
            rows.append(_xlsx_row(index, cells, values, columns))
        if columns is None or not rows:
            raise ValueError("Intestazione o movimenti non trovati")
        return rows
    finally:
        book.close()


def _xlsx_row(index, cells, values, columns) -> dict:
    """Un movimento del foglio Fineco; i problemi finiscono negli errori della riga."""
    raw = {name: cells[position] for name, position in columns.items()}
    description = normalized_text(raw["Descrizione"])
    row = base_row(
        source_kind="xlsx",
        locator=f"riga {index}",
        name=str(raw["Titolo"] or "").strip(),
        isin=str(raw["Isin"] or "").strip(),
        currency=str(raw["Divisa"] or "").strip(),
        details=raw,
    )
    try:
        if any(v.startswith("=") for v in values):
            raise ValueError("Formule non ammesse nei movimenti")
        if not ISIN_SHAPE.fullmatch(row["isin"]):
            raise ValueError("ISIN mancante o non valido")
        row.update(
            trade_date=day(raw["Operazione"]),
            value_date=day(raw["Data valuta"]),
            quantity=number(raw["Quantita"]),
            total=number(raw["Controvalore"]),
        )
        kind = (
            {"A": "buy", "V": "sell"}.get(normalized_text(raw["Segno"]))
            if description == "Compravendita titoli"
            else {"Stacco Cedole": "dividend", "Rimborso": "redemption"}.get(
                description
            )
        )
        row["type"] = kind
        row["payload"] = _xlsx_payload(row, raw, kind)
        transfer = next(
            (
                direction
                for direction in ("carico", "scarico")
                if description.casefold() == f"{direction} giro interno depositi"
            ),
            None,
        )
        if transfer:
            row["internal_transfer"] = transfer
            row["excluded"] = (
                f"Giro interno fra depositi ({transfer}): titoli spostati fra due"
                " dossier, senza compravendita né liquidità."
            )
        elif not kind:
            row["excluded"] = f"Operazione non supportata: {description}"
        if row["currency"] != "EUR" or number(raw["Cambio"]) != 1:
            # Il foglio non dice in che valuta sono controvalore e costi.
            row["excluded"] = (
                "Operazione in valuta: carica la contabile PDF, che riporta il"
                " cambio applicato e gli importi in valuta."
            )
        row["missing"] = _xlsx_missing(kind)
    except (ValueError, TypeError) as exc:
        row["errors"].append(str(exc))
    # Le date Excel sono serializzate, senza dati anagrafici dell'intestazione.
    row["details"] = {
        k: v.isoformat() if isinstance(v, (date, datetime)) else v
        for k, v in raw.items()
    }
    return row


def _xlsx_payload(row, raw, kind) -> dict:
    payload = {
        "type": kind,
        "trade_date": row["trade_date"],
        "fees": number(
            sum(
                (
                    decimal_number(raw[name])
                    for name in FEE_HEADERS
                    if normalized_text(raw.get(name))
                ),
                Decimal(0),
            )
        ),
        "fx_rate": 1,
        "fees_currency": "EUR",
        "tax_currency": "EUR",
    }
    if kind != "dividend":
        payload["quantity"] = row["quantity"]
    return payload


def _xlsx_missing(kind) -> list[str]:
    """I campi che il foglio non porta e che l'utente deve completare."""
    if kind == "dividend":
        return ["tax", "amount"]
    if kind in ("sell", "redemption"):
        return ["tax", "price", "accrued_interest"]
    return []


def pdf_cells(page, metrics=None) -> list[tuple[float, float, str]]:
    cells = []
    identity = (1, 0, 0, 1, 0, 0)
    active_forms = set()
    invocations = 0

    def compose(a, b):
        return (
            a[0] * b[0] + a[1] * b[2],
            a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2],
            a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4],
            a[4] * b[1] + a[5] * b[3] + b[5],
        )

    def extract(contents, resources, parent_matrix):
        nonlocal invocations
        invocations += 1
        if invocations > 1000 or len(active_forms) > 20:
            raise PdfParseError(
                "pdf_extraction_failed", "Struttura PDF troppo complessa."
            )
        resources = resources.get_object()
        xobjects = (
            resources["/XObject"] if "/XObject" in resources else DictionaryObject()
        )
        # pypdf visita il testo dei Form sia localmente sia come riepilogo nel
        # chiamante, senza propagare le matrici. Li percorriamo una sola volta,
        # con le trasformazioni effettive; le immagini non contengono testo.
        local_resources = DictionaryObject(resources)
        local_resources[NameObject("/XObject")] = DictionaryObject(
            {
                name: DictionaryObject({NameObject("/Subtype"): NameObject("/Image")})
                for name in xobjects
            }
        )
        local_page = PageObject(pdf=page.pdf)
        local_page[NameObject("/Resources")] = local_resources
        local_page[NameObject("/Contents")] = contents

        def visitor(text, cm, tm, font, size):
            if metrics is not None:
                metrics["text_length"] += len(text.strip())
            if not text.strip():
                return
            cm = compose(cm, parent_matrix)
            x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
            y = float(page.mediabox.height) - (tm[4] * cm[1] + tm[5] * cm[3] + cm[5])
            value = (round(x, 2), round(y, 2), text.strip())
            if value not in cells:
                cells.append(value)

        def operand(operator, operands, cm, tm):
            if operator != b"Do":
                return
            form = xobjects[operands[0]].get_object()
            if form.get("/Subtype") != "/Form":
                return
            key = id(form)
            if key in active_forms:
                raise PdfParseError("pdf_extraction_failed", "Struttura PDF ciclica.")
            active_forms.add(key)
            try:
                extract(
                    form,
                    form.get("/Resources", resources),
                    compose(form.get("/Matrix", identity), compose(cm, parent_matrix)),
                )
            finally:
                active_forms.remove(key)

        local_page.extract_text(visitor_text=visitor, visitor_operand_before=operand)

    contents = page.get_contents()
    if contents is not None:
        extract(contents, page.get("/Resources", DictionaryObject()), identity)
    return cells


def in_foreign_currency(row: dict, payload: dict, fx: float) -> None:
    """Una contabile in valuta, regolata sul conto in euro.

    Prezzo, rateo, costi e imposte stanno nella valuta del documento, come nella
    scheda del titolo. Il cambio Fineco è in valuta per 1 euro (1,0569 dollari):
    l'operazione vuole euro per 1 unità. Il totale diventa il flusso in euro
    del conto, quello che si confronta con l'operazione calcolata; quello in
    valuta resta nei dettagli.
    """
    rate = Decimal(str(fx))
    total = Decimal(str(row["total"]))
    payload.update(
        fx_rate=float(Decimal(1) / rate),
        fees_currency=row["currency"],
        tax_currency=row["currency"],
    )
    row["details"].update(cambio=fx, totale_valuta=float(total))
    row["total"] = float((total / rate).quantize(Decimal("0.01")))


def in_settlement_currency(row: dict, payload: dict) -> None:
    """Una contabile in valuta senza cambio: regolata nella sua valuta.

    È il conto multivaluta: il broker non converte, e l'importo entra o esce
    dalla sezione in quella valuta del conto. Il totale resta in valuta, come il
    movimento; il controvalore in euro lo calcola l'operazione col cambio del
    giorno (fx_rate lasciato a 1).
    """
    currency = row["currency"]
    payload.update(
        settlement_currency=currency,
        fees_currency=currency,
        tax_currency=currency,
    )
    row["details"].update(regolata_in=currency)


DIRECTA_ANCHOR = "Nota Informativa per l'ordine"
DIRECTA_NUMBER = r"[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?"
DIRECTA_DAY = r"\d{1,2}\.\d{2}\.\d{4}"
# Voci fra controvalore e totale. Le etichette della ritenuta cambiano fra
# le note e possono essere troncate ("Trattenuta per Capital Ga").
DIRECTA_TAX_LABEL = r"(?:Ritenuta:(?: \*)?|Capital Gain|Trattenuta per Capital Ga\w*:?)"


def directa_lines(cells: list[tuple[float, float, str]]) -> list[str]:
    """Righe del documento dall'alto, unendo i frammenti alla stessa altezza."""
    rows: list[list[tuple[float, float, str]]] = []
    for cell in sorted(cells, key=lambda c: (c[1], c[0])):
        if rows and abs(rows[-1][0][1] - cell[1]) < 2:
            rows[-1].append(cell)
        else:
            rows.append([cell])
    return [normalized_text(" ".join(t for _, _, t in sorted(row))) for row in rows]


def is_directa(cells: list[tuple[float, float, str]]) -> bool:
    lines = directa_lines(cells)
    return "DIRECTA SIM" in lines and any(
        line.startswith(DIRECTA_ANCHOR) for line in lines
    )


def directa_day(value: str) -> str:
    return datetime.strptime(value, "%d.%m.%Y").date().isoformat()


def _directa_line(lines, pattern, required=True):
    """L'unica riga della nota che corrisponde al modello (None se facoltativa)."""
    matches = [m for line in lines if (m := re.fullmatch(pattern, line))]
    if len(matches) > 1 or (required and not matches):
        raise PdfParseError(
            "pdf_cell_ambiguous" if matches else "pdf_cell_missing",
            "Riga della Nota Informativa assente o ambigua.",
        )
    return matches[0] if matches else None


def _directa_executions(lines):
    """Gli eseguiti dell'ordine, in ordine di orario."""
    n = DIRECTA_NUMBER
    executions = [
        m
        for line in lines
        if (
            m := re.fullmatch(
                rf"({DIRECTA_DAY}) (\d{{2}}:\d{{2}}:\d{{2}}) Eseguito(?: \((.+?)\))?"
                rf" ({n}) ({n}) ({n}) ({DIRECTA_DAY})",
                line,
            )
        )
    ]
    if not executions:
        raise PdfParseError(
            "pdf_cell_missing", "Riga della Nota Informativa assente o ambigua."
        )
    executions.sort(key=lambda m: m[2])
    return executions


@dataclass(frozen=True)
class _DirectaNote:
    """Le righe lette dalla nota e gli importi ricavati dagli eseguiti."""

    lines: list[str]
    kind: str
    title: re.Match
    operation: re.Match
    executed_for: re.Match
    trade_value: re.Match
    settlement: re.Match
    executions: list[re.Match]
    parts: list[tuple[Decimal, Decimal, Decimal]]
    quantity: Decimal
    gross: Decimal
    price: Decimal
    fees: Decimal
    tax: Decimal
    total: Decimal


def parse_directa_lines(
    cells: list[tuple[float, float, str]], page_number: int
) -> dict:
    lines = directa_lines(cells)
    n = DIRECTA_NUMBER
    order = _directa_line(lines, rf"{re.escape(DIRECTA_ANCHOR)} (\w+)")[1]
    title = _directa_line(
        lines, rf"per (l'acquisto|la vendita) di: ({n}) (.+?) ISIN (\S+)(?: (.+))?"
    )
    if not ISIN_SHAPE.fullmatch(title[4]):
        raise PdfParseError("pdf_isin_missing", "ISIN del PDF assente o ambiguo")
    kind = "buy" if title[1] == "l'acquisto" else "sell"
    operation = _directa_line(
        lines, r"Tipo di Operazione: (\S+) Mercato di esecuzione: (.+)"
    )
    executed_for = _directa_line(lines, rf"eseguito per: ({n})")
    intermediary = _directa_line(lines, r"tramite l'intermediario (.+)", False)
    header = _directa_line(lines, r"Quantita'? (\S+) Prezzo Valuta")
    executions = _directa_executions(lines)
    execution = executions[0]
    trade_value = _directa_line(lines, rf"Controvalore: ({n}) ({n})")
    fees_line = _directa_line(lines, rf"Commissioni:(?: ({n}))?")
    tax_line = _directa_line(
        lines, rf"{DIRECTA_TAX_LABEL}(?: ({n}))?(?: ({n}))?", False
    )
    settlement = _directa_line(lines, rf"Totale a Vs\. (Debito|Credito) ({n})")
    result = _directa_line(lines, rf"Risultato lordo operazione ({n}) euro", False)

    parts = [
        (decimal_number(m[4]), decimal_number(m[5]), decimal_number(m[6]))
        for m in executions
    ]
    quantity = sum((q for q, _, _ in parts), Decimal(0))
    gross = sum((g for _, g, _ in parts), Decimal(0))
    # La banca arrotonda il controvalore di ogni eseguito e accanto al totale
    # stampa il rapporto con la quantità, troncato a quattro decimali. Il prezzo
    # registrato è quel rapporto non troncato: riproduce la cassa al centesimo.
    note = _DirectaNote(
        lines=lines,
        kind=kind,
        title=title,
        operation=operation,
        executed_for=executed_for,
        trade_value=trade_value,
        settlement=settlement,
        executions=executions,
        parts=parts,
        quantity=quantity,
        gross=gross,
        price=gross / quantity,
        fees=decimal_number(fees_line[1]) if fees_line[1] else Decimal(0),
        tax=(decimal_number(tax_line[1]) if tax_line and tax_line[1] else Decimal(0)),
        total=decimal_number(settlement[2]),
    )
    row = base_row(
        parser=DIRECTA_PARSER_VERSION,
        source_kind="pdf",
        locator=f"pagina {page_number}",
        isin=title[4],
        name=title[3],
        type=kind,
        missing=[],
        trade_date=directa_day(execution[1]),
        execution_time=execution[2],
        value_date=directa_day(execution[7]),
        broker_order=order,
        broker_id=f"{order}-{execution[2].replace(':', '')}",
        quantity=float(quantity),
        currency="EUR" if header[1] == "Euro" else header[1],
        total=float(note.total),
    )
    row["payload"] = {
        "type": kind,
        "trade_date": row["trade_date"],
        "quantity": row["quantity"],
        "price": float(note.price),
        "fees": float(abs(note.fees)),
        "tax": float(abs(note.tax)),
        "tax_source": "document" if kind == "sell" else "unknown",
        "accrued_interest": 0,
        "fx_rate": 1,
        "fees_currency": "EUR",
        "tax_currency": "EUR",
    }
    row["details"] = {
        "mercato": operation[2],
        "intermediario": intermediary[1] if intermediary else None,
        "fase": title[5],
        "esecuzione": execution[3],
        "eseguiti": " · ".join(f"{m[4]} a {m[6]} ({m[2]})" for m in executions),
        "commissioni": float(note.fees),
        "ritenuta": float(note.tax),
        "prezzo_medio_carico": (
            float(decimal_number(tax_line[2])) if tax_line and tax_line[2] else None
        ),
        "risultato_lordo": float(decimal_number(result[1])) if result else None,
    }
    row["errors"].extend(_directa_errors(note))
    if row["currency"] != "EUR":
        row["excluded"] = "Prima versione: solo operazioni EUR con cambio 1."
    return row


def _directa_errors(note: _DirectaNote) -> list[str]:
    """Le riconciliazioni della nota: quantità, tipo, controvalore e totale."""
    errors = []
    buy = note.kind == "buy"
    if len({(m[1], m[7]) for m in note.executions}) > 1:
        errors.append("Eseguiti con date diverse: caso non supportato automaticamente.")
    if decimal_number(note.executed_for[1]) != note.quantity:
        errors.append("Quantità eseguita e somma degli eseguiti non coincidenti.")
    if decimal_number(note.title[2]) != note.quantity:
        errors.append("Ordine eseguito solo in parte: verifica la quantità.")
    if note.operation[1] != ("Acquisto" if buy else "Vendita") or note.settlement[
        1
    ] != ("Debito" if buy else "Credito"):
        errors.append("Tipo di operazione PDF non coerente.")
    if decimal_number(note.trade_value[1]) != note.gross or abs(
        decimal_number(note.trade_value[2]) - note.price
    ) > Decimal("0.0001"):
        errors.append("Controvalore PDF non riconciliato.")
    # Il prezzo è arrotondato a quattro decimali: la tolleranza cresce con la quantità.
    if any(
        abs(q * p - g) > Decimal("0.01") + q * Decimal("0.00005")
        for q, g, p in note.parts
    ):
        errors.append("Quantità, prezzo e controvalore PDF non riconciliati.")
    if buy and note.tax:
        errors.append("Ritenuta su un acquisto: caso non supportato automaticamente.")
    sign = 1 if buy else -1
    if abs(note.gross + sign * (abs(note.fees) + abs(note.tax)) - note.total) > Decimal(
        "0.01"
    ):
        errors.append("Totale PDF non riconciliato.")
    if _unknown_directa_entries(note):
        errors.append("Voci PDF non riconosciute fra controvalore e totale.")
    return errors


def _unknown_directa_entries(note: _DirectaNote) -> bool:
    known = (
        r"Controvalore: .*",
        r"Commissioni:.*",
        rf"{DIRECTA_TAX_LABEL}.*",
        r"Totale a Vs\. .*",
    )
    first = note.lines.index(note.trade_value[0])
    last = note.lines.index(note.settlement[0])
    return any(
        not any(re.fullmatch(p, line) for p in known)
        for line in note.lines[first : last + 1]
    )


def _fineco_reader():
    from app.services.imports.fineco_pdf import parse_pdf_cells

    return parse_pdf_cells


def _zurich_reader():
    from app.services.imports.zurich import parse_zurich_cells

    return parse_zurich_cells


PDF_READERS = {
    "fineco": _fineco_reader,
    "directa": lambda: parse_directa_lines,
    "zurich": _zurich_reader,
}


def pdf_model(cells) -> str:
    """Il modello del PDF: Zurich e Directa si riconoscono dal testo, Fineco no."""
    from app.services.imports.zurich import is_zurich

    if is_zurich(cells):
        return "zurich"
    return "directa" if is_directa(cells) else "fineco"


def pdf_anchors(model, cells) -> int:
    if model == "directa":
        return sum(line.startswith(DIRECTA_ANCHOR) for line in directa_lines(cells))
    if model == "zurich":
        return sum(t == "Dati operazione" for _, _, t in cells)
    from app.services.imports.fineco_pdf import operation_labels

    return operation_labels(cells)


def read_pdf(data: bytes) -> list[dict]:
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise PdfParseError(
                "pdf_protected", "PDF protetto: caricare una copia senza password"
            )
        if not 1 <= len(reader.pages) <= 50:
            raise PdfParseError(
                "pdf_page_limit", "Il PDF deve contenere da 1 a 50 pagine"
            )
        pages = len(reader.pages)
    except Exception as exc:
        diagnostics.emit(
            "import.pdf_failed",
            level="ERROR",
            parser=PARSER_VERSION,
            stage="open",
            error_code=getattr(exc, "code", "pdf_damaged"),
            error_type=type(exc).__name__,
            exc=exc,
        )
        raise
    rows = []
    for i, page in enumerate(reader.pages, 1):
        cells = []
        metrics = {"text_length": 0}
        failure = None
        stage = "extract"
        model = "fineco"
        try:
            cells = pdf_cells(page, metrics)
            stage = "recognize"
            model = pdf_model(cells)
            row = PDF_READERS[model]()(cells, i)
            code = (
                "pdf_reconciliation_failed"
                if row["errors"]
                else "pdf_excluded"
                if row.get("excluded")
                else None
            )
        except Exception as exc:  # noqa: BLE001 - un PDF illeggibile diventa una riga in errore
            failure = exc
            code = getattr(
                exc,
                "code",
                "pdf_extraction_failed" if stage == "extract" else "pdf_value_invalid",
            )
            if code == "pdf_text_absent" and metrics["text_length"]:
                code = "pdf_coordinates_unusable"
                exc = PdfParseError(
                    code,
                    "Testo presente, ma coordinate PDF non utilizzabili dal lettore.",
                )
            row = base_row(
                parser=PDF_VERSIONS[model],
                source_kind="pdf",
                locator=f"pagina {i}",
                name="Pagina da verificare",
                isin="",
                currency="",
                errors=[
                    str(exc)
                    if isinstance(exc, PdfParseError)
                    else "Valori PDF non leggibili o non validi."
                ],
                missing=[],
            )
        row["diagnostic_reference"] = request_id.get()
        row["error_code"] = code
        diagnostics.emit(
            "import.pdf_page",
            exc=failure,
            level="WARNING" if code else "INFO",
            parser=row["parser"],
            page=i,
            pages=pages,
            cells=len(cells),
            text_length=metrics["text_length"],
            anchors=pdf_anchors(model, cells),
            stage=stage,
            error_code=code,
            status="warning" if code else "ok",
        )
        rows.append(row)
    return rows


def parse_document(filename: str, data: bytes) -> list[dict]:
    if not data or len(data) > MAX_FILE_BYTES:
        raise ServiceError("File vuoto o superiore a 10 MB.")
    name = filename.lower()
    try:
        if name.endswith(".xls") and data.startswith(OLE_MAGIC):
            from app.services.imports.zurich import read_xls

            return read_xls(data)
        if name.endswith(".xlsx") and data.startswith(b"PK"):
            return read_workbook(data)
        # Come i lettori PDF, l'intestazione è ammessa nei primi 1024 byte: le
        # Note Informative Directa scaricate hanno un byte prima di "%PDF-".
        if filename.lower().endswith(".pdf") and b"%PDF-" in data[:1024]:
            return read_pdf(data)
        raise ValueError("Caricare un file XLSX, XLS o PDF valido")
    except ServiceError:
        raise
    except PdfParseError as exc:
        raise ServiceError(str(exc)) from exc
    except Exception as exc:
        # Mai riversare contenuti del documento o errori della libreria nei log.
        raise ServiceError(
            "Documento non leggibile o formato Fineco, Directa o Zurich non riconosciuto."
        ) from exc
