"""Il conto multivaluta: sezioni in valuta e operazioni regolate in valuta.

Una sezione è un conto figlio nella sua valuta. Un'operazione regolata in
dollari muove la sezione in dollari; il controvalore in euro, al cambio del
giorno, serve a rendimento e fisco.
"""

from _broker_import_support import (
    USD_BOND_ISIN,
    BrokerImportFixture,
    pdf,
    usd_coupon_cells,
)
from _data_support import dated_prices
from app.db.instrument_cards import insert_instrument_card
from app.services.fx import fx_symbol
from app.services.imports.parsers import parse_document

#: Euro per un dollaro, i giorni delle due cedole e di oggi nei test.
RATES = {"2024-02-15": 0.92, "2024-08-15": 0.90, "2026-01-05": 0.85}


class CurrencySectionFixture(BrokerImportFixture):
    def setUp(self):
        super().setUp()
        dated_prices("yahoo", fx_symbol("USD"), RATES)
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

    def add_section(self, currency="USD", parent=None, **fields):
        return self.client.post(
            "/api/accounts",
            json={
                "name": f"Conto {currency}",
                "currency": currency,
                "parent_account_id": parent or self.account,
                **fields,
            },
        )

    def balance(self, account_id):
        return self.client.get(f"/api/accounts/{account_id}").json()["balance"]

    def coupon(self, **fields):
        return self.client.post(
            f"/api/portfolios/{self.portfolio}/transactions",
            json={
                "card_id": self.usd_card,
                "type": "dividend",
                "trade_date": "2024-02-15",
                "amount": 137.5,
                "tax": 17.19,
                "tax_currency": "USD",
                "tax_source": "document",
                "settlement_currency": "USD",
                **fields,
            },
            headers=self.headers(),
        )


