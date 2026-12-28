"""Importazione Zurich: PDF «Dettaglio eseguito» ed Excel «Storico movimenti».

Documenti sintetici: nomi, numeri e importi inventati.
"""

import json
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook

from _broker_import_support import BrokerImportFixture, pdf
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.services.imports.matching import same_identity
from app.services.imports.parsers import parse_document
from app.services.imports.zurich import (
    INTERNAL_REASON,
    SUMMARY_REASON,
    UNSETTLED_OUT_REASON,
    settled_price,
)

FIXTURE = Path(__file__).parent / "fixtures" / "zurich_storico_sintetico.xls"
NAME = "ETF SINTETICO ACC"

BASE = {
    "Operazione": "ACQUISTO A CONTANTI",
    "Stato": "ESEGUITO",
    "Codice Titolo": "1234567",
    "Denominazione": NAME,
    "Numero Eseguito": "%A38/25/100/1",
    "Data/Ora": "12-03-2025 14:43:33",
    "Data Valuta": "14-03-2025",
    "Divisa trattazione": "EUR",
    "Quantità eseguita": "60,000",
    "Prezzo": "10,500000",
    "Cambio": "1,000000",
    "Data cambio": "13-03-2025",
    "Controvalori": "",
    "Controvalore di mercato": "630,00",
    "Ritenute": "0,00",
    "Commissioni": "0,00",
    "Commissioni valutarie": "",
    "Rateo netto": "0,00",
    "Spese": "0,00",
    "Tasse": "0,00",
    "Controvalore totale": "-630,00",
    "Divisa regolamento": "EUR",
}


def zurich_pdf(**changes):
    """Un dettaglio eseguito: intestazione con cliente e dossier, poi i dati."""
    fields = {**BASE, **{k.replace("_", " "): v for k, v in changes.items()}}
    cells = [
        (465.19, 40, "DETTAGLIO ESEGUITO"),
        (465.19, 52, "TradingOnLine"),
        (58.69, 80, "Cliente"),
        (274.29, 80, "INTESTATARIO RISERVATO"),
        (58.69, 92, "Dossier Titoli"),
        (274.29, 92, "DOSSIER RISERVATO"),
        (56.69, 110, "Dati operazione"),
    ]
    for i, (label, value) in enumerate(fields.items()):
        cells.append((58.69, 124 + 10 * i, label))
        if value:
            cells.append((274.29, 124 + 10 * i, value))
    cells.append((58.69, 400, "Zurich"))
    cells.append((257.12, 400, "Pagina 1 di 1"))
    return pdf(cells)


def one(data, filename="dettaglio.pdf"):
    rows = parse_document(filename, data)
    assert len(rows) == 1, rows
    return rows[0]


def storico(rows):
    book = Workbook()
    sheet = book.active
    sheet.title = "Storico movimenti"
    sheet.append(
        [
            "Data operazione",
            "Data valuta",
            "Titolo",
            "Causale",
            "Quantità",
            "Divisa",
            "Prezzo",
            "Controvalore",
        ]
    )
    for row in rows:
        sheet.append(row)
    sheet.append([None, "Scaricato il 01/05/2025 Ore 10:00"])
    result = BytesIO()
    book.save(result)
    return result.getvalue()


FUND = "FONDO SINTETICO A"
OTHER_FUND = "FONDO SINTETICO B"
#: Un dossier di fondi: sottoscrizione (PAC), rimborso, trasferimento da un'altra
#: banca, giro interno fra dossier, conversione senza controvalore, rettifica.
FUND_ROWS = [
    ["14/10/2022", "14/10/2022", FUND, "CARICO", 100, "EUR", 9.5, 0],
    ["16/12/2025", "16/12/2025", FUND, "CARICO", 61.694, "EUR", 64.82, -4000],
    ["08/05/2026", "08/05/2026", FUND, "SCARICO", 50, "EUR", 21.01, 1050.5],
    [
        "30/12/2022",
        "30/12/2022",
        OTHER_FUND,
        "CARICO",
        321.165,
        "EUR",
        186.03,
        -59746.32,
    ],
    [
        "30/12/2022",
        "30/12/2022",
        OTHER_FUND,
        "SCARICO",
        321.165,
        "EUR",
        186.03,
        59746.32,
    ],
    ["08/03/2024", "08/03/2024", OTHER_FUND, "CARICO", 2.577, "EUR", 117.5, 0],
    ["08/03/2024", "08/03/2024", OTHER_FUND, "SCARICO", 2.578, "EUR", 117.5, 0],
    ["27/03/2024", "27/03/2024", OTHER_FUND, "SCARICO", 10, "EUR", 7.83, 0],
    ["14/10/2022", "14/10/2022", OTHER_FUND, "CARICO", 5, "EUR", 0, 0],
]

