"""Review choices must match the source the user actually selected."""

import csv
from io import StringIO

from _broker_import_support import (
    BrokerImportFixture,
    cells,
    negative_cells,
    partial_cells,
    pdf,
)


def corrected_cells():
    changes = {"28,06000": "28,10000", "1490,13 EUR": "1492,25 EUR"}
    return [(x, y, changes.get(t, t)) for x, y, t in cells()]


class ImportReviewTests(BrokerImportFixture):
    def test_negative_settlement_screenshot_cash_history_and_export(self):
        self.bond()
        batch = self.upload(pdf(negative_cells()), "negative.pdf")
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["accrued_interest"], -22.19)
        self.assertEqual(row["cash_amount"], -23894.76)
        self.assertEqual(self.commit(batch).status_code, 200)
        (tx,) = self.transactions()
        self.assertEqual(tx["accrued_interest"], -22.19)
        self.assertEqual(tx["amount_eur"], -23894.76)
        exported = self.client.get(
            f"/api/portfolios/{self.portfolio}/transactions/export"
        )
        (exported_row,) = list(
            csv.DictReader(StringIO(exported.content.decode("utf-8-sig")))
        )
        self.assertEqual(float(exported_row["rateo"]), -22.19)
        performance = self.client.get(
            f"/api/portfolios/{self.portfolio}/performance"
        ).json()
        self.assertEqual(performance["totals"]["accrued_interest"], -22.19)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.transactions(), [])
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(self.transactions()[0]["amount_eur"], -23894.76)

    def test_positive_and_negative_fills_aggregate(self):
        self.bond()
        batch = self.upload(pdf(negative_cells()), "one.pdf")
        second = [
            (x, y, "SECOND" if t == "TRANS-ANONIMO" else t)
            for x, y, t in cells(bond=True)
        ]
        self.upload(pdf(second), "two.pdf", batch)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 27000)
        self.assertEqual(row["payload"]["accrued_interest"], -9.19)
        self.assertEqual(row["cash_amount"], -25930.61)
        self.assertEqual(self.commit(batch, rows=[row]).status_code, 200)

    def test_either_pdf_can_be_chosen_and_choice_survives_new_fills(self):
        for use_new in (False, True):
            with self.subTest(use_new=use_new):
                # Each subcase gets a separate portfolio to avoid known sources.
                self.portfolio = self.client.post(
                    "/api/portfolios",
                    json={"name": "Scelta", "kind": "real", "account_id": self.account},
                ).json()["id"]
                self.path = f"/api/portfolios/{self.portfolio}/imports"
                batch = self.upload(pdf(cells()), "same.pdf")
                self.upload(pdf(corrected_cells()), "same.pdf", batch)
                p = self.preview(batch)
                original, incoming = p["rows"]
                chosen = incoming["origins"][0] if use_new else original["origins"][0]
                result = self.decide(
                    batch,
                    incoming,
                    "use_document",
                    document=chosen,
                    donor=original["id"],
                )
                self.assertEqual(result.status_code, 200, result.text)
                (row,) = self.ready(batch)
                self.assertEqual(row["payload"]["price"], 28.1 if use_new else 28.06)
                self.upload(
                    pdf(corrected_cells() + [(40, 450, "Copia")]), "copy.pdf", batch
                )
                (row,) = self.ready(batch)
                self.assertEqual(row["payload"]["price"], 28.1 if use_new else 28.06)
                self.upload(pdf(partial_cells()), "second.pdf", batch)
                (row,) = self.ready(batch)
                self.assertEqual(row["payload"]["quantity"], 100)
                self.assertAlmostEqual(
                    row["payload"]["price"], 28.1 if use_new else 28.0788
                )
                self.upload(
                    pdf(cells() + [(40, 450, "Rigenerato")]), "again.pdf", batch
                )
                (row,) = self.ready(batch)
                self.assertEqual(row["payload"]["quantity"], 100)
                self.assertAlmostEqual(
                    row["payload"]["price"], 28.1 if use_new else 28.0788
                )

    def test_select_constituent_keeps_rest_of_aggregate(self):
        batch = self.upload(pdf(cells()), "one.pdf")
        self.upload(pdf(partial_cells()), "two.pdf", batch)
        self.upload(pdf(corrected_cells()), "corrected.pdf", batch)
        rows = self.preview(batch)["rows"]
        incoming = rows[-1]
        result = self.decide(
            batch,
            incoming,
            "use_document",
            document=incoming["origins"][0],
            donor=rows[0]["id"],
        )
        self.assertEqual(result.status_code, 200, result.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertAlmostEqual(row["payload"]["price"], 28.1)
        self.assertEqual(len(row["origins"]), 3)

    def test_keep_existing_changes_neither_transaction_nor_cash(self):
        first = self.upload(pdf(cells()), "one.pdf")
        self.assertEqual(self.commit(first).status_code, 200)
        before = self.transactions()
        balance = self.client.get(f"/api/accounts/{self.account}").json()["balance"]
        later = self.upload(pdf(corrected_cells()), "different.pdf")
        (row,) = self.preview(later)["rows"]
        result = self.decide(later, row, "keep_existing", target=before[0]["id"])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.preview(later)["rows"][0]["status"], "already_recorded")
        self.assertEqual(
            self.preview(later)["rows"][0]["payload"]["tax_source"],
            before[0]["tax_source"],
        )
        self.assertEqual(self.transactions(), before)
        self.assertEqual(
            self.client.get(f"/api/accounts/{self.account}").json()["balance"], balance
        )
        self.assertEqual(self.commit(later).status_code, 409)

    def test_correcting_recorded_aggregate_preserves_other_fills_and_retries(self):
        batch = self.upload(pdf(cells()), "one.pdf")
        self.upload(pdf(partial_cells()), "two.pdf", batch)
        self.assertEqual(self.commit(batch, rows=self.ready(batch)).status_code, 200)
        tx = self.transactions()[0]
        later = self.upload(pdf(corrected_cells()), "corrected.pdf")
        (row,) = self.preview(later)["rows"]
        result = self.decide(
            later, row, "use_document", document=row["origins"][0], target=tx["id"]
        )
        self.assertEqual(result.status_code, 200, result.text)
        (row,) = self.ready(later)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertEqual(row["payload"]["price"], 28.1)
        self.assertEqual(self.transactions()[0]["price"], tx["price"])
        self.assertEqual(self.commit(later).status_code, 200)
        retry = self.upload(pdf(cells() + [(40, 450, "Copia")]), "old-copy.pdf")
        (row,) = self.preview(retry)["rows"]
        self.assertEqual(row["status"], "already_recorded", row["errors"])
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertEqual(row["payload"]["price"], 28.1)
        self.assertEqual(len(self.transactions()), 1)

    def test_stale_and_foreign_source_decisions_are_rejected(self):
        batch = self.upload(pdf(cells()), "one.pdf")
        self.upload(pdf(corrected_cells()), "two.pdf", batch)
        stale = self.preview(batch)
        row = stale["rows"][1]
        original = stale["rows"][0]
        self.edit(original, fields={"note": "Concorrenza"})
        response = self.decide(
            batch,
            row,
            "use_document",
            document=row["origins"][0],
            donor=original["id"],
            preview=stale,
        )
        self.assertEqual(response.status_code, 409)
        row = self.preview(batch)["rows"][1]
        response = self.decide(
            batch,
            row,
            "use_document",
            document={"document_id": "unrelated", "locator": "pagina 1"},
        )
        self.assertEqual(response.status_code, 400)
        response = self.decide(batch, row, "distinct")
        self.assertEqual(response.status_code, 400)

    def test_manual_single_execution_correction_is_aggregated(self):
        bad = [(x, y, "28,07000" if t == "28,06000" else t) for x, y, t in cells()]
        batch = self.upload(pdf(bad), "wrong.pdf")
        self.upload(pdf(partial_cells()), "second.pdf", batch)
        rows = self.preview(batch)["rows"]
        self.assertFalse(self.ready(batch))
        row = rows[0]
        original = row["origins"][0]
        result = self.decide(
            batch, row, "manual", document=original, fields={"price": 28.06}
        )
        self.assertEqual(result.status_code, 200, result.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertAlmostEqual(row["payload"]["price"], 28.0788)
        self.assertEqual(row["origins"][0]["extracted"]["payload"]["price"], 28.07)
        self.assertIn("price", row["overrides"])
        self.upload(pdf(partial_cells(reference="THIRD")), "third.pdf", batch)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 147)
        self.assertEqual(self.commit(batch, rows=[row]).status_code, 200)

    def test_later_fill_after_keep_existing_preserves_the_choice(self):
        batch = self.upload(pdf(cells()), "one.pdf")
        self.assertEqual(self.commit(batch).status_code, 200)
        tx = self.transactions()[0]
        later = self.upload(pdf(corrected_cells()), "changed.pdf")
        (row,) = self.preview(later)["rows"]
        self.assertEqual(
            self.decide(later, row, "keep_existing", target=tx["id"]).status_code, 200
        )
        self.upload(pdf(partial_cells()), "two.pdf", later)
        (row,) = self.ready(later)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertAlmostEqual(row["payload"]["price"], 28.0788)
        self.assertEqual(self.commit(later, rows=[row]).status_code, 200)
        self.assertEqual(len(self.transactions()), 1)

    def test_regular_api_accepts_signed_rateo_only_for_bonds(self):
        card = self.bond()
        tx_path = f"/api/portfolios/{self.portfolio}/transactions"
        data = {
            "card_id": card,
            "type": "buy",
            "trade_date": "2025-05-07",
            "quantity": 25000,
            "price": 95.64,
            "fees": 6.95,
            "accrued_interest": -22.19,
        }
        response = self.client.post(tx_path, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        tx = response.json()
        self.assertEqual(tx["amount_eur"], -23894.76)
        response = self.client.patch(
            f"{tx_path}/{tx['id']}", json={"accrued_interest": -10}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["amount_eur"], -23906.95)
        self.assertEqual(
            self.client.post(tx_path, json={**data, "card_id": self.card}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(tx_path, json={**data, "fees": -1}).status_code, 422
        )
        self.assertEqual(
            self.client.post(tx_path, json={**data, "tax": -1}).status_code, 422
        )

    def test_three_conflicting_documents_require_review_of_the_remaining_copy(self):
        batch = self.upload(pdf(cells()), "one.pdf")
        self.upload(pdf(corrected_cells()), "two.pdf", batch)
        third = [
            (x, y, {"28,10000": "28,20000", "1492,25 EUR": "1497,55 EUR"}.get(t, t))
            for x, y, t in corrected_cells()
        ]
        self.upload(pdf(third), "three.pdf", batch)
        rows = self.preview(batch)["rows"]
        first, second, incoming = rows
        result = self.decide(
            batch,
            incoming,
            "use_document",
            document=second["origins"][0],
            donor=second["id"],
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(self.ready(batch))
        incoming = self.preview(batch)["rows"][-1]
        self.assertEqual(incoming["payload"]["price"], 28.1)
        self.assertEqual(
            sum(d["needs_review"] for d in incoming["review"]["documents"]), 1
        )
        self.assertEqual(sum(d["accepted"] for d in incoming["review"]["documents"]), 1)
        result = self.decide(
            batch,
            incoming,
            "use_document",
            document=second["origins"][0],
            donor=first["id"],
        )
        self.assertEqual(result.status_code, 200, result.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["price"], 28.1)
        self.assertEqual(len(row["origins"]), 3)

    def test_negative_rateo_sale_and_dirty_quotation(self):
        card = self.bond()
        tx_path = f"/api/portfolios/{self.portfolio}/transactions"
        common = {
            "card_id": card,
            "trade_date": "2025-05-07",
            "quantity": 1000,
            "price": 100,
            "fees": 2,
            "accrued_interest": -10,
        }
        self.assertEqual(
            self.client.post(tx_path, json={**common, "type": "buy"}).status_code, 200
        )
        response = self.client.post(tx_path, json={**common, "type": "sell"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["amount_eur"], 988)
        from app.db.connection import get_connection

        with get_connection() as c:
            c.execute(
                "UPDATE instrument_cards SET quotation_mode='dirty' WHERE id=?", (card,)
            )
        response = self.client.post(tx_path, json={**common, "type": "buy"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["amount_eur"], -1002)
