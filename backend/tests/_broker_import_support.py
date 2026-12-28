"""Supporto dei test sulle importazioni dal broker.

Documenti sintetici (nessun nome, numero dossier o identificativo personale) e
`BrokerImportFixture`, la base HTTP con conto, portafoglio e scheda pronti.
"""

import base64
import os
from io import BytesIO
from unittest.mock import patch

from openpyxl import Workbook
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
)

from _api_support import ApiTestCase, HistoryApi
from app.db.instrument_cards import insert_instrument_card
from app.services.imports.parsers import HEADERS

ISIN = "IE0002Y8CX98"
BOND_ISIN = "IT0005514473"


FUND_HEADERS = HEADERS[:-1] + [
    "Commissioni Fondi Sw/Ingr/Uscita",
    "Commissioni Fondi Banca Corrispondente",
    "Spese Fondi Sgr",
    "Commissioni amministrato",
]


def xlsx(rows, headers=None):
    book = Workbook()
    sheet = book.active
    sheet.title = "Movimenti Dossier Titoli"
    sheet.append(["Dossier n.: ANONIMO"])
    sheet.append(HEADERS if headers is None else headers)
    for row in rows:
        sheet.append(row)
    result = BytesIO()
    book.save(result)
    return result.getvalue()


def trade_row(
    kind="A",
    isin=ISIN,
    quantity="53,00",
    total="1.490,13",
    fees="2,95",
    date="07/05/2025",
):
    return [
        date,
        "09/05/2025" if date == "07/05/2025" else date,
        "Compravendita titoli",
        "Strumento anonimo",
        isin,
        kind,
        quantity,
        "EUR",
        "28,11566",
        "1,00000",
        total,
        fees,
    ]


# Le etichette delle contabili Fineco vere, alla loro distanza dal tipo di
# operazione: il lettore prende ogni valore accanto alla sua etichetta.
TRADE_LEFT_LABELS = (
    "Riferimento ordine:",
    "Trans ID:",
    "Data/ora ricevimento dell'ordine:",
    "Data/ora esecuzione:",
    "Valuta regolamento:",
    "Tipo di ordine:",
    "Mercato:",
    "Quantità:",
    "Prezzo eseguito:",
    "Divisa:",
)
# Il vecchio modello ha una riga senza etichetta sotto il cambio (None).
TRADE_RIGHT_LABELS = (
    "Cambio applicato:",
    None,
    "Rateo lordo:",
    "Ritenuta rateo:",
    "Disaggio di emissione:",
    "Ritenuta disaggio:",
    "Coefficiente di indicizzazione:",
    "Bolli:",
    "Commissioni:",
    "Spese:",
    "Totale Commissioni e Spese:",
    "Totale:",
)
INCOME_LEFT_LABELS = (
    "Valuta regolamento:",
    "Quantità / Val. nominale:",
    "N. cedola:",
    "Divisa:",
    "Cambio applicato:",
    "Importo unitario:",
)
INCOME_RIGHT_LABELS = (
    "Controvalore lordo:",
    "Importo ritenuta:",
    "Controvalore netto:",
    "Spese:",
    "Commissioni:",
    "Commissioni valutarie:",
    "Ricavo netto:",
)


def fineco_labels(kind, x=190, y=320):
    """Le etichette di una contabile, con il tipo di operazione alla riga y."""
    trade = kind in ("buy", "sell")
    labels = [
        (85.04, y - 40, "Descrizione titolo:"),
        (85.04, y - 30, "Simbolo:"),
        (85.04, y - 20, "Isin:"),
        (85.04, y, "Operazione" if trade else "Tipo operazione:"),
    ]
    left = TRADE_LEFT_LABELS if trade else INCOME_LEFT_LABELS
    right = TRADE_RIGHT_LABELS if trade else INCOME_RIGHT_LABELS
    labels += [(85.04, y + 10 * (i + 1), t) for i, t in enumerate(left)]
    labels += [(x + 152, y + 10 * i, t) for i, t in enumerate(right) if t]
    return labels


