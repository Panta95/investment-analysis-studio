"""Lettori Zurich Bank: PDF «Dettaglio eseguito» ed Excel «Storico movimenti».

Zurich non riporta l'ISIN in nessuno dei due documenti. Lo strumento è la
denominazione della banca (``instrument_key``), identica nel PDF e nell'Excel;
l'utente la associa una volta alla sua scheda e l'associazione resta per gli
import successivi.

Ogni PDF è un eseguito, con il suo «Numero eseguito». Un ordine eseguito in più
tranche ha anche un riepilogo (numero che finisce per «/0», causale
«MULTIESEGUI»): sono la somma degli eseguiti, che si registrano uno per uno, e
il riepilogo resta fuori per non contare l'ordine due volte.

L'intestazione del PDF (cliente e dossier) sta sopra «Dati operazione» e non
viene letta: i campi si prendono soltanto dal blocco dei dati.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO

from app.services.imports.parsers import (
    MAX_ROWS,
    ZURICH_PARSER_VERSION,
    PdfParseError,
    base_row,
    decimal_number,
    normalized_text,
)

BROKER = "zurich"
ANCHOR = "Dati operazione"
TITLE = "DETTAGLIO ESEGUITO"
CENT = Decimal("0.01")
TOLERANCE = Decimal("0.011")

#: Le causali Zurich. L'Excel le tronca a 20 caratteri («PAGAMENTO PROVENTO C»).
OPERATIONS = {
    "ACQUISTO A CONTANTI": "buy",
    "VENDITA A CONTANTI": "sell",
    "CEDOLE": "dividend",
    "DIVIDENDI": "dividend",
    "PAGAMENTO PROVENTO CERTIFICATE": "dividend",
    "RIMBORSO TITOLI": "redemption",
    "RIMBORSO CERTIFICATES": "redemption",
}
SUMMARIES = {"ACQUISTO MULTIESEGU": "buy", "VENDITA MULTIESEGU": "sell"}
SUMMARY_REASON = (
    "Riepilogo di un ordine eseguito in più tranche: si registrano i singoli "
    "eseguiti dello stesso ordine, per non contarlo due volte."
)

#: Carichi e scarichi dello storico (solo Excel). Nei dossier di fondi sono le
#: sottoscrizioni (controvalore negativo) e i rimborsi (positivo); a controvalore
#: nullo sono titoli entrati o usciti senza liquidità: un trasferimento da
#: un'altra banca, una conversione di classe, una rettifica.
CARICO, SCARICO = "CARICO", "SCARICO"
#: Sotto un euro il controvalore non è un regolamento (Zurich scrive 0,13 sul
#: carico di certificati trasferiti da fuori).
NO_SETTLEMENT = Decimal("1")
INTERNAL_REASON = (
    "Carico e scarico dello stesso titolo nello stesso giorno: giro interno fra "
    "dossier, senza compravendita né liquidità."
)
UNSETTLED_OUT_REASON = (
    "Titoli usciti senza controvalore (conversione di classe o trasferimento): "
    "da registrare a mano se serve."
)

PDF_LABELS = (
    "Operazione",
    "Stato",
    "Codice Titolo",
    "Denominazione",
    "Numero Eseguito",
    "Data/Ora",
    "Data Valuta",
    "Divisa trattazione",
    "Quantità eseguita",
    "Prezzo",
    "Cambio",
    "Data cambio",
    "Controvalori",
    "Controvalore di mercato",
    "Ritenute",
    "Commissioni",
    "Commissioni valutarie",
    "Rateo netto",
    "Spese",
    "Tasse",
    "Controvalore totale",
    "Divisa regolamento",
)
OPTIONAL_LABELS = {"Stato", "Data cambio", "Controvalori", "Commissioni valutarie"}
XLSX_HEADERS = (
    "Data operazione",
    "Data valuta",
    "Titolo",
    "Causale",
    "Quantità",
    "Divisa",
    "Prezzo",
    "Controvalore",
)


def instrument_key(name: str) -> str:
    """La denominazione Zurich normalizzata: la stessa nel PDF e nell'Excel."""
    return normalized_text(name).casefold()


