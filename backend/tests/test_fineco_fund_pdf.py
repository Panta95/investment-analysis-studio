"""Contabili Fineco dei fondi: sottoscrizioni, rimborsi, proventi e giri.

Documenti sintetici con etichette e posizioni misurate su contabili vere
(modelli GEST029 e RIMGES028); i valori sono di fantasia.
"""

import unittest

from _broker_import_support import BrokerImportFixture, pdf
from app.db.instrument_cards import insert_instrument_card
from app.services.imports.parsers import parse_document

FUND_ISIN = "LU0000000FD1"

HEAD = [
    (85.0, 289.1, "Denominazione fondo e classe:", "FONDO ANONIMO A ACC"),
    (85.0, 299.1, "Codice Isin:", FUND_ISIN),
    (85.0, 309.1, "Divisa del fondo:", "EUR"),
    (85.0, 329.1, "N. rif. ordine:", "000000012345678"),
    (85.0, 339.1, "Tipo di ordine:", None),
    (85.0, 349.1, "Stato ordine:", "Eseguito"),
    (85.0, 359.1, "Data/Ora immissione:", "31/01/2025 11:48"),
    (85.0, 369.1, "Data/Ora esecuzione:", "06/02/2025 17:13"),
    (85.0, 379.1, "Data NAV:", "04/02/2025"),
]


def fund_cells(operation, right, left_extra=(), status="Eseguito", order=None):
    """Le celle di una contabile: etichette a 85 e 295, valori a 190 e 416."""
    data = []
    for x, y, label, value in HEAD:
        if label == "Tipo di ordine:":
            value = operation
        elif label == "Stato ordine:":
            value = status
        elif label == "N. rif. ordine:" and order:
            value = order
        data += [(x, y, label), (189.9, y + 1.0, value)]
    for i, (label, value) in enumerate(right):
        data += [(294.8, 331.0 + 10 * i, label), (416.5, 330.3 + 10 * i, value)]
    for y, label, value in left_extra:
        data += [(87.6, y, label), (189.6, y, value)]
    return data


def subscription(
    operation="Sottoscrizione", invested="10.000,00 EUR", status="Eseguito"
):
    return fund_cells(
        operation,
        [
            ("Ammontare investito", invested),
            ("Prezzo eseguito per quota:", "125,40000 EUR"),
            ("N. quote acquisite:", "79,750000"),
            ("Commissioni di ingresso:", "0,00 EUR"),
            ("Commissioni banca corrispondente:", "7,00 EUR"),
            # Il PDF vero scrive le spese senza spazio prima della valuta.
            ("Spese (per Sgr):", "0,00EUR"),
            ("Cambio fiscale:", "1,00000 EUR"),
        ],
        [(400.7, "Ammontare immesso", invested)],
        status,
    )


def redemption(
    operation="Rimborso", gross="1.712,85 EUR", net="1.706,75 EUR", lie="96.215 %"
):
    right = [
        ("Prezzo eseguito per quota:", "11,40000 EUR"),
        ("Importo rimborsato lordo", gross),
        ("Commissioni banca corrispondente:", "2,00 EUR"),
        ("Commissioni di uscita:", "0,00 EUR"),
        ("Spese (per Sgr):", "0,00 EUR"),
        ("Ritenuta fiscale:", "4,10 EUR"),
        ("Importo rimborsato netto", net),
        ("Minusvalenze:", "2,60 EUR"),
        ("Cambio fiscale:", "1,00000 EUR"),
    ]
    if lie is not None:
        right.append(("LIE:", lie))
    return fund_cells(
        operation,
        right,
        [
            (409.4, "N. quote immesse", "150,250000"),
            (419.5, "N. quote disinvestite", "150,250000"),
        ],
        order="000000087654321",
    )