class SectionRulesTests(CurrencySectionFixture):
    def test_a_section_is_a_child_account_in_its_own_currency(self):
        response = self.add_section(opening_balance=500)
        self.assertEqual(response.status_code, 200, response.text)
        section = response.json()
        self.assertEqual(section["parent_account_id"], self.account)
        self.assertEqual(section["currency"], "USD")
        self.assertEqual(section["balance"], 500)

    def test_one_section_per_currency_one_level_and_never_the_parent_currency(self):
        section = self.add_section().json()["id"]
        self.assertEqual(self.add_section().status_code, 400)
        self.assertEqual(self.add_section("EUR").status_code, 400)
        self.assertEqual(self.add_section("CHF", parent=section).status_code, 400)
        self.assertEqual(self.add_section("CHF").status_code, 200)

    def test_the_parent_waits_for_its_sections_and_a_section_keeps_its_currency(self):
        section = self.add_section().json()["id"]
        patched = self.client.patch(
            f"/api/accounts/{section}", json={"currency": "GBP"}
        )
        self.assertEqual(patched.status_code, 400)
        self.client.patch(
            f"/api/portfolios/{self.portfolio}", json={"account_id": None}
        )
        self.assertEqual(
            self.client.delete(f"/api/accounts/{self.account}").status_code, 400
        )
        self.assertEqual(
            self.client.delete(f"/api/accounts/{section}").status_code, 204
        )
        self.assertEqual(
            self.client.delete(f"/api/accounts/{self.account}").status_code, 204
        )

    def test_a_portfolio_links_to_the_main_account_not_to_a_section(self):
        section = self.add_section().json()["id"]
        response = self.client.patch(
            f"/api/portfolios/{self.portfolio}", json={"account_id": section}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("conto principale", response.text)


class SettlementTests(CurrencySectionFixture):
    def test_a_coupon_settled_in_dollars_moves_the_dollar_section(self):
        section = self.add_section().json()["id"]
        response = self.coupon()
        self.assertEqual(response.status_code, 200, response.text)
        recorded = response.json()
        self.assertEqual(recorded["settlement_currency"], "USD")
        self.assertEqual(recorded["settlement_amount"], 120.31)
        # Il controvalore in euro al cambio del giorno, per rendimento e fisco.
        self.assertAlmostEqual(recorded["fx_rate"], 0.92)
        self.assertAlmostEqual(recorded["amount_eur"], round(120.31 * 0.92, 2))
        self.assertEqual(self.balance(self.account), 10000)
        self.assertEqual(self.balance(section), 120.31)
        [movement] = self.client.get(f"/api/accounts/{section}/movements").json()[
            "results"
        ]
        self.assertEqual((movement["amount"], movement["tax"]), (120.31, 17.19))
        self.assertEqual(movement["gross"], 137.5)

    def test_without_the_section_the_operation_is_refused(self):
        response = self.coupon()
        self.assertEqual(response.status_code, 400)
        self.assertIn("sezione in USD", response.text)
        self.assertEqual(self.transactions(), [])

    def test_fees_charged_in_euro_cannot_ride_a_dollar_settlement(self):
        self.add_section()
        response = self.coupon(fees=2, fees_currency="EUR")
        self.assertEqual(response.status_code, 400)
        self.assertIn("vanno in USD", response.text)

    def test_only_euro_or_the_card_currency(self):
        self.add_section("CHF")
        response = self.coupon(settlement_currency="CHF")
        self.assertEqual(response.status_code, 400)

    def test_a_dollar_buy_and_the_switch_back_to_euro(self):
        section = self.add_section(opening_balance=10000).json()["id"]
        response = self.client.post(
            f"/api/portfolios/{self.portfolio}/transactions",
            json={
                "card_id": self.usd_card,
                "type": "buy",
                "trade_date": "2024-02-15",
                "quantity": 5000,
                "price": 98,
                "accrued_interest": 10,
                "fees": 5,
                "fees_currency": "USD",
                "settlement_currency": "USD",
            },
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        bought = response.json()
        self.assertEqual(bought["settlement_amount"], -(4900 + 10 + 5))
        self.assertEqual(self.balance(section), 10000 - 4915)
        # Regolata in euro: il movimento torna sul conto principale.
        response = self.client.patch(
            f"/api/portfolios/{self.portfolio}/transactions/{bought['id']}",
            json={"settlement_currency": "EUR"},
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["settlement_amount"])
        self.assertEqual(self.balance(section), 10000)
        self.assertAlmostEqual(
            self.balance(self.account), 10000 - round(4915 * 0.92, 2)
        )

    def test_undo_and_redo_restore_the_section_movement(self):
        section = self.add_section().json()["id"]
        self.assertEqual(self.coupon().status_code, 200)
        self.run_command("undo")
        self.assertEqual(self.balance(section), 0)
        self.run_command("redo")
        self.assertEqual(self.balance(section), 120.31)

    def test_the_portfolio_cash_counts_the_section_at_todays_rate(self):
        self.add_section(opening_balance=1000)
        cash = self.client.get(f"/api/portfolios/{self.portfolio}/performance").json()[
            "cash_value"
        ]
        self.assertAlmostEqual(cash, 10000 + 1000 * 0.85, places=2)
        parts = self.client.get(f"/api/portfolios/{self.portfolio}/performance").json()[
            "cash_currencies"
        ]
        self.assertEqual(
            [(p["currency"], p["balance"], p["value_eur"]) for p in parts],
            [("EUR", 10000, 10000), ("USD", 1000, 850)],
        )


class SettledCouponImportTests(CurrencySectionFixture):
    def test_the_reader_keeps_dollars_when_there_is_no_rate(self):
        [row] = parse_document("cedola.pdf", pdf(usd_coupon_cells()))
        self.assertEqual(row["errors"], [])
        self.assertEqual((row["currency"], row["total"]), ("USD", 120.31))
        payload = row["payload"]
        self.assertEqual(payload["settlement_currency"], "USD")
        self.assertEqual(
            (payload["fees_currency"], payload["tax_currency"]), ("USD", "USD")
        )
        self.assertEqual((payload["amount"], payload["tax"]), (137.5, 17.19))
        self.assertEqual(payload["fx_rate"], 1)

    def test_a_rate_on_the_coupon_still_means_the_euro_account(self):
        [row] = parse_document("cedola.pdf", pdf(usd_coupon_cells(fx="1,08000")))
        self.assertEqual(row["errors"], [])
        self.assertNotIn("settlement_currency", row["payload"])
        self.assertEqual(row["total"], round(120.31 / 1.08, 2))

    def test_without_the_section_the_row_asks_for_it(self):
        batch = self.upload(pdf(usd_coupon_cells()), "cedola.pdf")
        [row] = self.preview(batch)["rows"]
        self.assertEqual(row["status"], "incomplete")
        self.assertTrue(
            any("sezione in USD" in e for e in row["errors"]), row["errors"]
        )

    def test_the_coupon_lands_on_the_dollar_section(self):
        section = self.add_section().json()["id"]
        batch = self.upload(pdf(usd_coupon_cells()), "cedola.pdf")
        [row] = self.preview(batch)["rows"]
        self.assertEqual(row["errors"], [])
        self.assertEqual(row["status"], "ready")
        self.assertEqual((row["cash_amount"], row["cash_currency"]), (120.31, "USD"))
        self.assertEqual(self.commit(batch).status_code, 200)
        [recorded] = self.transactions()
        self.assertEqual(recorded["settlement_amount"], 120.31)
        self.assertEqual(self.balance(section), 120.31)
        self.assertEqual(self.balance(self.account), 10000)
        # Lo stesso documento di nuovo: riconosciuto, non si registra due volte.
        again = self.upload(pdf(usd_coupon_cells()), "cedola-bis.pdf")
        [row] = self.preview(again)["rows"]
        self.assertEqual(row["status"], "imported", row["errors"])
        self.run_command("undo")
        self.assertEqual(self.balance(section), 0)
        self.run_command("redo")
        self.assertEqual(self.balance(section), 120.31)


class CurrencyExchangeTests(CurrencySectionFixture):
    def exchange(self, section, amount=1000, credited=1085.3):
        return self.client.post(
            "/api/accounts/transfers",
            json={
                "from_account_id": self.account,
                "to_account_id": section,
                "movement_date": "2024-02-01",
                "amount": amount,
                "target_amount": credited,
            },
            headers=self.headers(),
        )

    def test_euro_to_dollars_with_the_bank_amounts_and_undo(self):
        section = self.add_section().json()["id"]
        response = self.exchange(section)
        self.assertEqual(response.status_code, 200, response.text)
        group = response.json()["transfer_group"]
        self.assertEqual(
            (self.balance(self.account), self.balance(section)), (9000, 1085.3)
        )
        self.run_command("undo")
        self.assertEqual(
            (self.balance(self.account), self.balance(section)), (10000, 0)
        )
        self.run_command("redo")
        self.assertEqual(self.balance(section), 1085.3)
        deleted = self.client.delete(
            f"/api/accounts/transfers/{group}", headers=self.headers()
        )
        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertEqual(
            (self.balance(self.account), self.balance(section)), (10000, 0)
        )
        self.run_command("undo")
        self.assertEqual(self.balance(section), 1085.3)


class CurrencyHoldingTests(CurrencySectionFixture):
    def test_seven_working_days_over_the_threshold_at_the_january_rate(self):
        dated_prices("yahoo", fx_symbol("USD"), {"2023-12-29": 0.90})
        section = self.add_section().json()["id"]
        # 60.000 USD × 0,90 = 54.000 € dal 1° al 9 febbraio 2024 (7 giorni lavorativi).
        for day, amount in (("2024-02-01", 60000), ("2024-02-09", -60000)):
            self.client.post(
                f"/api/accounts/{section}/movements",
                json={"movement_date": day, "amount": amount},
                headers=self.headers(),
            )
        holding = self.client.get("/api/accounts/currency-holding").json()
        [year] = [y for y in holding["years"] if y["year"] == 2024]
        self.assertEqual(year["rates"], {"USD": 0.9})
        self.assertEqual(year["longest_run_days"], 6)
        self.assertFalse(year["exceeded"])
        self.client.post(
            f"/api/accounts/{section}/movements",
            json={"movement_date": "2024-02-09", "amount": 60000},
            headers=self.headers(),
        )
        holding = self.client.get("/api/accounts/currency-holding").json()
        [year] = [y for y in holding["years"] if y["year"] == 2024]
        self.assertTrue(year["exceeded"])
        self.assertEqual(
            (year["exceeded_from"], year["exceeded_on"]), ("2024-02-01", "2024-02-09")
        )