def cells(kind="buy", bond=False):
    label = {
        "buy": "ACQUISTO TITOLI",
        "sell": "VENDITA TITOLI",
        "dividend": "STACCO CEDOLE",
        "redemption": "SCARICO RIMBORSO",
    }[kind]
    x, y = 190, 320
    data = [
        (x, y - 40, "Strumento anonimo"),
        (x, y - 30, "TEST"),
        (x, y - 20, BOND_ISIN if bond else ISIN),
        (x, y, label),
    ]
    if kind in ("buy", "sell"):
        left = [
            "ORDER-ANONIMO",
            "TRANS-ANONIMO",
            "07/05/2025 11:00:07",
            "07/05/2025 11:00:07",
            "09/05/2025",
            "Prezzo di mercato",
            "MOT/EUROMOT" if bond else "EURONEXT MILAN",
            "2000,000" if bond else "23,000" if kind == "sell" else "53,000",
            "100,99500" if bond else "99,64000" if kind == "sell" else "28,06000",
            "EUR",
        ]
        right = [
            "1,00000",
            "0,00000",
            "15,08 EUR" if bond else "0,00 EUR",
            "1,89 EUR" if bond else "0,00 EUR",
            "1,52000 EUR" if bond else "0,00000 EUR",
            "0,19 EUR" if bond else "0,00 EUR",
            "1,00000",
            "0,00 EUR",
            "4,35 EUR" if kind == "sell" else "2,95 EUR",
            "0,00 EUR",
            "4,35 EUR" if kind == "sell" else "2,95 EUR",
            "2035,85 EUR"
            if bond
            else "2287,37 EUR"
            if kind == "sell"
            else "1490,13 EUR",
        ]
        data += [(x, y + 10 * (i + 1), t) for i, t in enumerate(left)]
    else:
        left = [
            (10, "15/07/2025"),
            (20, "2000,000"),
            (30, "006"),
            (40, "EUR"),
            (50, "1,00000"),
            (60, "1,75000 EUR" if kind == "dividend" else "100,000 EUR"),
        ]
        data += [(x, y + offset, t) for offset, t in left]
        right = (
            [
                "35,00 EUR",
                "4,37 EUR",
                "30,63 EUR",
                "0,00 EUR",
                "0,00 EUR",
                "0,00 EUR",
                "30,63 EUR",
            ]
            if kind == "dividend"
            else [
                "2000,00 EUR",
                "0,25 EUR",
                "1999,75 EUR",
                "0,00 EUR",
                "0,00 EUR",
                "0,00 EUR",
                "1999,75 EUR",
            ]
        )
    return (
        data
        + [(443, y + 10 * i, t) for i, t in enumerate(right)]
        + fineco_labels(kind, x, y)
    )


def compact_trade_cells(kind="buy", bond=False):
    """Variante Fineco senza la riga intermedia sotto il cambio: valori ed
    etichette della colonna destra salgono di una riga."""
    return [
        (x, y - 10 if x in (443, 342) and y >= 340 else y, text)
        for x, y, text in cells(kind, bond)
        if not (x == 443 and y == 330)
    ]


def partial_cells(
    reference="TRANS-SECONDO", order="ORDER-ANONIMO", date="07/05/2025", time="12:30:00"
):
    """Second fill of 47 units at 28.10, plus its own EUR 2.95 fee."""
    replacements = {
        (190, 330): order,
        (190, 340): reference,
        (190, 360): f"{date} {time}",
        (190, 400): "47,000",
        (190, 410): "28,10000",
        (443, 430): "1323,65 EUR",
    }
    return [(x, y, replacements.get((x, y), t)) for x, y, t in cells()]