BUY_ROWS = [
    ["12/03/2025", "14/03/2025", NAME, "ACQUISTO MULTIESEGUI", 100, "EUR", 10.5, -1055],
    ["12/03/2025", "14/03/2025", NAME, "ACQUISTO A CONTANTI", 60, "EUR", 10.5, -630],
    ["12/03/2025", "14/03/2025", NAME, "ACQUISTO A CONTANTI", 40, "EUR", 10.5, -425],
]


class ZurichPdfTests(BrokerImportFixture):
    def test_buy_reads_only_operation_data(self):
        row = one(zurich_pdf())
        self.assertEqual(row["parser"], "zurich-2")
        self.assertEqual((row["type"], row["broker"]), ("buy", "zurich"))
        self.assertEqual(row["instrument_key"], NAME.casefold())
        self.assertEqual(row["isin"], "")
        self.assertEqual(row["broker_id"], "%A38/25/100/1")
        self.assertEqual(row["details"]["ordine"], "%A38/25/100")
        self.assertEqual(
            (row["trade_date"], row["execution_time"]), ("2025-03-12", "14:43:33")
        )
        self.assertEqual(row["total"], 630.0)
        self.assertEqual(row["errors"], [])
        payload = row["payload"]
        self.assertEqual(
            (payload["quantity"], payload["price"], payload["fees"]), (60, 10.5, 0)
        )
        # L'intestazione non entra mai nei dati estratti.
        text = json.dumps(row, ensure_ascii=False)
        self.assertNotIn("RISERVATO", text)
        self.assertNotIn("Cliente", text)

    def test_half_cent_price_reproduces_the_bank_total(self):
        data = zurich_pdf(
            **{
                "Quantità eseguita": "11,000",
                "Prezzo": "29,185000",
                "Controvalore di mercato": "321,04",
                "Controvalore totale": "-321,04",
            }
        )
        row = one(data)
        self.assertEqual(row["errors"], [])
        price = row["payload"]["price"]
        self.assertEqual(round(11 * price, 2), 321.04)
        self.assertEqual(row["details"]["prezzo_eseguito"], 29.185)
        self.assertEqual(settled_price(10, 2.5, "1", "25.00"), 2.5)

    def test_bond_buy_folds_undocumented_discount_into_accrued(self):
        row = one(
            zurich_pdf(
                **{
                    "Denominazione": "BTP SINTETICO 37",
                    "Quantità eseguita": "25.000,000",
                    "Prezzo": "72,720000",
                    "Controvalore di mercato": "18.180,00",
                    "Ritenute": "0,16",
                    "Rateo netto": "1,15",
                    "Spese": "5,00",
                    "Controvalore totale": "-18.179,69",
                }
            )
        )
        self.assertEqual(row["errors"], [])
        self.assertEqual(row["payload"]["accrued_interest"], -5.31)
        self.assertEqual(row["payload"]["fees"], 5.0)
        self.assertEqual(row["details"]["rettifica_rateo"], 6.46)

    def test_bot_sale_counts_refunded_withholding(self):
        row = one(
            zurich_pdf(
                **{
                    "Operazione": "VENDITA A CONTANTI",
                    "Denominazione": "BOT SINTETICO",
                    "Quantità eseguita": "50.000,000",
                    "Prezzo": "98,510000",
                    "Controvalore di mercato": "49.255,00",
                    "Ritenute": "-92,56",
                    "Rateo netto": "1.221,11",
                    "Spese": "5,00",
                    "Controvalore totale": "49.342,56",
                }
            )
        )
        self.assertEqual(row["errors"], [])
        self.assertEqual(row["payload"]["accrued_interest"], 92.56)

    def test_etf_sale_takes_the_documented_withholding(self):
        row = one(
            zurich_pdf(
                **{
                    "Operazione": "VENDITA A CONTANTI",
                    "Quantità eseguita": "90,000",
                    "Prezzo": "52,480000",
                    "Controvalore di mercato": "4.723,20",
                    "Ritenute": "30,48",
                    "Spese": "5,00",
                    "Controvalore totale": "4.687,72",
                }
            )
        )
        self.assertEqual(row["errors"], [])
        self.assertEqual(
            (row["payload"]["tax"], row["payload"]["tax_source"]), (30.48, "document")
        )

    def test_dollar_coupon_keeps_currency_and_document_fx(self):
        row = one(
            zurich_pdf(
                **{
                    "Operazione": "CEDOLE",
                    "Stato": "",
                    "Denominazione": "BOND SINTETICO USD",
                    "Numero Eseguito": "EVENTI/24/1/1",
                    "Data/Ora": "07-06-2024 00:00:00",
                    "Data Valuta": "07-06-2024",
                    "Divisa trattazione": "USD",
                    "Quantità eseguita": "150.000,000",
                    "Prezzo": "0,000000",
                    "Cambio": "1,088673",
                    "Controvalore di mercato": "0,00",
                    "Ritenute": "2.433,26",
                    "Rateo netto": "6.925,45",
                    "Controvalore totale": "6.361,37",
                }
            )
        )
        self.assertEqual(row["errors"], [])
        p = row["payload"]
        self.assertEqual(
            (p["type"], p["amount"], p["tax"]), ("dividend", 9358.71, 2433.26)
        )
        self.assertEqual(p["tax_currency"], "USD")
        self.assertAlmostEqual(p["fx_rate"], 1 / 1.088673)
        self.assertEqual(row["currency"], "USD")

    def test_foreign_dividend_withholding_not_listed_enters_the_tax(self):
        row = one(
            zurich_pdf(
                **{
                    "Operazione": "DIVIDENDI",
                    "Numero Eseguito": "EVENTI/26/2/1",
                    "Quantità eseguita": "400,000",
                    "Prezzo": "0,400000",
                    "Controvalore di mercato": "0,00",
                    "Ritenute": "41,60",
                    "Rateo netto": "118,40",
                    "Spese": "2,60",
                    "Controvalore totale": "91,80",
                }
            )
        )
        self.assertEqual(row["errors"], [])
        self.assertEqual((row["payload"]["amount"], row["payload"]["tax"]), (160, 65.6))
        self.assertEqual(row["details"]["altre_ritenute"], 24.0)

    def test_redemption_discount_tax_and_certificate_price(self):
        bond = one(
            zurich_pdf(
                **{
                    "Operazione": "RIMBORSO TITOLI",
                    "Numero Eseguito": "EVENTI/26/3/1",
                    "Quantità eseguita": "100.000,000",
                    "Prezzo": "100,000000",
                    "Controvalore di mercato": "0,00",
                    "Controvalore totale": "99.930,00",
                }
            )
        )
        self.assertEqual(bond["errors"], [])
        self.assertEqual(bond["payload"]["tax"], 70.0)
        self.assertTrue(bond["details"]["prezzo_percentuale"])
        certificate = one(
            zurich_pdf(
                **{
                    "Operazione": "RIMBORSO CERTIFICATES",
                    "Numero Eseguito": "EVENTI/26/4/1",
                    "Quantità eseguita": "100,000",
                    "Prezzo": "100,000000",
                    "Controvalore di mercato": "0,00",
                    "Spese": "2,60",
                    "Controvalore totale": "9.997,40",
                }
            )
        )
        self.assertEqual(certificate["errors"], [])
        self.assertEqual(certificate["payload"]["tax"], 0)
        self.assertFalse(certificate["details"]["prezzo_percentuale"])

    def test_order_summary_is_excluded_and_bad_total_is_flagged(self):
        summary = one(
            zurich_pdf(
                **{
                    "Operazione": "ACQUISTO MULTIESEGUI",
                    "Stato": "PREZZO MEDIO",
                    "Numero Eseguito": "%A38/25/100/0",
                }
            )
        )
        self.assertEqual(summary["excluded"], SUMMARY_REASON)
        self.assertTrue(summary["order_summary"])
        self.assertIsNone(summary["type"])
        wrong = one(zurich_pdf(**{"Controvalore totale": "-640,00"}))
        self.assertIn("Totale PDF non riconciliato.", wrong["errors"])


