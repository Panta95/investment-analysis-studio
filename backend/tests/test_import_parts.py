"""Explicit addition of partial fills sharing the broker execution reference."""

from _broker_import_support import (
    BrokerImportFixture,
    cells,
    negative_cells,
    partial_cells,
    pdf,
)


def second_cells():
    return partial_cells(reference="TRANS-ANONIMO", time="11:00:07")


class SameReferencePartsTests(BrokerImportFixture):
    def aggregate(self, batch, row=None, *, preview=None):
        p = preview or self.preview(batch)
        row = row or next(r for r in reversed(p["rows"]) if r["review"]["aggregations"])
        option = row["review"]["aggregations"][0]
        return self.client.patch(
            f"/api/import-rows/{row['id']}",
            json={
                "version": row["version"],
                "preview_token": p["preview_token"],
                "target_id": option["target_id"],
                "decision": {
                    "action": "aggregate_parts",
                    "documents": option["documents"],
                    "comparison_row_id": option["comparison_row_id"],
                },
            },
        )

    def pair(self, first=None, second=None, commit_first=False):
        batch = self.upload(pdf(first or cells()), "same.pdf")
        if commit_first:
            self.assertEqual(self.commit(batch).status_code, 200)
        self.upload(pdf(second or second_cells()), "same.pdf", batch)
        return batch

    def test_equal_price_and_time_add_quantities_only_after_explicit_choice(self):
        def document(quantity, total):
            changes = {
                "53,000": quantity,
                "28,06000": "149,69380",
                "2,95 EUR": "0,00 EUR",
                "1490,13 EUR": total,
            }
            return [(x, y, changes.get(t, t)) for x, y, t in cells()]

        batch = self.pair(
            document("53,000", "7933,77 EUR"), document("47,000", "7035,61 EUR")
        )
        self.assertFalse(self.ready(batch))
        preview = self.preview(batch)
        proposal = preview["rows"][-1]["review"]["aggregations"][0]["preview"]
        self.assertEqual(proposal["quantity"], 100)
        self.assertEqual(proposal["price"], 149.6938)
        result = self.aggregate(batch)
        self.assertEqual(result.status_code, 200, result.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertEqual(row["cash_amount"], -14969.38)
        parts = row["source"]["order_executions"]
        self.assertEqual(len(parts), 2)
        self.assertEqual(len({p["broker_id"] for p in parts}), 1)
        self.assertEqual(len({p["execution_part_id"] for p in parts}), 2)
        self.assertEqual(self.commit(batch, rows=[row]).status_code, 200)
        self.assertEqual(len(self.transactions()), 1)
        self.assertEqual(self.transactions()[0]["price"], 149.6938)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.transactions(), [])
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(self.transactions()[0]["amount_eur"], -14969.38)

    def test_weighted_price_costs_and_reuploads_do_not_duplicate_parts(self):
        batch = self.pair()
        self.assertEqual(self.aggregate(batch).status_code, 200)
        (row,) = self.ready(batch)
        self.assertAlmostEqual(row["payload"]["price"], 28.0788)
        self.assertEqual(row["payload"]["fees"], 5.9)
        self.upload(pdf(second_cells() + [(40, 450, "Rigenerato")]), "copy.pdf", batch)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertEqual(self.commit(batch, rows=[row]).status_code, 200)
        later = self.upload(pdf(cells() + [(40, 450, "Altra copia")]), "again.pdf")
        (row,) = self.preview(later)["rows"]
        self.assertEqual(row["status"], "already_recorded", row["errors"])
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertFalse(row["review"]["aggregations"])

    def test_new_part_updates_existing_transaction_on_commit(self):
        batch = self.pair(commit_first=True)
        tx = self.transactions()[0]
        response = self.aggregate(batch)
        self.assertEqual(response.status_code, 200, response.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["target_id"], tx["id"])
        self.assertEqual(self.transactions()[0]["quantity"], 53)
        self.assertAlmostEqual(row["cash_change"], -1323.65)
        self.assertEqual(self.commit(batch, rows=[row]).status_code, 200)
        self.assertEqual(self.transactions()[0]["quantity"], 100)
        self.assertEqual(self.transactions()[0]["id"], tx["id"])
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.transactions()[0]["quantity"], 53)
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(self.transactions()[0]["quantity"], 100)

    def test_third_same_reference_needs_confirmation_and_preserves_previous_parts(self):
        batch = self.pair()
        self.assertEqual(self.aggregate(batch).status_code, 200)
        third = [
            (x, y, {"47,000": "10,000", "1323,65 EUR": "283,95 EUR"}.get(t, t))
            for x, y, t in second_cells()
        ]
        self.upload(pdf(third), "third.pdf", batch)
        self.assertFalse(self.ready(batch))
        response = self.aggregate(batch)
        self.assertEqual(response.status_code, 200, response.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 110)
        self.assertEqual(len(row["source"]["order_executions"]), 3)
        self.upload(pdf(partial_cells(reference="DIFFERENT")), "fourth.pdf", batch)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 157)
        self.assertEqual(len(row["source"]["order_executions"]), 4)

    def test_correcting_one_tranche_does_not_replace_its_sibling(self):
        batch = self.pair()
        self.assertEqual(self.aggregate(batch).status_code, 200)
        (row,) = self.ready(batch)
        origin = next(o for o in row["origins"] if o["extracted"]["quantity"] == 53)
        response = self.decide(
            batch, row, "manual", document=origin, fields={"price": 28.05, "fees": 3.48}
        )
        self.assertEqual(response.status_code, 200, response.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertAlmostEqual(row["payload"]["price"], 28.0735)
        self.assertEqual(row["cash_amount"], -2813.78)
        self.upload(pdf(cells() + [(40, 450, "Copia")]), "old.pdf", batch)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertAlmostEqual(row["payload"]["price"], 28.0735)

    def test_negative_rateo_is_summed_with_its_sign(self):
        self.bond()
        batch = self.pair(negative_cells(), cells(bond=True))
        result = self.aggregate(batch)
        self.assertEqual(result.status_code, 200, result.text)
        (row,) = self.ready(batch)
        self.assertEqual(row["payload"]["accrued_interest"], -9.19)
        self.assertEqual(row["cash_amount"], -25930.61)

    def test_stale_or_unrelated_pair_is_rejected(self):
        batch = self.pair()
        p = self.preview(batch)
        self.edit(p["rows"][0], fields={"note": "Modificato"})
        self.assertEqual(self.aggregate(batch, preview=p).status_code, 409)
        p = self.preview(batch)
        row = p["rows"][-1]
        response = self.client.patch(
            f"/api/import-rows/{row['id']}",
            json={
                "version": row["version"],
                "preview_token": p["preview_token"],
                "decision": {
                    "action": "aggregate_parts",
                    "documents": [
                        {"document_id": "other", "locator": "pagina 1"},
                        {"document_id": "another", "locator": "pagina 1"},
                    ],
                },
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_same_ref_different_order_cannot_be_added(self):
        other = [
            (x, y, "OTHER-ORDER" if t == "ORDER-ANONIMO" else t)
            for x, y, t in second_cells()
        ]
        batch = self.pair(second=other)
        self.assertTrue(
            all(not r["review"]["aggregations"] for r in self.preview(batch)["rows"])
        )