def operation_kind(text: str) -> tuple[str | None, bool]:
    """Il tipo di operazione e se la causale è un riepilogo di più eseguiti."""
    causale = normalized_text(text).upper()
    for prefix, kind in SUMMARIES.items():
        if causale.startswith(prefix):
            return kind, True
    for name, kind in OPERATIONS.items():
        # La causale troncata dall'Excel è l'inizio di quella completa.
        if causale == name or (len(causale) >= 20 and name.startswith(causale)):
            return kind, False
    return None, False


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def settled_price(quantity, price, factor, market) -> float:
    """Il prezzo da registrare perché l'app ritrovi il controvalore della banca.

    La banca arrotonda prezzo per quantità al centesimo per eccesso sul mezzo
    centesimo; l'app moltiplica in virgola mobile. Quando i due risultati si
    separano si registra il rapporto fra controvalore e quantità, non troncato
    (come per Directa): la cassa torna al centesimo.
    """
    quantity, price, factor = (
        Decimal(str(quantity)),
        Decimal(str(price)),
        Decimal(factor),
    )
    market = Decimal(str(market))
    if round(float(quantity) * float(price) * float(factor), 2) == float(market):
        return float(price)
    return float(market / (quantity * factor))


# ---------------------------------------------------------------- PDF


def _rows(cells):
    rows: list[list[tuple[float, float, str]]] = []
    for cell in sorted(cells, key=lambda c: (c[1], c[0])):
        if rows and abs(rows[-1][0][1] - cell[1]) < 2:
            rows[-1].append(cell)
        else:
            rows.append([cell])
    return rows


def is_zurich(cells) -> bool:
    texts = {normalized_text(t) for _, _, t in cells}
    return {TITLE, ANCHOR, "Controvalore totale"} <= texts


def pdf_fields(cells) -> dict[str, str]:
    """Etichetta e valore delle righe sotto «Dati operazione», mai sopra."""
    anchors = [y for _, y, t in cells if normalized_text(t) == ANCHOR]
    if len(anchors) != 1:
        raise PdfParseError(
            "pdf_anchor_multiple" if anchors else "pdf_model_unknown",
            "Dettaglio eseguito Zurich non riconosciuto.",
        )
    labels = [x for x, y, t in cells if normalized_text(t) == "Operazione"]
    if len(labels) != 1:
        raise PdfParseError("pdf_cell_missing", "Etichetta «Operazione» assente.")
    # Le etichette stanno in una colonna, i valori in quella successiva.
    split = labels[0] + 120
    fields: dict[str, str] = {}
    for row in _rows([c for c in cells if c[1] > anchors[0] + 2]):
        label = normalized_text(" ".join(t for x, _, t in row if x < split))
        value = normalized_text(" ".join(t for x, _, t in row if x >= split))
        if label not in PDF_LABELS:
            continue
        if label in fields:
            raise PdfParseError("pdf_cell_ambiguous", f"Campo «{label}» ripetuto.")
        fields[label] = value
    missing = [
        label
        for label in PDF_LABELS
        if label not in OPTIONAL_LABELS and not fields.get(label)
    ]
    if missing:
        raise PdfParseError(
            "pdf_cell_missing", "Campi del PDF Zurich assenti: " + ", ".join(missing)
        )
    return fields


def _pdf_day(value: str) -> str:
    return datetime.strptime(value[:10], "%d-%m-%Y").date().isoformat()


class _Amounts:
    """Gli importi del dettaglio eseguito, in Decimal."""

    def __init__(self, fields):
        number = decimal_number
        self.quantity = number(fields["Quantità eseguita"])
        self.price = number(fields["Prezzo"])
        self.fx = number(fields["Cambio"])  # unità di valuta per 1 euro
        self.market = number(fields["Controvalore di mercato"])
        self.withholding = number(fields["Ritenute"])
        self.accrued = number(fields["Rateo netto"])
        # Commissioni, spese e tasse (Tobin) sono costi addebitati in euro.
        self.fees = (
            number(fields["Commissioni"])
            + number(fields["Spese"])
            + number(fields["Tasse"])
        )
        self.total = number(fields["Controvalore totale"])
        if self.quantity <= 0 or self.price < 0 or self.fx <= 0 or self.fees < 0:
            raise ValueError("Quantità, prezzo, cambio o costi non validi.")

    def eur(self, amount: Decimal) -> Decimal:
        """Un importo nella valuta del titolo, in euro al cambio del documento."""
        return amount / self.fx

    def percent(self) -> bool | None:
        """True se il controvalore è in percentuale del nominale (obbligazioni)."""
        if not self.market:
            return None
        if self.market == cents(self.quantity * self.price):
            return False
        if self.market == cents(self.quantity * self.price / 100):
            return True
        raise PdfParseError(
            "pdf_reconciliation_failed",
            "Quantità, prezzo e controvalore di mercato non riconciliati.",
        )


