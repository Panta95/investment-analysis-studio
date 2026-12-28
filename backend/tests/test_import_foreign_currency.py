"""Contabili Fineco in valuta su un conto in euro.

Prezzo, rateo e costi restano nella valuta del titolo, il cambio è quello
della contabile e la liquidità del conto si muove del totale convertito.
"""

from _broker_import_support import (
    USD_BOND_ISIN,
    BrokerImportFixture,
    pdf,
    trade_row,
    usd_bond_cells,
    xlsx,
)
from app.db.instrument_cards import insert_instrument_card
from app.services.imports.parsers import parse_document


class ForeignCurrencyParserTests(BrokerImportFixture):
    def test_the_contabile_keeps_dollars_and_converts_the_cash(self):
        [row] = parse_document("usd.pdf", pdf(usd_bond_cells()))
        payload = row["payload"]
        self.assertIsNone(row["excluded"])
        self.assertEqual(row["errors"], [])
        self.assertEqual(row["currency"], "USD")
        self.assertAlmostEqual(payload["fx_rate"], 1 / 1.125, places=12)
        self.assertEqual(payload["fees_currency"], "USD")
        self.assertEqual(payload["tax_currency"], "USD")
        self.assertEqual(payload["price"], 75.50)
        self.assertEqual(payload["quantity"], 12000)
        self.assertAlmostEqual(payload["accrued_interest"], 40.00 - 5.00 - 2.00)
        # Il flusso del conto in euro: 9093,00 dollari al cambio 1,125.
        self.assertEqual(row["total"], 8082.67)
        self.assertEqual(row["details"]["totale_valuta"], 9093.00)
        self.assertEqual(row["details"]["cambio"], 1.125)

    def test_a_euro_contabile_with_another_rate_is_an_error(self):
        cells = [
            (x, y, "1,10000" if (x, y) == (443, 320) else t)
            for x, y, t in usd_bond_cells()
        ]
        cells = [(x, y, t.replace("USD", "EUR")) for x, y, t in cells]
        [row] = parse_document("eur.pdf", pdf(cells))
        self.assertIn("Operazione in euro con cambio diverso da 1.", row["errors"])

    def test_amounts_in_another_currency_are_not_mixed(self):
        cells = [
            (x, y, "1,50 EUR" if (x, y) == (443, 400) else t)
            for x, y, t in usd_bond_cells()
        ]
        [row] = parse_document("misto.pdf", pdf(cells))
        self.assertTrue(any("valute diverse" in error for error in row["errors"]))

    def test_the_excel_in_dollars_asks_for_the_pdf(self):
        line = trade_row()
        line[7] = "USD"
        [row] = parse_document("usd.xlsx", xlsx([line]))
        self.assertIn("contabile PDF", row["excluded"])


class ForeignCurrencyImportTests(BrokerImportFixture):
    def setUp(self):
        super().setUp()
        self.usd_card = insert_instrument_card(
            {
                "primary_identifier": USD_BOND_ISIN,
                "primary_identifier_type": "isin",
                "isin": USD_BOND_ISIN,
                "instrument_type": "bond",
                "issuer_type": "government",
                "currency": "USD",
                "name": "Titolo anonimo in dollari",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )["id"]

    def test_a_dollar_bond_is_recorded_with_the_contabile_rate(self):
        self.client.patch(
            f"/api/accounts/{self.account}", json={"opening_balance": 20000}
        )
        batch = self.upload(pdf(usd_bond_cells()), "usd.pdf")
        [row] = self.preview(batch)["rows"]
        self.assertEqual(row["errors"], [])
        self.assertEqual(row["status"], "ready")
        self.assertEqual(row["payload"]["card_id"], self.usd_card)
        self.assertAlmostEqual(row["cash_amount"], -8082.67, places=2)
        self.assertEqual(self.commit(batch).status_code, 200)
        [recorded] = self.transactions()
        self.assertAlmostEqual(recorded["fx_rate"], 1 / 1.125, places=10)
        self.assertEqual(recorded["price"], 75.50)
        self.assertAlmostEqual(recorded["amount_eur"], -8082.67, places=2)

    def test_a_euro_listing_of_the_same_isin_is_not_chosen(self):
        euro = insert_instrument_card(
            {
                "primary_identifier": USD_BOND_ISIN + "-EUR",
                "primary_identifier_type": "isin",
                "isin": USD_BOND_ISIN,
                "instrument_type": "bond",
                "currency": "EUR",
                "name": "Stesso titolo in euro",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )["id"]
        batch = self.upload(pdf(usd_bond_cells()), "usd.pdf")
        [row] = self.preview(batch)["rows"]
        self.assertEqual([card["id"] for card in row["cards"]], [self.usd_card])
        self.assertNotEqual(row["payload"].get("card_id"), euro)
