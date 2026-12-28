"""Contabili Fineco lette per etichetta: tipi nuovi, varianti e controlli.

I documenti sono sintetici, con etichette e posizioni misurate su contabili
vere (dividendi ETF, proventi da certificati, giri interni fra depositi).
"""

import unittest

from _broker_import_support import BrokerImportFixture, cells, pdf, trade_row, xlsx
from app.db.instrument_cards import insert_instrument_card
from app.services.imports.parsers import parse_document


def income(label, unit="1,75000 EUR"):
    """Una cedola sintetica con un altro tipo di operazione e importo unitario."""
    return [
        (x, y, label if t == "STACCO CEDOLE" else unit if t == "1,75000 EUR" else t)
        for x, y, t in cells("dividend", bond=True)
    ]


def read(data):
    return parse_document("contabile.pdf", pdf(data))[0]


class FinecoLabelTests(unittest.TestCase):
    def test_dividends_and_certificate_proceeds_are_income(self):
        for label in ("DIVIDENDI", "PROVENTI SU CERTIFIC", "STACCO DIVIDENDI"):
            with self.subTest(label=label):
                row = read(income(label))
                self.assertEqual(row["errors"], [])
                self.assertEqual(row["type"], "dividend")
                self.assertEqual(row["payload"]["amount"], 35)
                self.assertEqual(row["payload"]["tax"], 4.37)
                self.assertEqual(row["total"], 30.63)

    def test_the_unit_amount_must_explain_the_gross(self):
        # 2000 per 1,75 % = 35; per 1,80 % sarebbero 36: il lordo non torna.
        row = read(income("DIVIDENDI", "1,80000 EUR"))
        self.assertIn(
            "Quantità, importo unitario e lordo PDF non riconciliati.", row["errors"]
        )

    def test_an_unknown_operation_is_excluded_not_unreadable(self):
        row = read(income("CONVERSIONE TITOLI"))
        self.assertEqual(row["errors"], [])
        self.assertEqual(row["error_code"], "pdf_excluded")
        self.assertEqual(
            row["excluded"], "Operazione non supportata: Conversione titoli"
        )

    def test_internal_transfers_are_recognised_and_excluded(self):
        for label, direction in (
            ("CARICO GIRO INTERNO DEPOSITI", "carico"),
            ("SCARICO GIRO INTERNO DEPOSITI", "scarico"),
        ):
            with self.subTest(label=label):
                data = [
                    (x, y, label if t == "ACQUISTO TITOLI" else t)
                    for x, y, t in cells("buy", bond=True)
                ]
                row = read(data)
                self.assertEqual(row["internal_transfer"], direction)
                self.assertIn("Giro interno fra depositi", row["excluded"])
                self.assertEqual(row["errors"], [])
                self.assertEqual(row["quantity"], 2000)

    def test_rows_moved_or_overlapping_labels_do_not_change_the_reading(self):
        expected = read(cells("dividend", bond=True))
        # Una riga in più fra le etichette di sinistra sposta tutto di 10 punti.
        shifted = [
            (x, y + 10 if y > 335 else y, t) for x, y, t in cells("dividend", bond=True)
        ] + [(85.04, 340, "Nuova voce:"), (190, 340, "qualcosa")]
        # Un'etichetta riscritta sopra sé stessa, come nei proventi veri.
        shifted.append((87.2, 330.3, "Valuta Regolamento"))
        actual = read(shifted)
        self.assertEqual(actual["errors"], [])
        for field in ("payload", "total", "trade_date", "quantity", "details"):
            self.assertEqual(actual[field], expected[field])

    def test_a_missing_field_is_named(self):
        data = [v for v in cells("buy") if v[2] != "Bolli:"]
        row = read(data)
        self.assertEqual(row["error_code"], "pdf_cell_missing")
        self.assertIn("bolli", row["errors"][0])

    def test_excel_internal_transfers_carry_the_flag(self):
        for description, direction in (
            ("Scarico giro Interno Depositi", "scarico"),
            ("Carico giro Interno Depositi", "carico"),
        ):
            line = trade_row()
            line[2] = description
            [row] = parse_document("movimenti.xlsx", xlsx([line]))
            self.assertEqual(row["internal_transfer"], direction)
            self.assertIn("Giro interno", row["excluded"])