def parse_zurich_cells(cells, page_number: int) -> dict:
    fields = pdf_fields(cells)
    kind, summary = operation_kind(fields["Operazione"])
    name = fields["Denominazione"]
    currency = fields["Divisa trattazione"].upper()
    a = _Amounts(fields)
    stamp = fields["Data/Ora"]
    row = base_row(
        parser=ZURICH_PARSER_VERSION,
        source_kind="pdf",
        locator=f"pagina {page_number}",
        broker=BROKER,
        instrument_key=instrument_key(name),
        name=name,
        isin="",
        type=None if summary else kind,
        missing=[],
        trade_date=_pdf_day(stamp),
        execution_time=stamp[11:19] or None,
        value_date=_pdf_day(fields["Data Valuta"]),
        broker_id=fields["Numero Eseguito"],
        quantity=float(a.quantity),
        currency=currency,
        total=float(abs(a.total)),
    )
    reference = fields["Numero Eseguito"]
    row["details"] = {
        "operazione": fields["Operazione"],
        "stato": fields.get("Stato") or None,
        "codice_titolo": fields["Codice Titolo"],
        "ordine": reference.rsplit("/", 1)[0] if "/" in reference else None,
        "cambio": float(a.fx),
        "controvalore_mercato": float(a.market),
        "ritenute": float(a.withholding),
        "rateo_netto": float(a.accrued),
        "spese": float(a.fees),
    }
    if not kind:
        row["excluded"] = f"Operazione non supportata: {fields['Operazione']}"
        return row
    if summary:
        row["excluded"] = SUMMARY_REASON
        row["order_summary"] = True
        return row
    errors = row["errors"]
    if fields["Divisa regolamento"].upper() != "EUR":
        errors.append("Regolamento in valuta diversa dall'euro: caso non supportato.")
    if currency == "EUR" and a.fx != 1:
        errors.append("Operazione in euro con cambio diverso da 1.")
    if fields.get("Commissioni valutarie") and decimal_number(
        fields["Commissioni valutarie"]
    ):
        errors.append("Commissioni valutarie: caso non supportato automaticamente.")
    if (a.total < 0) != (kind == "buy"):
        errors.append("Segno del controvalore totale non coerente con l'operazione.")
    payload = {
        "type": kind,
        "trade_date": row["trade_date"],
        "fx_rate": float(1 / a.fx) if currency != "EUR" else 1,
        "fees": float(a.fees),
        "fees_currency": "EUR",
        "tax": 0,
        "tax_source": "unknown",
        "tax_currency": "EUR",
        "accrued_interest": 0,
    }
    {"buy": _trade, "sell": _trade, "dividend": _income, "redemption": _redemption}[
        kind
    ](a, kind, currency, payload, row)
    row["payload"] = payload
    return row