def income():
    return fund_cells(
        "Accr. Dividendi/Proventi",
        [
            ("Prezzo eseguito per quota:", "0,00000 EUR"),
            ("Importo rimborsato lordo", "800,00 EUR"),
            ("Commissioni banca corrispondente:", "0,00 EUR"),
            ("Commissioni di uscita:", "0,00 EUR"),
            ("Spese (per Sgr):", "0,00 EUR"),
            ("Ritenuta fiscale:", "127,40 EUR"),
            ("Importo rimborsato netto", "672,60 EUR"),
            ("Minusvalenze:", "0,00 EUR"),
            ("Cambio fiscale:", "1,00000 EUR"),
            ("LIE:", "61.250 %"),
        ],
        status="Mov. iniz. SICAV/SGR",
    )


def read(data):
    return parse_document("contabile.pdf", pdf(data))[0]


class FundPdfTests(unittest.TestCase):
    def test_every_kind_of_subscription_is_a_buy_at_the_nav(self):
        for operation in (
            "Sottoscrizione",
            "Sottoscrizione decumulo",
            "Sottosc. iniziale Pac",
            "Sottosc. successiva Pac",
        ):
            with self.subTest(operation=operation):
                row = read(subscription(operation))
                self.assertEqual(row["errors"], [])
                self.assertEqual(row["type"], "buy")
                # La data è quella del NAV; la valuta quella dell'esecuzione.
                self.assertEqual(row["trade_date"], "2025-02-04")
                self.assertEqual(row["value_date"], "2025-02-06")
                self.assertEqual(row["broker_id"], "000000012345678")
                p = row["payload"]
                self.assertEqual(
                    (p["quantity"], p["price"], p["fees"]), (79.75, 125.4, 7)
                )
                # Il conto paga quote per NAV più i costi, non l'ammontare investito.
                self.assertEqual(row["total"], 10007.65)
                self.assertNotIn("taxable_share", p)

    def test_quotes_that_do_not_explain_the_amount_invested_are_an_error(self):
        row = read(subscription(invested="9.000,00 EUR"))
        self.assertIn(
            "Quote, prezzo e ammontare investito PDF non riconciliati.", row["errors"]
        )

    def test_a_redemption_is_a_sale_with_the_bank_tax_data(self):
        for operation in ("Rimborso", "Rimborso decumulo"):
            with self.subTest(operation=operation):
                row = read(redemption(operation))
                self.assertEqual(row["errors"], [])
                self.assertEqual(row["type"], "sell")
                self.assertEqual(row["total"], 1706.75)
                p = row["payload"]
                self.assertEqual((p["quantity"], p["price"]), (150.25, 11.4))
                self.assertEqual((p["fees"], p["tax"]), (2, 4.1))
                self.assertEqual(p["tax_source"], "document")
                # Il LIE ha il punto decimale; la minus è quella della banca.
                self.assertEqual(p["taxable_share"], 96.215)
                self.assertEqual(p["generated_loss"], 2.60)
                self.assertEqual(row["details"]["lie"], 96.215)

    def test_a_gross_rounded_up_by_the_bank_keeps_the_cash_exact(self):
        # 150,25 x 11,40 = 1.712,85: la contabile scrive un centesimo in più.
        row = read(redemption(gross="1.712,86 EUR", net="1.706,76 EUR"))
        self.assertEqual(row["errors"], [])
        self.assertAlmostEqual(row["payload"]["price"] * 150.25, 1712.86, places=6)

    def test_redemption_checks(self):
        row = read(redemption(net="1.700,00 EUR"))
        self.assertIn(
            "Lordo, costi, ritenuta e netto PDF non riconciliati.", row["errors"]
        )
        row = read(redemption(lie=None))
        self.assertIn("LIE assente nella contabile di rimborso.", row["errors"])
        row = read(redemption(lie="96,215"))
        self.assertEqual(row["error_code"], "pdf_cell_invalid")

    def test_fund_income_is_a_dividend_on_the_credit_day(self):
        row = read(income())
        self.assertEqual(row["errors"], [])
        self.assertEqual((row["type"], row["trade_date"]), ("dividend", "2025-02-06"))
        p = row["payload"]
        self.assertEqual(
            (p["amount"], p["tax"], p["taxable_share"]), (800, 127.4, 61.25)
        )
        self.assertNotIn("generated_loss", p)
        self.assertEqual(row["total"], 672.6)

    def test_transfers_between_dossiers_are_excluded(self):
        for operation, direction in (
            ("Car./Giro tra Depositi", "carico"),
            ("Scar./Giro tra Depositi", "scarico"),
        ):
            with self.subTest(operation=operation):
                row = read(fund_cells(operation, [("Controvalore lordo", "15.000,00")]))
                self.assertEqual(row["internal_transfer"], direction)
                self.assertIn("Giro interno fra depositi", row["excluded"])
                self.assertEqual(row["errors"], [])

    def test_unknown_or_unexecuted_orders_are_excluded(self):
        row = read(fund_cells("Switch", []))
        self.assertEqual(row["excluded"], "Operazione non supportata: Switch")
        row = read(subscription(status="Annullato"))
        self.assertEqual(row["excluded"], "Ordine non eseguito: Annullato")

    def test_a_fund_in_another_currency_is_not_guessed(self):
        data = [(x, y, "USD" if t == "EUR" else t) for x, y, t in subscription()]
        row = read(data)
        self.assertIn(
            "Fondo in valuta: caso non supportato automaticamente.", row["errors"]
        )