class ZurichExcelTests(BrokerImportFixture):
    def test_xlsx_summary_excluded_only_when_executions_add_up(self):
        rows = parse_document("storico.xlsx", storico(BUY_ROWS))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["excluded"], SUMMARY_REASON)
        self.assertTrue(rows[0]["order_summary"])
        self.assertEqual([r["type"] for r in rows[1:]], ["buy", "buy"])
        self.assertIsNone(rows[1]["currency"])
        broken = parse_document("storico.xlsx", storico(BUY_ROWS[:2]))
        self.assertIsNone(broken[0]["excluded"])
        self.assertTrue(broken[0]["errors"])

    def test_loads_and_unloads_of_a_fund_dossier(self):
        rows = parse_document("storico.xlsx", storico(FUND_ROWS))
        moved_in, subscription, redemption = rows[:3]
        self.assertEqual(moved_in["type"], "transfer_in")
        self.assertEqual(moved_in["payload"]["price"], 9.5)
        # Il prezzo ritrova l'importo addebitato, non il valore della quota.
        self.assertEqual(subscription["type"], "buy")
        self.assertAlmostEqual(
            subscription["payload"]["price"] * 61.694, 4000, places=6
        )
        self.assertEqual(subscription["details"]["Prezzo"], 64.82)
        self.assertEqual(redemption["type"], "sell")
        self.assertAlmostEqual(redemption["payload"]["price"], 21.01)
        self.assertEqual(
            [r["excluded"] for r in rows[3:8]],
            [INTERNAL_REASON] * 4 + [UNSETTLED_OUT_REASON],
        )
        self.assertTrue(all(r["type"] is None for r in rows[3:8]))
        # Trasferimento senza prezzo: il costo resta da completare.
        self.assertEqual(rows[8]["type"], "transfer_in")
        self.assertNotIn("price", rows[8]["payload"])
        wrong = parse_document(
            "storico.xlsx",
            storico([["16/12/2025", "16/12/2025", FUND, "CARICO", 1, "EUR", 5, 5]]),
        )
        self.assertTrue(wrong[0]["errors"])

    def test_old_xls_format(self):
        rows = parse_document(FIXTURE.name, FIXTURE.read_bytes())
        self.assertEqual(
            [(r["type"], r.get("excluded") == SUMMARY_REASON) for r in rows],
            [(None, True), ("buy", False), ("buy", False), ("dividend", False)],
        )
        self.assertEqual(rows[1]["trade_date"], "2025-03-12")
        self.assertEqual(rows[3]["payload"]["type"], "dividend")

    def test_pdf_and_excel_rows_of_the_same_execution_match(self):
        excel = parse_document("storico.xlsx", storico(BUY_ROWS))
        document = one(zurich_pdf())
        self.assertTrue(same_identity(document, excel[1]))
        self.assertFalse(same_identity(document, excel[2]))
        # Stessa quantità, totale diverso: un altro eseguito.
        other = dict(excel[1], total=635.0)
        self.assertFalse(same_identity(document, other))