def _trade(a: _Amounts, kind, currency, payload, row):
    """Acquisti e vendite: prezzo, costi e rateo dal documento.

    Sulle obbligazioni il totale comprende il rateo netto e le rettifiche
    fiscali sul disaggio, che Zurich non dettaglia: il rateo registrato è la
    differenza fra totale, controvalore e costi, come il rateo netto delle
    contabili Fineco. Il dettaglio originale resta nella riga.
    """
    percent = a.percent()
    if percent is None:
        raise PdfParseError(
            "pdf_reconciliation_failed", "Controvalore di mercato assente."
        )
    total = abs(a.total)
    factor = Decimal("0.01") if percent else Decimal(1)
    price = settled_price(a.quantity, a.price, factor, a.market)
    payload.update(quantity=float(a.quantity), price=price)
    if price != float(a.price):
        row["details"]["prezzo_eseguito"] = float(a.price)
    errors = row["errors"]
    if percent:
        settled = total - a.fees if kind == "buy" else total + a.fees
        accrued = cents(settled * a.fx - a.market)
        payload["accrued_interest"] = float(accrued)
        row["details"]["rettifica_rateo"] = float(a.accrued - accrued)
        # Sui BOT venduti il rateo netto è solo informativo: nel totale entra la
        # ritenuta restituita (negativa). Sugli altri titoli entra il rateo.
        candidates = (
            [a.accrued]
            if kind == "buy"
            else [a.accrued, -a.withholding, a.accrued - a.withholding]
        )
        if min(abs(c - accrued) for c in candidates) > a.market / 100:
            errors.append("Rateo e totale PDF troppo distanti: verifica il documento.")
        return
    tax = a.withholding if kind == "sell" else Decimal(0)
    if kind == "buy" and a.withholding:
        errors.append("Ritenuta su un acquisto: caso non supportato automaticamente.")
    if tax < 0:
        errors.append("Ritenuta negativa su una vendita: caso non supportato.")
    if a.accrued:
        errors.append("Rateo su un titolo non obbligazionario: caso non supportato.")
    sign = -1 if kind == "buy" else 1
    expected = a.eur(a.market) - sign * (a.fees + tax)
    if abs(expected - total) > TOLERANCE:
        errors.append("Totale PDF non riconciliato.")
    if kind == "sell":
        payload.update(tax=float(tax), tax_source="document")


def _income(a: _Amounts, kind, currency, payload, row):
    """Cedole, dividendi e proventi: lordo, ritenuta e costi.

    Il lordo è quantità per provento unitario oppure, sulle cedole (prezzo
    zero), rateo netto più ritenuta. L'imposta è ciò che separa lordo e netto:
    sui dividendi esteri comprende una ritenuta alla fonte che il PDF non
    elenca, e la differenza resta nel dettaglio della riga.
    """
    gross = cents(a.quantity * a.price) if a.price else a.accrued + a.withholding
    if gross <= 0:
        raise PdfParseError("pdf_value_invalid", "Importo lordo del provento assente.")
    tax = cents(gross - (a.total + a.fees) * a.fx)
    payload.update(
        amount=float(gross),
        tax=float(tax),
        tax_source="document",
        tax_currency=currency,
    )
    row["details"]["lordo"] = float(gross)
    other = tax - a.withholding
    if other:
        row["details"]["altre_ritenute"] = float(other)
    if tax < 0 or abs(other) > max(TOLERANCE, gross * Decimal("0.35")):
        row["errors"].append("Lordo, ritenute e netto PDF non riconciliati.")


def _redemption(a: _Amounts, kind, currency, payload, row):
    """Rimborso: il prezzo è in percentuale del nominale o per titolo.

    L'imposta è ciò che separa il rimborso lordo dal netto: sui titoli emessi
    sotto la pari comprende la ritenuta sullo scarto di emissione, che il PDF
    non elenca fra le ritenute (resta nel dettaglio della riga).
    """
    payload.update(
        quantity=float(a.quantity),
        price=float(a.price),
        tax_source="document",
        tax_currency=currency,
    )
    if a.price <= 0:
        row["errors"].append("Prezzo di rimborso non valido.")
        return
    for factor in (Decimal("0.01"), Decimal(1)):
        gross = cents(a.quantity * a.price * factor)
        tax = cents(gross - (a.total + a.fees) * a.fx)
        if -TOLERANCE <= tax <= gross * Decimal("0.05"):
            tax = max(tax, Decimal(0))
            payload["tax"] = float(tax)
            row["details"].update(lordo=float(gross), prezzo_percentuale=factor != 1)
            if tax - a.withholding:
                row["details"]["altre_ritenute"] = float(tax - a.withholding)
            return
    row["errors"].append("Totale del rimborso PDF non riconciliato.")


# ---------------------------------------------------------------- Excel


def zurich_columns(values) -> dict[str, int] | None:
    found = {normalized_text(v).casefold(): i for i, v in enumerate(values)}
    wanted = {h.casefold(): h for h in XLSX_HEADERS}
    if not set(wanted) <= set(found):
        return None
    return {wanted[k]: found[k] for k in wanted}