class InternalTransferSettingTests(BrokerImportFixture):
    """Il portafoglio sceglie se i giri interni sono escluse o ignorate."""

    def setUp(self):
        super().setUp()
        line = trade_row()
        line[2] = "Scarico giro Interno Depositi"
        self.batch = self.upload(xlsx([trade_row(), line]))
        self.settings = f"/api/portfolios/{self.portfolio}/import-settings"

    def statuses(self):
        return sorted(row["status"] for row in self.preview(self.batch)["rows"])

    def excluded_count(self):
        [batch] = self.client.get(self.path).json()
        return batch["excluded_rows"]

    def test_off_by_default_then_ignored_on_request(self):
        self.assertEqual(
            self.client.get(self.settings).json(), {"ignore_internal_transfers": False}
        )
        self.assertEqual(self.statuses(), ["excluded", "ready"])
        self.assertEqual(self.excluded_count(), 1)

        on = self.client.put(self.settings, json={"ignore_internal_transfers": True})
        self.assertEqual(on.json(), {"ignore_internal_transfers": True})
        self.assertEqual(self.statuses(), ["ignored", "ready"])
        self.assertEqual(self.excluded_count(), 0)
        self.assertTrue(
            self.preview(self.batch)["settings"]["ignore_internal_transfers"]
        )
        # Un'operazione ignorata non si registra, nemmeno se scelta.
        preview = self.preview(self.batch)
        ignored = [r for r in preview["rows"] if r["status"] == "ignored"]
        ready = [r for r in preview["rows"] if r["status"] == "ready"]
        self.assertEqual(self.commit(self.batch, preview, ignored).status_code, 409)
        self.assertEqual(self.commit(self.batch, preview, ready).status_code, 200)
        self.assertEqual(len(self.transactions()), 1)

        self.client.put(self.settings, json={"ignore_internal_transfers": False})
        self.assertEqual(self.statuses(), ["excluded", "imported"])

    def test_another_users_portfolio_is_refused(self):
        self.client.post(
            "/api/users",
            json={"username": "other", "password": "password-sicura", "role": "user"},
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-sicura"}
        )
        self.assertEqual(self.client.get(self.settings).status_code, 404)
        self.assertEqual(
            self.client.put(
                self.settings, json={"ignore_internal_transfers": True}
            ).status_code,
            404,
        )


CERTIFICATE_ISIN = "IT000000CRT1"


def certificate_redemption():
    """Il rimborso Fineco di un certificato: «Data Rimborso» e «Prezzo di
    rimborso:» al posto delle etichette delle cedole, posizioni misurate."""
    x, y = 177.26, 343.09
    labels = [
        (85.04, 303.51, "Descrizione titolo:"),
        (85.04, 313.50, "Simbolo:"),
        (85.04, 323.50, "Isin:"),
        (85.04, 343.50, "Tipo operazione:"),
        (87.52, 352.97, "Data Rimborso"),
        (85.04, 363.51, "Quantità / Val. nominale:"),
        (85.04, 373.50, "N. cedola:"),
        (85.04, 383.50, "Divisa:"),
        (85.04, 393.50, "Cambio applicato:"),
        (85.04, 403.50, "Prezzo di rimborso:"),
    ]
    right = [
        ("Controvalore lordo:", "20.000,00 EUR"),
        ("Importo ritenuta:", "0,00 EUR"),
        ("Controvalore netto:", "20.000,00 EUR"),
        ("Spese:", "0,00 EUR"),
        ("Commissioni:", "0,00 EUR"),
        ("Commissioni valutarie:", "0,00 EUR"),
        ("Ricavo netto:", "20.000,00 EUR"),
    ]
    values = [
        (x, 302.93, "Certificato anonimo"),
        (x, 312.93, "000000"),
        (x, 323.05, CERTIFICATE_ISIN),
        (x, y, "Rimborso certificati"),
        (x, 353.10, "22/10/2026"),
        (x, 363.13, "20,000"),
        (x, 383.12, "EUR"),
        (x, 393.13, "-"),
        (x, 403.09, "1.000,00 EUR"),
    ]
    for i, (label, value) in enumerate(right):
        values += [(313.23, 343.50 + 10 * i, label), (393.18, 343.59 + 10 * i, value)]
    return labels + values


class CertificateRedemptionTests(BrokerImportFixture):
    def test_the_redemption_is_read_and_recorded_per_certificate(self):
        row = read(certificate_redemption())
        self.assertEqual(row["errors"], [])
        self.assertEqual((row["type"], row["trade_date"]), ("redemption", "2026-10-22"))
        self.assertEqual(row["payload"]["quantity"], 20)
        self.assertEqual(row["payload"]["price"], 1000)
        self.assertEqual(row["total"], 20000)

        card = insert_instrument_card(
            {
                "primary_identifier": CERTIFICATE_ISIN,
                "primary_identifier_type": "isin",
                "isin": CERTIFICATE_ISIN,
                "instrument_type": "certificate",
                "currency": "EUR",
                "name": "Certificato anonimo",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )["id"]
        bought = self.client.post(
            f"/api/portfolios/{self.portfolio}/transactions",
            json={
                "card_id": card,
                "type": "buy",
                "trade_date": "2024-01-10",
                "quantity": 20,
                "price": 1000,
                "fees": 0,
            },
        )
        self.assertEqual(bought.status_code, 200, bought.text)
        batch = self.upload(pdf(certificate_redemption()), "rimborso.pdf")
        [row] = self.preview(batch)["rows"]
        self.assertEqual(row["status"], "ready", row["errors"])
        self.assertEqual(row["instrument_type"], "certificate")
        self.assertAlmostEqual(row["cash_amount"], 20000)