class FundImportTests(BrokerImportFixture):
    def setUp(self):
        super().setUp()
        self.fund = insert_instrument_card(
            {
                "primary_identifier": FUND_ISIN,
                "primary_identifier_type": "isin",
                "isin": FUND_ISIN,
                "instrument_type": "fund",
                "currency": "EUR",
                "name": "Fondo anonimo",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )["id"]

    def test_subscription_and_redemption_are_recorded_with_the_bank_tax(self):
        self.client.post(
            f"/api/accounts/{self.account}/movements",
            json={"movement_date": "2025-01-02", "amount": 20000},
        )
        # Le quote che il rimborso vende, comprate prima a mano.
        self.client.post(
            f"/api/portfolios/{self.portfolio}/transactions",
            json={
                "card_id": self.fund,
                "type": "buy",
                "trade_date": "2025-01-10",
                "quantity": 150.25,
                "price": 10,
            },
        )
        batch = self.upload(pdf(subscription()), "sottoscrizione.pdf")
        batch = self.upload(pdf(redemption()), "rimborso.pdf", batch)
        preview = self.preview(batch)
        self.assertEqual(
            [r["status"] for r in preview["rows"]],
            ["ready", "ready"],
            [r["errors"] for r in preview["rows"]],
        )
        result = self.commit(batch, preview)
        self.assertEqual(result.status_code, 200, result.text)
        sale = next(t for t in self.transactions() if t["type"] == "sell")
        self.assertEqual((sale["taxable_share"], sale["generated_loss"]), (96.215, 2.6))
        self.assertEqual(sale["tax_source"], "document")
        self.assertAlmostEqual(sale["amount_eur"], 1706.75)
        buy = next(
            t
            for t in self.transactions()
            if t["type"] == "buy" and t["quantity"] == 79.75
        )
        self.assertIsNone(buy["taxable_share"])
        self.assertAlmostEqual(buy["amount_eur"], -10007.65)

    def test_the_document_fields_are_kept_only_where_they_mean_something(self):
        url = f"/api/portfolios/{self.portfolio}/transactions"
        base = {
            "card_id": self.fund,
            "trade_date": "2025-02-04",
            "quantity": 10,
            "price": 10,
        }
        buy = self.client.post(
            url, json={**base, "type": "buy", "taxable_share": 50, "generated_loss": 1}
        ).json()
        self.assertEqual((buy["taxable_share"], buy["generated_loss"]), (None, None))
        sale = self.client.post(
            url,
            json={
                **base,
                "type": "sell",
                "trade_date": "2025-02-05",
                "taxable_share": 50,
            },
        ).json()
        self.assertEqual(sale["taxable_share"], 50)
        # Una modifica di altri campi li conserva.
        edited = self.client.patch(
            f"{url}/{sale['id']}", json={"note": "verificata"}
        ).json()
        self.assertEqual(edited["taxable_share"], 50)
        bad = self.client.post(url, json={**base, "type": "sell", "taxable_share": 101})
        self.assertEqual(bad.status_code, 422)


if __name__ == "__main__":
    unittest.main()
