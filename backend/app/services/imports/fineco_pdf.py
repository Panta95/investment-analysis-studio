"""Contabili Fineco in PDF, lette per etichetta.

Ogni valore si prende accanto alla sua etichetta («Controvalore lordo:»,
«Quantità:»…), sulla stessa riga e prima dell'etichetta successiva. Così il
lettore non dipende dalla spaziatura delle righe né dal loro ordine: una
variante della contabile con una riga in più o in meno si legge uguale, e un
campo che manca diventa «manca il campo X» invece di un valore preso dalla
riga accanto.

Le contabili sono di due famiglie. Compravendite (e giri interni) hanno
«Operazione» a sinistra e costi, rateo e totale a destra; cedole, dividendi,
proventi e rimborsi hanno «Tipo operazione:» e lordo, ritenuta, netto e ricavo
netto. Il tipo si legge accanto all'etichetta: un tipo sconosciuto è
un'operazione non supportata, non una pagina illeggibile.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

from app.services.imports.parsers import (
    CURRENCY_SHAPE,
    CURRENCY_SUFFIX,
    ISIN_SHAPE,
    PdfParseError,
    base_row,
    day,
    decimal_number,
    in_foreign_currency,
    in_settlement_currency,
    number,
)

Cell = tuple[float, float, str]

#: Le etichette di ogni campo, normalizzate (minuscole, senza i due punti).
LABELS: dict[str, tuple[str, ...]] = {
    "operation": ("operazione", "tipo operazione"),
    "name": ("descrizione titolo",),
    "isin": ("isin",),
    "broker_order": ("riferimento ordine",),
    "broker_id": ("trans id",),
    "executed": ("data/ora esecuzione",),
    # Il rimborso di un certificato ha solo «Data Rimborso», senza i due punti.
    "value_date": ("valuta regolamento", "data rimborso"),
    "market": ("mercato",),
    "quantity": ("quantità", "quantità / val. nominale"),
    "price": ("prezzo eseguito",),
    "currency": ("divisa",),
    "fx": ("cambio applicato",),
    "unit": ("importo unitario", "prezzo di rimborso"),
    "gross_accrued": ("rateo lordo",),
    "accrued_tax": ("ritenuta rateo",),
    "discount": ("disaggio di emissione",),
    "discount_tax": ("ritenuta disaggio",),
    "index_ratio": ("coefficiente di indicizzazione",),
    "stamp": ("bolli",),
    "commissions": ("commissioni",),
    "expenses": ("spese",),
    "costs": ("totale commissioni e spese",),
    "total": ("totale",),
    "gross": ("controvalore lordo",),
    "tax": ("importo ritenuta",),
    "net": ("controvalore netto",),
    "fx_commissions": ("commissioni valutarie",),
    "proceeds": ("ricavo netto",),
}

#: Il tipo di operazione, dal testo accanto all'etichetta. «PROVENTI SU
#: CERTIFIC…» arriva troncato nel PDF: conta l'inizio.
OPERATIONS = {
    "ACQUISTO TITOLI": "buy",
    "VENDITA TITOLI": "sell",
    "STACCO CEDOLE": "dividend",
    "STACCO DIVIDENDI": "dividend",
    "CEDOLE": "dividend",
    "DIVIDENDI": "dividend",
    "SCARICO RIMBORSO": "redemption",
    "RIMBORSO CERTIFICATI": "redemption",
}
INCOME_PREFIXES = ("PROVENTI SU CERTIFIC",)
#: Titoli spostati fra due dossier dello stesso cliente: niente compravendita,
#: niente liquidità. Si escludono, e il portafoglio può chiedere di ignorarli.
INTERNAL_TRANSFERS = {
    "CARICO GIRO INTERNO DEPOSITI": "carico",
    "SCARICO GIRO INTERNO DEPOSITI": "scarico",
}

#: Un valore comincia almeno così a destra dell'inizio della sua etichetta: la
#: colonna dei valori è a 90-100 punti, e una scritta sovrapposta all'etichetta
#: («Valuta Dividendo» sopra «Valuta regolamento:») non è un valore.
_VALUE_GAP = 40
#: Stessa riga: etichetta e valore differiscono di meno di un punto.
_SAME_LINE = 3
#: Due valori più vicini di così sono lo stesso campo scritto due volte.
_TWIN = 20


def _normalized(text: str) -> str:
    text = " ".join(text.replace("™", "'").replace("’", "'").split())
    return text.rstrip(":").strip().casefold()


class _Page:
    """Le celle di una pagina, con le etichette riconosciute."""

    def __init__(self, cells: list[Cell], labels: dict[str, tuple[str, ...]] = LABELS):
        self.cells = cells
        self.names = labels
        field_of = {label: field for field, names in labels.items() for label in names}
        self.labels: dict[str, list[Cell]] = {}
        self.label_cells = set()
        for cell in cells:
            field = field_of.get(_normalized(cell[2]))
            if field:
                self.labels.setdefault(field, []).append(cell)
                self.label_cells.add(cell)

    def has(self, field: str) -> bool:
        return field in self.labels

    def text(self, field: str, required: bool = True) -> str | None:
        found = sorted(self.labels.get(field, []), key=lambda c: c[0])
        # La stessa etichetta riscritta sopra sé stessa («Valuta Regolamento»
        # sovrapposta a «Valuta regolamento:») è una sola.
        if len(found) > 1 and all(
            abs(c[1] - found[0][1]) < _SAME_LINE and c[0] - found[0][0] < _VALUE_GAP
            for c in found
        ):
            found = found[:1]
        if len(found) > 1:
            raise PdfParseError(
                "pdf_cell_ambiguous", f"Etichetta «{self.names[field][0]}» ripetuta."
            )
        if not found:
            if required:
                raise PdfParseError(
                    "pdf_cell_missing",
                    f"Campo «{self.names[field][0]}» assente nel PDF.",
                )
            return None
        x, y, _ = found[0]
        line = [c for c in self.cells if abs(c[1] - y) < _SAME_LINE]
        stop = min(
            (c[0] for c in line if c in self.label_cells and c[0] > x + _VALUE_GAP),
            default=1e9,
        )
        values = sorted(
            (c for c in line if x + _VALUE_GAP < c[0] < stop),
            key=lambda c: c[0],
        )
        if not values:
            if required:
                raise PdfParseError(
                    "pdf_cell_missing", f"Valore di «{self.names[field][0]}» assente."
                )
            return None
        if len(values) > 1 and values[1][0] - values[0][0] < _TWIN:
            raise PdfParseError(
                "pdf_cell_ambiguous", f"Valore di «{self.names[field][0]}» ambiguo."
            )
        return values[0][2]

    def number(self, field: str) -> float:
        return number(self.text(field))

    def money_units(self, fields) -> set[str]:
        units = set()
        for field in fields:
            value = self.text(field, required=False) or ""
            match = CURRENCY_SUFFIX.search(value)
            if match:
                units.add(match.group(1))
        return units


TRADE_MONEY = (
    "gross_accrued",
    "discount",
    "discount_tax",
    "stamp",
    "commissions",
    "expenses",
    "costs",
    "total",
)
INCOME_MONEY = (
    "gross",
    "tax",
    "net",
    "expenses",
    "commissions",
    "fx_commissions",
    "proceeds",
    "unit",
)


def operation_labels(cells: list[Cell]) -> int:
    """Quante operazioni ha la pagina: per la diagnostica."""
    fund = _Page(cells, FUND_LABELS)
    if _is_fund(fund):
        return len(fund.labels["operation"])
    return len(_Page(cells).labels.get("operation", []))


def parse_pdf_cells(cells: list[Cell], page_number: int) -> dict:
    fund = _Page(cells, FUND_LABELS)
    if _is_fund(fund):
        return parse_fund_page(fund, page_number)
    page = _Page(cells)
    operations = page.labels.get("operation", [])
    if len(operations) != 1:
        code = (
            "pdf_anchor_multiple"
            if operations
            else "pdf_model_unknown"
            if cells
            else "pdf_text_absent"
        )
        raise PdfParseError(
            code,
            {
                "pdf_anchor_multiple": "Più operazioni nella pagina: riconoscimento ambiguo.",
                "pdf_model_unknown": "Testo estratto, ma modello PDF non riconosciuto.",
                "pdf_text_absent": "Nessun testo utilizzabile nel PDF (OCR non previsto).",
            }[code],
        )
    label = " ".join(page.text("operation").split()).upper()
    isin = page.text("isin", required=False) or ""
    if not ISIN_SHAPE.fullmatch(isin):
        raise PdfParseError(
            "pdf_isin_missing" if not isin else "pdf_isin_ambiguous",
            "ISIN del PDF assente o non valido",
        )
    kind = OPERATIONS.get(label) or (
        "dividend" if label.startswith(INCOME_PREFIXES) else None
    )
    row = base_row(
        source_kind="pdf",
        locator=f"pagina {page_number}",
        isin=isin,
        name=page.text("name", required=False) or isin,
        type=kind,
        missing=[],
    )
    transfer = INTERNAL_TRANSFERS.get(label)
    if transfer:
        return _internal_transfer(page, row, transfer)
    if kind is None:
        row["excluded"] = f"Operazione non supportata: {label.capitalize()}"
        return row
    p = {
        "type": kind,
        "fees_currency": "EUR",
        "tax_currency": "EUR",
        "fx_rate": 1,
        "tax": 0,
        "tax_source": "unknown",
        "accrued_interest": 0,
    }
    money = (
        _trade(page, row, p) if kind in ("buy", "sell") else _income(page, row, p, kind)
    )
    if page.money_units(money) - {row["currency"]}:
        row["errors"].append(
            "Importi in valute diverse nella contabile: caso non supportato"
            " automaticamente."
        )
    # L'etichetta c'è sempre. Senza cambio il valore è "-" in euro; in valuta
    # manca, o è "-", quando l'importo resta sulla sezione in valuta del conto.
    fx_text = page.text("fx", required=row["currency"] == "EUR" or not page.has("fx"))
    unconverted = fx_text in (None, "-")
    p["trade_date"] = row["trade_date"]
    row["payload"] = p
    if row["currency"] == "EUR":
        if not unconverted and number(fx_text) != 1:
            row["errors"].append("Operazione in euro con cambio diverso da 1.")
    elif not CURRENCY_SHAPE.fullmatch(row["currency"] or ""):
        row["errors"].append("Valuta o cambio della contabile non leggibili.")
    elif unconverted:
        in_settlement_currency(row, p)
    elif number(fx_text) <= 0:
        row["errors"].append("Valuta o cambio della contabile non leggibili.")
    else:
        in_foreign_currency(row, p, number(fx_text))
    return row


def _trade(page: _Page, row: dict, p: dict) -> tuple[str, ...]:
    execution = page.text("executed")
    row.update(
        trade_date=day(execution),
        execution_time=execution[11:],
        value_date=day(page.text("value_date")),
        broker_order=page.text("broker_order"),
        broker_id=page.text("broker_id"),
        quantity=page.number("quantity"),
        currency=page.text("currency"),
        total=page.number("total"),
    )
    gross_accrued = page.number("gross_accrued")
    withholding = page.number("accrued_tax")
    discount_tax = page.number("discount_tax")
    commissions, expenses = page.number("commissions"), page.number("expenses")
    costs, stamp = page.number("costs"), page.number("stamp")
    p.update(
        quantity=row["quantity"],
        price=page.number("price"),
        fees=costs + stamp,
        accrued_interest=round(gross_accrued - withholding - discount_tax, 8),
    )
    row["details"] = {
        "rateo_lordo": gross_accrued,
        "ritenuta_rateo": withholding,
        "disaggio_emissione": page.number("discount"),
        "ritenuta_disaggio": discount_tax,
        "coefficiente_indicizzazione": page.number("index_ratio"),
        "commissioni": commissions,
        "spese": expenses,
        "bolli": stamp,
        "mercato": page.text("market"),
    }
    if page.number("index_ratio") != 1:
        row["errors"].append("Titolo indicizzato: caso non supportato automaticamente.")
    if abs(commissions + expenses - costs) > 0.01:
        row["errors"].append("Commissioni e spese PDF non riconciliate.")
    return TRADE_MONEY


def _income(page: _Page, row: dict, p: dict, kind: str) -> tuple[str, ...]:
    """Cedole, dividendi, proventi e rimborsi: lordo, ritenuta e ricavo netto."""
    date = day(page.text("value_date"))
    row.update(
        trade_date=date,
        value_date=date,
        quantity=page.number("quantity"),
        currency=page.text("currency"),
        total=page.number("proceeds"),
    )
    fees = (
        page.number("expenses")
        + page.number("commissions")
        + page.number("fx_commissions")
    )
    p.update(tax=page.number("tax"), tax_source="document", fees=fees)
    gross, net = page.number("gross"), page.number("net")
    unit = decimal_number(page.text("unit"))
    row["details"] = {
        "lordo": gross,
        "ritenuta": p["tax"],
        "netto": net,
        "importo_unitario": float(unit),
    }
    if kind == "dividend":
        p["amount"] = gross
    else:
        p.update(quantity=row["quantity"], price=float(unit))
    if abs(gross - p["tax"] - net) > 0.01:
        row["errors"].append("Lordo e netto PDF non riconciliati.")
    if abs(net - fees - row["total"]) > 0.01:
        row["errors"].append("Netto, costi e ricavo netto PDF non riconciliati.")
    # L'importo unitario è per titolo, o in percentuale del nominale (cedole).
    quantity = Decimal(str(row["quantity"]))
    tolerance = Decimal("0.01") + quantity * Decimal("0.000005")
    if not any(
        abs(quantity * unit * factor - Decimal(str(gross))) <= tolerance
        for factor in (Decimal(1), Decimal("0.01"))
    ):
        row["errors"].append("Quantità, importo unitario e lordo PDF non riconciliati.")
    return INCOME_MONEY


def _internal_transfer(page: _Page, row: dict, direction: str) -> dict:
    """Un giro interno fra depositi: si legge per mostrarlo, non si registra."""
    executed = page.text("executed", required=False)
    quantity = page.text("quantity", required=False)
    row.update(
        trade_date=day(executed) if executed else None,
        quantity=number(quantity) if quantity else None,
        currency=page.text("currency", required=False) or "",
        internal_transfer=direction,
        excluded=(
            f"Giro interno fra depositi ({direction}): titoli spostati fra due dossier,"
            " senza compravendita né liquidità."
        ),
    )
    return row


# ------------------------------------------------------------ fondi


#: Le contabili dei fondi (sottoscrizioni, rimborsi, giri fra dossier,
#: proventi) sono un modello a sé: «Tipo di ordine» invece di «Operazione»,
#: quote e NAV invece di quantità e prezzo, e nei rimborsi la fiscalità del
#: fondo (ritenuta, minusvalenze, LIE). Etichette e valori sono su due colonne,
#: lette con lo stesso metodo delle compravendite.
FUND_LABELS: dict[str, tuple[str, ...]] = {
    "operation": ("tipo di ordine",),
    "name": ("denominazione fondo e classe",),
    "isin": ("codice isin",),
    "currency": ("divisa del fondo",),
    "broker_order": ("n. rif. ordine",),
    "status": ("stato ordine",),
    "executed": ("data/ora esecuzione",),
    "nav_date": ("data nav",),
    "price": ("prezzo eseguito per quota",),
    "quantity_in": ("n. quote acquisite",),
    "quantity_out": ("n. quote disinvestite",),
    "quantity_moved": ("n. quote scaricate",),
    "invested": ("ammontare investito",),
    "gross": ("importo rimborsato lordo",),
    "net": ("importo rimborsato netto",),
    "entry_fees": ("commissioni di ingresso",),
    "exit_fees": ("commissioni di uscita",),
    "bank_fees": ("commissioni banca corrispondente",),
    "fund_expenses": ("spese (per sgr)",),
    "tax": ("ritenuta fiscale",),
    "losses": ("minusvalenze",),
    "taxable_share": ("lie",),
    "fiscal_fx": ("cambio fiscale",),
}

#: Le varianti di sottoscrizione e di rimborso (piano di accumulo, decumulo)
#: muovono quote e liquidità allo stesso modo. Un rimborso di quote è una
#: vendita: «redemption» resta il rimborso a scadenza di un titolo.
FUND_OPERATIONS = {
    "SOTTOSCRIZIONE": "buy",
    "SOTTOSCRIZIONE DECUMULO": "buy",
    "SOTTOSC. INIZIALE PAC": "buy",
    "SOTTOSC. SUCCESSIVA PAC": "buy",
    "RIMBORSO": "sell",
    "RIMBORSO DECUMULO": "sell",
    "ACCR. DIVIDENDI/PROVENTI": "dividend",
}
#: Quote spostate fra due dossier dello stesso cliente, come i giri dei titoli.
FUND_TRANSFERS = {
    "CAR./GIRO TRA DEPOSITI": "carico",
    "SCAR./GIRO TRA DEPOSITI": "scarico",
}
_CENT = Decimal("0.01")


def _is_fund(page: _Page) -> bool:
    """Una contabile di fondo: anche le compravendite hanno «Tipo di ordine»,
    ma solo i fondi hanno denominazione del fondo e data del NAV."""
    return all(page.has(field) for field in ("operation", "name", "nav_date"))


def _fund_money(page: _Page, field: str) -> Decimal:
    """Un importo del fondo: «9,00 EUR», «0,00EUR» o «0,00» senza valuta."""
    text = page.text(field, required=False)
    if text is None:
        return Decimal(0)
    return decimal_number(re.sub(r"\s*[A-Z]{3}$", "", text.strip()))


def _taxable_share(page: _Page) -> Decimal | None:
    """Il LIE, la quota imponibile del provento: «97.512 %», col punto decimale."""
    text = page.text("taxable_share", required=False)
    if text is None:
        return None
    match = re.fullmatch(r"(\d{1,3}(?:\.\d+)?)\s*%", text.strip())
    if not match or not 0 <= Decimal(match.group(1)) <= 100:
        raise PdfParseError("pdf_cell_invalid", f"LIE non leggibile: «{text}».")
    return Decimal(match.group(1))


def parse_fund_page(page: _Page, page_number: int) -> dict:
    """Una contabile di fondo: sottoscrizione, rimborso, provento o giro."""
    if len(page.labels["operation"]) != 1:
        raise PdfParseError(
            "pdf_anchor_multiple",
            "Più operazioni nella pagina: riconoscimento ambiguo.",
        )
    label = " ".join(page.text("operation").split()).upper()
    isin = page.text("isin", required=False) or ""
    if not ISIN_SHAPE.fullmatch(isin):
        raise PdfParseError(
            "pdf_isin_missing" if not isin else "pdf_isin_ambiguous",
            "ISIN del PDF assente o non valido",
        )
    kind = FUND_OPERATIONS.get(label)
    executed = page.text("executed")
    row = base_row(
        source_kind="pdf",
        locator=f"pagina {page_number}",
        isin=isin,
        name=page.text("name", required=False) or isin,
        type=kind,
        missing=[],
        currency=page.text("currency"),
        broker_order=page.text("broker_order"),
        # Ogni ordine di un fondo ha un solo eseguito: il riferimento dell'ordine
        # lo identifica, anche quando la stessa contabile torna in un altro file.
        broker_id=page.text("broker_order"),
        execution_time=executed[11:],
        value_date=day(executed),
    )
    transfer = FUND_TRANSFERS.get(label)
    if transfer:
        quantity = page.text(
            "quantity_in" if transfer == "carico" else "quantity_moved",
            required=False,
        )
        row.update(
            trade_date=day(executed),
            quantity=number(quantity) if quantity else None,
            internal_transfer=transfer,
            excluded=(
                f"Giro interno fra depositi ({transfer}): quote spostate fra due"
                " dossier, senza compravendita né liquidità."
            ),
        )
        return row
    if kind is None:
        row.update(
            trade_date=day(executed),
            excluded=f"Operazione non supportata: {label.capitalize()}",
        )
        return row
    status = " ".join((page.text("status", required=False) or "").split())
    if kind != "dividend" and status.upper() != "ESEGUITO":
        row.update(
            trade_date=day(executed),
            excluded=f"Ordine non eseguito: {status or 'stato assente'}",
        )
        return row
    p = {
        "type": kind,
        "fees_currency": "EUR",
        "tax_currency": "EUR",
        "fx_rate": 1,
        "tax": 0,
        "tax_source": "unknown",
        "accrued_interest": 0,
    }
    if kind == "buy":
        _fund_subscription(page, row, p)
    elif kind == "sell":
        _fund_redemption(page, row, p)
    else:
        _fund_income(page, row, p)
    if row["currency"] != "EUR" or _fund_money(page, "fiscal_fx") != 1:
        row["errors"].append("Fondo in valuta: caso non supportato automaticamente.")
    p["trade_date"] = row["trade_date"]
    row["payload"] = p
    return row


def _fund_fees(page: _Page, *fields: str) -> Decimal:
    return sum((_fund_money(page, field) for field in fields), Decimal(0))


def _settled(quantity: Decimal, price: Decimal, gross: Decimal) -> float:
    from app.services.imports.zurich import settled_price

    return settled_price(quantity, price, "1", gross)


def _fund_subscription(page: _Page, row: dict, p: dict) -> None:
    """Le quote al NAV, più commissioni e spese addebitate a parte.

    Il conto paga quote per NAV più i costi, non l'«ammontare investito»: le
    quote si arrotondano e la differenza resta fra le due cifre. La data
    dell'operazione è la data del NAV, quella del prezzo.
    """
    quantity = decimal_number(page.text("quantity_in"))
    price = decimal_number(page.text("price"))
    fees = _fund_fees(page, "entry_fees", "bank_fees", "fund_expenses")
    gross = (quantity * price).quantize(_CENT, rounding=ROUND_HALF_UP)
    row.update(
        trade_date=day(page.text("nav_date")),
        quantity=float(quantity),
        total=float(gross + fees),
    )
    p.update(
        quantity=float(quantity),
        price=_settled(quantity, price, gross),
        fees=float(fees),
    )
    invested = _fund_money(page, "invested")
    row["details"] = {
        "data_nav": row["trade_date"],
        "ammontare_investito": float(invested),
        "commissioni_ingresso": float(_fund_money(page, "entry_fees")),
        "commissioni_banca": float(_fund_money(page, "bank_fees")),
        "spese_sgr": float(_fund_money(page, "fund_expenses")),
    }
    # Le quote sono arrotondate: al più un centesimo di quota di scarto.
    if quantity <= 0 or price <= 0 or abs(gross - invested) > price / 100 + _CENT:
        row["errors"].append(
            "Quote, prezzo e ammontare investito PDF non riconciliati."
        )


def _fund_redemption(page: _Page, row: dict, p: dict) -> None:
    """Il lordo meno costi e ritenuta; LIE e minusvalenze della banca restano
    sull'operazione, per lo zainetto."""
    quantity = decimal_number(page.text("quantity_out"))
    price = decimal_number(page.text("price"))
    gross = _fund_money(page, "gross")
    net = _fund_money(page, "net")
    tax = _fund_money(page, "tax")
    fees = _fund_fees(page, "exit_fees", "bank_fees", "fund_expenses")
    losses = _fund_money(page, "losses")
    share = _taxable_share(page)
    row.update(
        trade_date=day(page.text("nav_date")),
        quantity=float(quantity),
        total=float(net),
    )
    p.update(
        quantity=float(quantity),
        price=_settled(quantity, price, gross),
        fees=float(fees),
        tax=float(tax),
        tax_source="document",
        generated_loss=float(losses),
    )
    if share is not None:
        p["taxable_share"] = float(share)
    row["details"] = {
        "data_nav": row["trade_date"],
        "lordo": float(gross),
        "ritenuta": float(tax),
        "netto": float(net),
        "minusvalenze": float(losses),
        "lie": float(share) if share is not None else None,
        "prezzo_quota": float(price),
    }
    if share is None:
        row["errors"].append("LIE assente nella contabile di rimborso.")
    # La banca arrotonda quote per NAV per eccesso: un paio di centesimi.
    if quantity <= 0 or abs(quantity * price - gross) > 2 * _CENT:
        row["errors"].append("Quote, prezzo e lordo PDF non riconciliati.")
    if abs(gross - fees - tax - net) > _CENT:
        row["errors"].append("Lordo, costi, ritenuta e netto PDF non riconciliati.")


def _fund_income(page: _Page, row: dict, p: dict) -> None:
    """Il provento di un fondo a distribuzione, alla data dell'accredito."""
    gross = _fund_money(page, "gross")
    net = _fund_money(page, "net")
    tax = _fund_money(page, "tax")
    fees = _fund_fees(page, "exit_fees", "bank_fees", "fund_expenses")
    share = _taxable_share(page)
    row.update(trade_date=row["value_date"], quantity=None, total=float(net))
    p.update(
        amount=float(gross), tax=float(tax), tax_source="document", fees=float(fees)
    )
    if share is not None:
        p["taxable_share"] = float(share)
    row["details"] = {
        "data_nav": day(page.text("nav_date")),
        "lordo": float(gross),
        "ritenuta": float(tax),
        "netto": float(net),
        "lie": float(share) if share is not None else None,
    }
    if gross <= 0 or abs(gross - fees - tax - net) > _CENT:
        row["errors"].append("Lordo, costi, ritenuta e netto PDF non riconciliati.")