class ZurichImportFlowTests(BrokerImportFixture):
    def choose(self, batch, card):
        row = next(
            r
            for r in self.preview(batch)["rows"]
            if r["source"].get("instrument_key") and r["status"] == "incomplete"
        )
        self.edit(row, fields={"card_id": card})

    def test_card_choice_spreads_and_excel_and_pdfs_record_once(self):
        batch = self.upload(storico(BUY_ROWS), "storico.xlsx")
        batch = self.upload(zurich_pdf(), "uno.pdf", batch)
        rows = self.preview(batch)["rows"]
        self.assertEqual(
            sorted(r["status"] for r in rows),
            ["excluded", "incomplete", "incomplete", "merged"],
        )
        pending = next(r for r in rows if r["status"] == "incomplete")
        self.assertIn("la scelta vale anche", " ".join(pending["errors"]))
        self.choose(batch, self.card)
        preview = self.preview(batch)
        ready = [r for r in preview["rows"] if r["status"] == "ready"]
        self.assertEqual(len(ready), 2)
        self.assertTrue(all(r["payload"]["card_id"] == self.card for r in ready))
        # La seconda tranche viene dall'Excel: commissioni ricavate dal netto.
        excel_only = next(r for r in ready if len(r["origins"]) == 1)
        self.assertEqual(excel_only["payload"]["fees"], 5.0)
        self.assertEqual(self.commit(batch, preview, ready).status_code, 200)
        cash = sorted(t["amount_eur"] for t in self.transactions())
        self.assertEqual(cash, [-630.0, -425.0])

        # Lo stesso PDF scaricato di nuovo: riconosciuto dal numero eseguito, e la
        # scheda arriva dall'associazione salvata.
        again = self.upload(zurich_pdf() + b"\n%copia\n", "uno-bis.pdf")
        row = self.preview(again)["rows"][0]
        self.assertEqual(row["status"], "already_recorded")
        self.assertEqual(row["source"]["alias_card_id"], self.card)
        with get_connection() as c:
            alias = c.execute(
                "SELECT broker, instrument_key, card_id FROM broker_instrument_aliases"
            ).fetchall()
        self.assertEqual(
            [tuple(a) for a in alias], [("zurich", NAME.casefold(), self.card)]
        )

    def test_fund_subscription_and_transfer_in_move_cash_only_when_settled(self):
        batch = self.upload(storico(FUND_ROWS[:3]), "storico.xlsx")
        self.choose(batch, self.card)
        rows = {r["source"]["type"]: r for r in self.preview(batch)["rows"]}
        self.assertEqual(
            {k: r["status"] for k, r in rows.items()},
            {"transfer_in": "ready", "buy": "ready", "sell": "ready"},
        )
        self.assertEqual(rows["transfer_in"]["cash_amount"], 0.0)
        self.assertEqual(rows["buy"]["cash_amount"], -4000.0)
        self.assertEqual(rows["buy"]["payload"]["fees"], 0.0)
        self.assertEqual(rows["sell"]["cash_amount"], 1050.5)
        # Il costo di carico corretto a mano prevale sul prezzo dell'Excel.
        self.edit(
            rows["transfer_in"], fields={"price": 9.82, "note": "Costo da verificare"}
        )
        self.assertEqual(self.commit(batch).status_code, 200)
        recorded = {t["type"]: t for t in self.transactions()}
        self.assertEqual(recorded["transfer_in"]["price"], 9.82)
        self.assertEqual(recorded["transfer_in"]["note"], "Costo da verificare")
        self.assertEqual(recorded["buy"]["amount_eur"], -4000.0)
        movements = self.client.get(f"/api/accounts/{self.account}/movements").json()
        self.assertEqual(
            sorted(m["amount"] for m in movements["results"] if m["transaction_id"]),
            [-4000.0, 1050.5],
        )

    def test_identical_executions_pair_with_identical_excel_rows(self):
        same = [
            "12/03/2025",
            "14/03/2025",
            NAME,
            "ACQUISTO A CONTANTI",
            60,
            "EUR",
            10.5,
            -630,
        ]
        batch = self.upload(storico([same, same]), "storico.xlsx")
        batch = self.upload(zurich_pdf(), "uno.pdf", batch)
        batch = self.upload(
            zurich_pdf(**{"Numero Eseguito": "%A38/25/100/2"}), "due.pdf", batch
        )
        self.choose(batch, self.card)
        statuses = sorted(r["status"] for r in self.preview(batch)["rows"])
        self.assertEqual(statuses, ["merged", "merged", "ready", "ready"])

    def test_dollar_card_and_recorded_manual_operation(self):
        usd = insert_instrument_card(
            {
                "primary_identifier": "XS0000000017",
                "primary_identifier_type": "isin",
                "isin": "XS0000000017",
                "instrument_type": "bond",
                "currency": "USD",
                "name": "Bond in dollari",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )["id"]
        redemption = zurich_pdf(
            **{
                "Operazione": "RIMBORSO TITOLI",
                "Denominazione": "BOND SINTETICO USD",
                "Numero Eseguito": "EVENTI/24/5/1",
                "Data/Ora": "07-06-2024 00:00:00",
                "Data Valuta": "07-06-2024",
                "Divisa trattazione": "USD",
                "Quantità eseguita": "10.000,000",
                "Prezzo": "100,000000",
                "Cambio": "1,088673",
                "Controvalore di mercato": "0,00",
                "Controvalore totale": "9.185,49",
            }
        )
        batch = self.upload(redemption, "rimborso.pdf")
        # Una scheda in euro non va bene per un documento in dollari.
        self.choose(batch, self.card)
        row = self.preview(batch)["rows"][0]
        self.assertIn("La scheda è in EUR, il documento in USD.", row["errors"])
        self.edit(row, fields={"card_id": usd})
        row = self.preview(batch)["rows"][0]
        self.assertEqual(row["errors"], [])
        self.assertEqual(row["source"]["isin"], "XS0000000017")
        self.assertEqual(row["cash_amount"], 9185.49)

    def test_pdf_downloaded_again_merges_with_pending_row(self):
        first = self.upload(zurich_pdf(), "uno.pdf")
        self.choose(first, self.card)
        second = self.upload(zurich_pdf() + b"\n%copia\n", "uno-bis.pdf")
        row = self.preview(second)["rows"][0]
        self.assertEqual(row["status"], "ready")
        self.assertEqual(len(row["origins"]), 2)
        self.assertEqual(self.preview(first)["rows"][0]["status"], "merged")