def read_xls(data: bytes) -> list[dict]:
    """Il vecchio formato binario di Excel, come lo scarica Zurich."""
    import xlrd

    book = xlrd.open_workbook(file_contents=data, on_demand=True)
    try:
        sheet = book.sheet_by_index(0)
        if sheet.nrows > MAX_ROWS + 50:
            raise ValueError("Troppi movimenti nel file")
        values = []
        for r in range(sheet.nrows):
            row = []
            for c in range(sheet.ncols):
                cell = sheet.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate_as_datetime(cell.value, book.datemode))
                elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    row.append(None)
                else:
                    row.append(cell.value)
            values.append(row)
    finally:
        book.release_resources()
    return read_rows(values)


def read_rows(values: list[list]) -> list[dict]:
    """Le righe del foglio, dall'intestazione in giù (anche da un .xlsx risalvato)."""
    columns = None
    rows = []
    for index, cells in enumerate(values, 1):
        if columns is None:
            columns = zurich_columns(["" if v is None else str(v) for v in cells])
            continue
        raw = {
            name: cells[position] if position < len(cells) else None
            for name, position in columns.items()
        }
        if not normalized_text(raw["Causale"]) and not normalized_text(raw["Titolo"]):
            continue  # righe vuote e «Scaricato il ...» in fondo
        rows.append(_xlsx_row(index, raw))
    if columns is None or not rows:
        raise ValueError("Intestazione o movimenti Zurich non trovati")
    _check_summaries(rows)
    _exclude_internal_moves(rows)
    return rows


def _causale(row) -> str:
    return normalized_text(row["details"].get("Causale")).upper()


def _exclude_internal_moves(rows: list[dict]) -> None:
    """Un carico e uno scarico dello stesso titolo, lo stesso giorno, per la
    stessa quantità (al millesimo) e lo stesso controvalore spostano i titoli
    fra due dossier: si escludono entrambi, come i giri interni Fineco."""
    loads = [r for r in rows if _causale(r) == CARICO and not r["errors"]]
    for out in (r for r in rows if _causale(r) == SCARICO and not r["errors"]):
        match = next(
            (
                r
                for r in loads
                if r["instrument_key"] == out["instrument_key"]
                and r["trade_date"] == out["trade_date"]
                and abs(Decimal(str(r["quantity"])) - Decimal(str(out["quantity"])))
                <= Decimal("0.001")
                and r["total"] == out["total"]
            ),
            None,
        )
        if match is None:
            continue
        loads.remove(match)
        for row in (match, out):
            row.update(type=None, payload={}, excluded=INTERNAL_REASON)


def _xlsx_day(value) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return datetime.strptime(str(value).strip()[:10], "%d/%m/%Y").date().isoformat()


def _xlsx_number(value) -> Decimal:
    if isinstance(value, float):
        # Le celle numeriche hanno al più sei decimali: evita i residui binari.
        return Decimal(repr(value)).quantize(Decimal("0.000001")).normalize()
    return decimal_number(value)


def _xlsx_row(index, raw) -> dict:
    name = normalized_text(raw["Titolo"])
    causale = normalized_text(raw["Causale"])
    row = base_row(
        parser=ZURICH_PARSER_VERSION,
        source_kind="xlsx",
        locator=f"riga {index}",
        broker=BROKER,
        instrument_key=instrument_key(name),
        name=name,
        isin="",
        # La divisa dell'Excel è quella di regolamento, anche per i titoli in
        # dollari: la valuta del titolo resta da confermare con la scheda.
        currency=None,
        missing=[],
        details={
            k: v.isoformat() if isinstance(v, (date, datetime)) else v
            for k, v in raw.items()
        },
    )
    try:
        if any(isinstance(v, str) and v.startswith("=") for v in raw.values()):
            raise ValueError("Formule non ammesse nei movimenti")
        kind, summary = operation_kind(causale)
        quantity = _xlsx_number(raw["Quantità"])
        price = _xlsx_number(raw["Prezzo"])
        total = _xlsx_number(raw["Controvalore"])
        if quantity <= 0 or price < 0:
            raise ValueError("Quantità o prezzo non validi")
        row.update(
            type=None if summary else kind,
            trade_date=_xlsx_day(raw["Data operazione"]),
            value_date=_xlsx_day(raw["Data valuta"]),
            quantity=float(quantity),
            total=float(abs(total)),
        )
        row["summary_of"] = kind if summary else None
        row["signed_total"] = str(total)
        if causale.upper() in (CARICO, SCARICO):
            _load_or_unload(row, causale.upper(), quantity, price, total)
            return row
        if not kind:
            row["excluded"] = f"Operazione non supportata: {causale}"
            return row
        if (total < 0) != (kind == "buy"):
            raise ValueError("Segno del controvalore non coerente con la causale")
        payload = {
            "type": kind,
            "trade_date": row["trade_date"],
            "fx_rate": 1,
            "fees_currency": "EUR",
            "tax_currency": "EUR",
        }
        if kind != "dividend":
            payload["quantity"] = float(quantity)
            if price:
                payload["price"] = float(price)
        elif price:
            # Dividendi e proventi riportano il provento unitario lordo.
            payload["amount"] = float(cents(quantity * price))
        row["payload"] = payload
    except (ValueError, TypeError, ArithmeticError) as exc:
        row["errors"].append(str(exc))
    return row