def pdf(data):
    writer = PdfWriter()
    page = writer.add_blank_page(width=600, height=567)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {NameObject("/F1"): writer._add_object(font)}
            )
        }
    )
    stream = DecodedStreamObject()
    lines = ["1 0 0 -1 0 567 cm"]
    for x, y, t in data:
        t = t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        lines.append(f"BT /F1 1 Tf 5 0 0 -5 {x} {y} Tm ({t}) Tj ET")
    stream.set_data("\n".join(lines).encode("latin1"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def form_pdf(data, nested=False):
    """Celle in Form XObject, con matrici locali e traslazioni del chiamante."""
    writer = PdfWriter()
    writer.add_page(PdfReader(BytesIO(pdf([]))).pages[0])
    page = writer.pages[0]
    resources = page["/Resources"]
    xobjects = DictionaryObject()
    lines = []
    for i, (x, y, text) in enumerate(data):
        text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        form = DecodedStreamObject()
        form.update(
            {
                NameObject("/Subtype"): NameObject("/Form"),
                NameObject("/BBox"): ArrayObject(
                    [FloatObject(v) for v in (0, 0, 400, 20)]
                ),
                NameObject("/Matrix"): ArrayObject(
                    [FloatObject(v) for v in (2, 0, 0, 2, 3, 4)]
                ),
                NameObject("/Resources"): writer._add_object(
                    DictionaryObject(resources)
                ),
            }
        )
        form.set_data(f"BT /F1 7 Tf 1 0 0 1 2 3 Tm ({text}) Tj ET".encode("latin1"))
        if nested:
            wrapper = DecodedStreamObject()
            wrapper.update(
                {
                    NameObject("/Subtype"): NameObject("/Form"),
                    NameObject("/BBox"): form["/BBox"],
                    NameObject("/Resources"): DictionaryObject(
                        {
                            NameObject("/XObject"): DictionaryObject(
                                {NameObject("/Inner"): writer._add_object(form)}
                            )
                        }
                    ),
                }
            )
            wrapper.set_data(b"q 1 0 0 1 11 13 cm /Inner Do Q")
            form = wrapper
        name = f"/Cell{i}"
        xobjects[NameObject(name)] = writer._add_object(form)
        dx, dy = (11, 13) if nested else (0, 0)
        lines.append(f"q 1 0 0 1 {x - 7 - dx} {567 - y - 10 - dy} cm {name} Do Q")
    resources[NameObject("/XObject")] = writer._add_object(xobjects)
    stream = DecodedStreamObject()
    stream.set_data("\n".join(lines).encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


DIRECTA_TRADES = {
    # quantità, controvalore, prezzo, commissioni, riga ritenuta, totale
    "buy": ("53", "1.489,83", "28,1100", "2,95", "Capital Gain", "Debito 1.492,78"),
    "sell": (
        "23",
        "2.291,72",
        "99,6400",
        "-4,35",
        "Ritenuta: * -12,50 95,0000",
        "Credito 2.274,87",
    ),
}


def directa_lines(kind="buy", order="ORDINE1", time="11:00:07"):
    """Nota Informativa Directa sintetica: una riga di testo per riga del PDF."""
    qty, gross, price, fees, tax, total = DIRECTA_TRADES[kind]
    verb, operation = (
        ("per l'acquisto di:", "Acquisto")
        if kind == "buy"
        else ("per la vendita di:", "Vendita")
    )
    lines = [
        "Conto ANONIMO",
        f"Nota Informativa per l'ordine {order}",
        "Vi Confermiamo il Vs. ordine sopra riportato del 7.05.2025",
        f"{verb} {qty}  Strumento anonimo ISIN {ISIN}",
        "Scadenza 00/00/0000",
        f"eseguito per: {qty}",
        "tramite l'intermediario DIRECTA SIM",
        f"Tipo di Operazione: {operation}     Mercato di esecuzione: Borsa - Euronext Milan",
        "Quantita'    Euro    Prezzo    Valuta",
        f"7.05.2025  {time}  Richiesta Immissione  {qty}  al meglio",
        f"7.05.2025  {time}  Inoltro",
        f"7.05.2025  {time}  Eseguito  {qty}  {gross}  {price}  9.05.2025",
        f"Controvalore:  {gross}  {price}",
        f"Commissioni:  {fees}",
        tax,
        f"Totale a Vs. {total}",
    ]
    if kind == "sell":
        lines.append("Risultato lordo operazione 48,08 euro")
    return lines + ["Torino, 7.05.2025"]


def directa_cells(lines):
    data = [(19.2, 40 + 12 * i, line) for i, line in enumerate(lines)]
    return data + [(374.4, 540, "DIRECTA SIM")]


def negative_cells():
    changes = {
        (190, 400): "25000,000",
        (190, 410): "95,64000",
        (443, 340): "8,83 EUR",
        (443, 350): "1,11 EUR",
        (443, 360): "239,24000 EUR",
        (443, 370): "29,91 EUR",
        (443, 400): "6,95 EUR",
        (443, 420): "6,95 EUR",
        (443, 430): "23894,76 EUR",
    }
    return [(x, y, changes.get((x, y), t)) for x, y, t in cells(bond=True)]


USD_BOND_ISIN = "US0000000001"


def usd_bond_cells(kind="buy"):
    """Contabile Fineco di un titolo in dollari, regolata sul conto in euro.

    Esempio inventato. Al controvalore di 9.060 USD si aggiungono 40 USD di
    rateo meno 5 e 2 di ritenute. Il cambio indica quanti dollari vale un euro.
    """
    x, y = 190, 320
    label = {"buy": "ACQUISTO TITOLI", "sell": "VENDITA TITOLI"}[kind]
    left = [
        "ORDER-USD",
        "TRANS-USD",
        "03/03/2025 10:00:00.100",
        "03/03/2025 10:00:00.200",
        "05/03/2025",
        "Prezzo di mercato",
        "EUROTLX",
        "12000,000",
        "75,50000",
        "USD",
    ]
    right = [
        "1,12500",
        "0,00000",
        "40,00 USD",
        "5,00",
        "16,00000 USD",
        "2,00 USD",
        "1,00000",
        "0,00 USD",
        "0,00 USD",
        "0,00 USD",
        "0,00 USD",
        "9093,00 USD",
    ]
    return fineco_labels(kind, x, y) + (
        [
            (x, y - 40, "Titolo anonimo in dollari"),
            (x, y - 30, "TESTUSD"),
            (x, y - 20, USD_BOND_ISIN),
            (x, y, label),
        ]
        + [(x, y + 10 * (i + 1), t) for i, t in enumerate(left)]
        + [(443, y + 10 * i, t) for i, t in enumerate(right)]
    )


class BrokerImportFixture(HistoryApi, ApiTestCase):
    def setUp(self):
        super().setUp()
        document_env = patch.dict(os.environ, {"IMPORT_DOCUMENTS_DIR": ""})
        document_env.start()
        self.addCleanup(document_env.stop)
        self.setup_and_login()
        self.user_id = self.client.get("/api/auth/me").json()["id"]
        self.card = insert_instrument_card(
            {
                "primary_identifier": ISIN,
                "primary_identifier_type": "isin",
                "isin": ISIN,
                "instrument_type": "etf",
                "currency": "EUR",
                "name": "ETF anonimo",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )["id"]
        self.account = self.client.post(
            "/api/accounts", json={"name": "Conto", "opening_balance": 10000}
        ).json()["id"]
        self.portfolio = self.client.post(
            "/api/portfolios",
            json={"name": "Portafoglio", "kind": "real", "account_id": self.account},
        ).json()["id"]
        self.path = f"/api/portfolios/{self.portfolio}/imports"
        self.default_document = xlsx([trade_row()])

    def upload(self, content=None, filename="movimenti.xlsx", batch=None):
        response = self.client.post(
            self.path,
            json={
                "filename": filename,
                "content_base64": base64.b64encode(
                    content or self.default_document
                ).decode(),
                "batch_id": batch,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["batch_id"]

    def preview(self, batch):
        r = self.client.get(f"/api/imports/{batch}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def commit(self, batch, preview=None, rows=None, headers=None):
        p = preview or self.preview(batch)
        return self.client.post(
            f"/api/imports/{batch}/commit",
            json={
                "rows": [
                    {"id": r["id"], "version": r["version"]}
                    for r in (rows if rows is not None else p["rows"])
                ],
                "preview_token": p["preview_token"],
            },
            headers=headers or self.headers(),
        )

    def edit(self, row, **values):
        result = self.client.patch(
            f"/api/import-rows/{row['id']}", json={"version": row["version"], **values}
        )
        self.assertEqual(result.status_code, 200, result.text)

    def transactions(self):
        return self.client.get(f"/api/portfolios/{self.portfolio}/transactions").json()[
            "results"
        ]

    def bond(self):
        return insert_instrument_card(
            {
                "primary_identifier": BOND_ISIN,
                "primary_identifier_type": "isin",
                "isin": BOND_ISIN,
                "instrument_type": "bond",
                "currency": "EUR",
                "name": "Bond",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )["id"]

    def decide(
        self,
        batch,
        row,
        action,
        *,
        document=None,
        donor=None,
        target=None,
        fields=None,
        preview=None,
    ):
        p = preview or self.preview(batch)
        body = {
            "version": row["version"],
            "preview_token": p["preview_token"],
            "decision": {"action": action},
            "fields": fields or {},
        }
        if target is not None:
            body["target_id"] = target
        if document:
            body["decision"].update(
                document_id=document["document_id"], locator=document["locator"]
            )
        if donor:
            body["decision"]["comparison_row_id"] = donor
        return self.client.patch(f"/api/import-rows/{row['id']}", json=body)

    def ready(self, batch):
        return [
            r
            for r in self.preview(batch)["rows"]
            if r["status"] in ("ready", "integration")
        ]


def usd_coupon_cells(
    fx="", nominal="20000,000", gross="137,50", tax="17,19", net="120,31"
):
    """Cedola Fineco di un titolo in dollari accreditata sulla sezione in dollari.

    Riprende la struttura di una contabile vera del conto multivaluta: nessun
    cambio applicato, tutti gli importi in USD. Titolo e identificativi anonimi.
    """
    x, y = 190, 320
    left = ["15/02/2024", nominal, "007", "USD", fx, "0,68750 USD"]
    right = [
        f"{gross} USD",
        f"{tax} USD",
        f"{net} USD",
        "0,00 USD",
        "0,00 USD",
        "0,00 USD",
        f"{net} USD",
    ]
    return fineco_labels("dividend", x, y) + (
        [
            (x, y - 40, "Titolo anonimo in dollari"),
            (x, y - 30, "TESTUSD"),
            (x, y - 20, USD_BOND_ISIN),
            (x, y, "STACCO CEDOLE"),
        ]
        + [(x, y + 10 * (i + 1), t) for i, t in enumerate(left) if t]
        + [(x + 253, y + 10 * i, t) for i, t in enumerate(right)]
    )