def _load_or_unload(row, causale, quantity, price, total) -> None:
    """Carico e scarico: sottoscrizione, rimborso o trasferimento.

    Con un regolamento, il prezzo registrato è controvalore diviso quantità: le
    quote dei fondi hanno tre decimali e il valore della quota per quantità non
    ritrova l'importo addebitato (61,694 × 64,82 = 3.999,01 per 4.000,00). Il
    valore della quota resta nei dettagli. Senza regolamento, un carico è un
    trasferimento in entrata al prezzo dell'Excel, da verificare come costo.
    """
    payload = {
        "trade_date": row["trade_date"],
        "quantity": float(quantity),
        "fx_rate": 1,
        "fees_currency": "EUR",
        "tax_currency": "EUR",
    }
    if abs(total) < NO_SETTLEMENT:
        if causale == SCARICO:
            row["excluded"] = UNSETTLED_OUT_REASON
            return
        row["type"] = payload["type"] = "transfer_in"
        if price:
            payload["price"] = float(price)
        row["payload"] = payload
        return
    kind = "buy" if causale == CARICO else "sell"
    if (total < 0) != (kind == "buy"):
        row["errors"].append("Segno del controvalore non coerente con la causale")
        return
    row["type"] = payload["type"] = kind
    payload["price"] = float(abs(total) / quantity)
    row["payload"] = payload


def _check_summaries(rows: list[dict]) -> None:
    """Un riepilogo multieseguito è escluso solo se gli eseguiti che lo seguono
    ne danno esattamente quantità e totale; altrimenti resta da verificare."""
    for i, row in enumerate(rows):
        kind = row.pop("summary_of", None)
        signed = row.pop("signed_total", None)
        if not kind or row["errors"]:
            continue
        quantity, total = Decimal(0), Decimal(0)
        target = (_xlsx_number(row["quantity"]), Decimal(signed))
        matched = False
        for child in rows[i + 1 :]:
            if (
                child.get("summary_of")
                or child["errors"]
                or child.get("type") != kind
                or child.get("trade_date") != row["trade_date"]
                or child["instrument_key"] != row["instrument_key"]
            ):
                break
            quantity += _xlsx_number(child["quantity"])
            total += Decimal(child["signed_total"])
            if (quantity, total) == target:
                matched = True
                break
        if matched:
            row["excluded"] = SUMMARY_REASON
            row["order_summary"] = True
        else:
            row["errors"].append(
                "Riepilogo multieseguito senza i suoi eseguiti nel file: verifica le righe."
            )
    for row in rows:
        row.pop("summary_of", None)
        row.pop("signed_total", None)


def read_zurich_xlsx(data: bytes) -> list[dict] | None:
    """Uno storico Zurich risalvato in .xlsx; None se il foglio non è Zurich."""
    from openpyxl import load_workbook

    book = load_workbook(BytesIO(data), read_only=True, data_only=True)
    try:
        sheet = book.worksheets[0]
        values = []
        for index, cells in enumerate(sheet.iter_rows(values_only=True), 1):
            if index > MAX_ROWS + 50:
                raise ValueError("Troppi movimenti nel file")
            values.append(list(cells))
    finally:
        book.close()
    if not any(
        zurich_columns(["" if v is None else str(v) for v in row])
        for row in values[:20]
    ):
        return None
    return read_rows(values)
