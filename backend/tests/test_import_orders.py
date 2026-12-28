"""Order aggregation through the HTTP boundary, using isolated databases."""

from _broker_import_support import (
    BOND_ISIN,
    BrokerImportFixture,
    cells,
    partial_cells,
    pdf,
    trade_row,
    xlsx,
)
from app.db.instrument_cards import insert_instrument_card


class OrderImportTests(BrokerImportFixture):
    def pair(self, *, separate=False, commit_first=False):
        first = self.upload(pdf(cells()), "eseguito.pdf")
        if commit_first:
            self.assertEqual(self.commit(first).status_code, 200)
        second = self.upload(
            pdf(partial_cells()), "eseguito.pdf", None if separate else first
        )
        return first, second

    def active(self, batch):
        return [
            r
            for r in self.preview(batch)["rows"]
            if r["status"] in ("ready", "integration")
        ]

    def test_same_name_and_different_times_aggregate_with_originals(self):
        first, _ = self.pair()
        (row,) = self.active(first)
        self.assertEqual(
            [r["status"] for r in self.preview(first)["rows"]], ["ready", "merged"]
        )
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertAlmostEqual(row["payload"]["price"], 28.0788)
        self.assertEqual(row["payload"]["fees"], 5.9)
        self.assertEqual(row["source"]["total"], 2813.78)
        self.assertEqual(len(row["source"]["order_executions"]), 2)
        self.assertEqual(
            [o["extracted"]["payload"]["quantity"] for o in row["origins"]], [53, 47]
        )
        self.assertEqual(self.commit(first, rows=[row]).status_code, 200)
        (tx,) = self.transactions()
        self.assertAlmostEqual(tx["amount_eur"], -2813.78)
        self.assertEqual(
            self.client.get(f"/api/accounts/{self.account}").json()["balance"], 7186.22
        )

    def test_across_batches_and_three_fills(self):
        first, second = self.pair(separate=True)
        self.assertEqual(self.preview(first)["rows"][0]["status"], "merged")
        third = self.upload(
            pdf(partial_cells(reference="TRANS-THIRD", time="13:00:00")),
            "third.pdf",
            second,
        )
        (row,) = self.active(third)
        self.assertEqual(row["payload"]["quantity"], 147)
        self.assertAlmostEqual(row["payload"]["price"], (53 * 28.06 + 94 * 28.1) / 147)
        self.assertEqual(row["payload"]["fees"], 8.85)
        self.assertEqual(len(row["source"]["order_executions"]), 3)

    def test_later_fill_updates_only_on_commit_and_undo_redo(self):
        _first, second = self.pair(separate=True, commit_first=True)
        (original,) = self.transactions()
        (row,) = self.active(second)
        self.assertEqual(row["status"], "integration")
        self.assertEqual(row["target_id"], original["id"])
        self.assertAlmostEqual(row["cash_change"], -1323.65)
        self.assertEqual(original["quantity"], 53)
        self.assertEqual(self.commit(second, rows=[row]).status_code, 200)
        (updated,) = self.transactions()
        self.assertEqual(updated["id"], original["id"])
        self.assertEqual(updated["quantity"], 100)
        self.assertEqual(self.command("undo").status_code, 200)
        self.assertEqual(self.transactions()[0]["quantity"], 53)
        self.assertEqual(self.preview(second)["rows"][0]["status"], "integration")
        self.assertEqual(self.command("redo").status_code, 200)
        self.assertEqual(self.transactions()[0]["quantity"], 100)
        third = self.upload(pdf(partial_cells(reference="THIRD")), "third.pdf")
        self.assertEqual(self.active(third)[0]["payload"]["quantity"], 147)
        self.assertEqual(self.commit(third).status_code, 200)
        self.assertEqual(len(self.transactions()), 1)

    def test_regenerated_constituent_does_not_add_or_shrink(self):
        first, _ = self.pair()
        (row,) = self.active(first)
        self.assertEqual(self.commit(first, rows=[row]).status_code, 200)
        regenerated = pdf(cells() + [(40, 450, "Rigenerato")])
        second = self.upload(regenerated, "nuovo-nome.pdf")
        (row,) = self.preview(second)["rows"]
        self.assertEqual(row["status"], "already_recorded")
        self.assertEqual(row["payload"]["quantity"], 100)
        self.edit(row, target_id="new")
        self.assertEqual(self.commit(second).status_code, 409)
        self.assertEqual(self.transactions()[0]["quantity"], 100)

    def test_same_time_also_aggregates(self):
        first = self.upload(pdf(cells()), "one.pdf")
        self.upload(pdf(partial_cells(time="11:00:07")), "two.pdf", first)
        self.assertEqual(self.active(first)[0]["payload"]["quantity"], 100)

    def test_other_orders_and_days_stay_separate(self):
        first = self.upload(pdf(cells()), "one.pdf")
        self.upload(pdf(partial_cells(order="OTHER")), "two.pdf", first)
        self.upload(
            pdf(partial_cells(reference="THIRD", date="08/05/2025")), "three.pdf", first
        )
        self.assertEqual(len(self.active(first)), 3)
        self.assertTrue(
            all(not r["source"].get("order_executions") for r in self.active(first))
        )

    def test_conflicting_duplicate_inside_order_blocks(self):
        first, _ = self.pair()
        changed = partial_cells(reference="TRANS-ANONIMO")
        self.upload(pdf(changed), "contradiction.pdf", first)
        row = self.preview(first)["rows"][-1]
        self.assertEqual(row["status"], "incomplete")
        self.assertTrue(any("valori diversi" in e for e in row["errors"]))
        self.assertEqual(self.commit(first, rows=[row]).status_code, 409)

    def test_stale_preview_rejected_when_another_fill_arrives(self):
        first = self.upload(pdf(cells()), "one.pdf")
        old = self.preview(first)
        self.upload(pdf(partial_cells()), "two.pdf", first)
        self.assertEqual(self.commit(first, preview=old).status_code, 409)

    def test_originals_survive_attachment_and_donor_deletion(self):
        first, second = self.pair(separate=True)
        self.assertEqual(self.client.delete(f"/api/imports/{first}").status_code, 200)
        self.assertEqual(self.client.delete("/api/import-documents").status_code, 200)
        (row,) = self.active(second)
        self.assertEqual(len(row["origins"]), 2)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertEqual(self.commit(second).status_code, 200)

    def test_partial_excel_after_aggregate_cannot_insert_a_duplicate(self):
        first, _ = self.pair()
        self.assertEqual(self.commit(first, rows=self.active(first)).status_code, 200)
        later = self.upload(xlsx([trade_row()]))
        self.assertNotEqual(self.preview(later)["rows"][0]["status"], "ready")
        self.assertEqual(self.commit(later).status_code, 409)

    def test_edited_draft_requires_explicit_resolution(self):
        first = self.upload(pdf(cells()), "one.pdf")
        self.edit(self.preview(first)["rows"][0], fields={"price": 28.07})
        self.upload(pdf(partial_cells()), "two.pdf", first)
        row = self.preview(first)["rows"][0]
        self.assertEqual(row["status"], "incomplete")
        self.edit(row, resolution="pdf")
        (row,) = self.active(first)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertEqual(self.commit(first, rows=[row]).status_code, 200)

    def test_bonds_sum_nominal_and_accrued_interest(self):
        insert_instrument_card(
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
        )
        first = self.upload(pdf(cells(bond=True)), "bond1.pdf")
        second = [
            (
                x,
                y,
                {
                    "TRANS-ANONIMO": "SECOND",
                    "100,99500": "101,00500",
                    "2035,85 EUR": "2036,05 EUR",
                }.get(t, t),
            )
            for x, y, t in cells(bond=True)
        ]
        self.upload(pdf(second), "bond2.pdf", first)
        (row,) = self.active(first)
        self.assertEqual(row["payload"]["quantity"], 4000)
        self.assertEqual(row["payload"]["price"], 101)
        self.assertEqual(row["payload"]["accrued_interest"], 26)
        self.assertEqual(self.commit(first, rows=[row]).status_code, 200)
        self.assertEqual(self.transactions()[0]["amount_eur"], -4071.9)

    def test_sales_sum_proceeds_and_fees(self):
        first, _ = self.pair()
        self.assertEqual(self.commit(first, rows=self.active(first)).status_code, 200)
        sale1 = [
            (
                x,
                y,
                {
                    "ORDER-ANONIMO": "SELL",
                    "TRANS-ANONIMO": "SELL-1",
                    "07/05/2025 11:00:07": "08/05/2025 11:00:07",
                }.get(t, t),
            )
            for x, y, t in cells("sell")
        ]
        sale2 = [
            (
                x,
                y,
                {
                    "SELL-1": "SELL-2",
                    "99,64000": "99,65000",
                    "2287,37 EUR": "2287,60 EUR",
                }.get(t, t),
            )
            for x, y, t in sale1
        ]
        sale = self.upload(pdf(sale1), "sale1.pdf")
        self.upload(pdf(sale2), "sale2.pdf", sale)
        (row,) = self.active(sale)
        self.assertEqual(row["payload"]["quantity"], 46)
        self.assertAlmostEqual(row["payload"]["price"], 99.645)
        self.assertEqual(row["payload"]["fees"], 8.7)
        self.assertEqual(self.commit(sale, rows=[row]).status_code, 200)
        self.assertEqual(len(self.transactions()), 2)
        self.assertEqual(
            next(t for t in self.transactions() if t["type"] == "sell")["amount_eur"],
            4574.97,
        )

    def test_each_execution_is_validated_even_when_errors_cancel_out(self):
        wrong1 = [
            (x, y, "1491,13 EUR" if t == "1490,13 EUR" else t) for x, y, t in cells()
        ]
        wrong2 = [
            (x, y, "1322,65 EUR" if t == "1323,65 EUR" else t)
            for x, y, t in partial_cells()
        ]
        first = self.upload(pdf(wrong1), "one.pdf")
        self.upload(pdf(wrong2), "two.pdf", first)
        row = self.preview(first)["rows"][0]
        self.assertEqual(row["status"], "incomplete")
        self.assertTrue(any("un eseguito" in e for e in row["errors"]))
        self.assertEqual(self.commit(first, rows=[row]).status_code, 409)

    def test_individual_settlement_rounding_is_preserved(self):
        # Three gross amounts of 1.004 settle at 1.00 each, not 3.01.
        batch = None
        for index in range(3):
            changes = {
                "TRANS-ANONIMO": f"ROUND-{index}",
                "53,000": "1,000",
                "28,06000": "1,00400",
                "2,95 EUR": "0,00 EUR",
                "1490,13 EUR": "1,00 EUR",
            }
            batch = self.upload(
                pdf([(x, y, changes.get(t, t)) for x, y, t in cells()]),
                f"round{index}.pdf",
                batch,
            )
        (row,) = self.active(batch)
        self.assertEqual(row["cash_amount"], -3)
        self.assertEqual(row["payload"]["price"], 1.004)
        self.assertEqual(self.commit(batch, rows=[row]).status_code, 200)
        self.assertEqual(self.transactions()[0]["amount_eur"], -3)

    def test_changed_target_needs_fresh_review_and_keeps_note(self):
        first = self.upload(pdf(cells()), "one.pdf")
        self.assertEqual(self.commit(first).status_code, 200)
        (tx,) = self.transactions()
        result = self.client.patch(
            f"/api/portfolios/{self.portfolio}/transactions/{tx['id']}",
            json={"note": "Nota manuale", "price": 28.07},
        )
        self.assertEqual(result.status_code, 200, result.text)
        later = self.upload(pdf(partial_cells()), "two.pdf")
        (row,) = self.preview(later)["rows"]
        self.assertEqual(row["status"], "incomplete")
        self.assertEqual(row["payload"]["note"], "Nota manuale")
        self.edit(row, target_id=tx["id"], resolution="pdf")
        self.assertEqual(self.commit(later).status_code, 200)
        self.assertEqual(self.transactions()[0]["note"], "Nota manuale")
        third = self.upload(pdf(partial_cells(reference="THIRD")), "three.pdf")
        old = self.preview(third)
        self.client.patch(
            f"/api/portfolios/{self.portfolio}/transactions/{tx['id']}",
            json={"note": "Nota concorrente"},
        )
        self.assertEqual(self.commit(third, preview=old).status_code, 409)

    def test_regenerated_pdf_before_commit_counts_once(self):
        first, _ = self.pair()
        self.upload(
            pdf(partial_cells() + [(40, 450, "Rigenerato")]), "again.pdf", first
        )
        (row,) = self.active(first)
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertEqual(len(row["origins"]), 3)
        self.assertEqual(self.commit(first, rows=[row]).status_code, 200)

    def test_cumulative_excel_for_whole_order_is_already_recorded(self):
        first, _ = self.pair()
        self.assertEqual(self.commit(first, rows=self.active(first)).status_code, 200)
        later = self.upload(
            xlsx([trade_row(quantity="100,00", total="2813,78", fees="5,90")])
        )
        self.assertEqual(self.preview(later)["rows"][0]["status"], "already_recorded")

    def test_other_order_with_same_day_and_quantity_is_not_a_duplicate(self):
        first, _ = self.pair()
        self.assertEqual(self.commit(first, rows=self.active(first)).status_code, 200)
        other = {(190, 330): "ORDER-ALTRO", (190, 340): "ALTRO-1"}
        later = self.upload(
            pdf([(x, y, other.get((x, y), t)) for x, y, t in cells()]), "altro-1.pdf"
        )
        self.upload(
            pdf(partial_cells(order="ORDER-ALTRO", reference="ALTRO-2")),
            "altro-2.pdf",
            later,
        )
        (row,) = self.active(later)
        self.assertEqual(row["status"], "ready")
        self.assertEqual(row["payload"]["quantity"], 100)
        self.assertEqual(row["candidates"], [])
        self.assertEqual(self.commit(later, rows=[row]).status_code, 200)
        self.assertEqual([t["quantity"] for t in self.transactions()], [100, 100])

    def test_recorded_refs_are_shown_and_unreferenced_rows_stay_duplicates(self):
        first, _ = self.pair()
        self.assertEqual(self.commit(first, rows=self.active(first)).status_code, 200)
        # Same execution regenerated with another order number: refs overlap.
        changed = pdf(
            [
                (x, y, "ORDER-NUOVO" if t == "ORDER-ANONIMO" else t)
                for x, y, t in cells()
            ]
        )
        later = self.upload(changed, "rinominato.pdf")
        (row,) = self.preview(later)["rows"]
        self.assertNotEqual(row["status"], "ready")
        (tx,) = row["review"]["transactions"]
        self.assertEqual(tx["broker_order"], "ORDER-ANONIMO")
        self.assertEqual(tx["broker_id"], "TRANS-ANONIMO, TRANS-SECONDO")
        # An Excel without references keeps the conservative comparison.
        excel = self.upload(
            xlsx([trade_row(quantity="100,00", total="2813,79", fees="5,90")])
        )
        self.assertNotIn(self.preview(excel)["rows"][0]["status"], ("ready",))

    def test_same_order_in_another_portfolio_does_not_merge(self):
        first = self.upload(pdf(cells()), "one.pdf")
        another = self.client.post(
            "/api/portfolios",
            json={"name": "Altro", "kind": "real", "account_id": self.account},
        ).json()["id"]
        self.path = f"/api/portfolios/{another}/imports"
        second = self.upload(pdf(partial_cells()), "two.pdf")
        self.assertEqual(self.active(first)[0]["payload"]["quantity"], 53)
        self.assertEqual(self.active(second)[0]["payload"]["quantity"], 47)

    def test_draft_note_survives_addition_in_another_batch(self):
        first = self.upload(pdf(cells()), "one.pdf")
        self.edit(self.preview(first)["rows"][0], fields={"note": "Nota dell’ordine"})
        later = self.upload(pdf(partial_cells()), "two.pdf")
        self.assertEqual(self.active(later)[0]["payload"]["note"], "Nota dell’ordine")

    def test_distinct_references_with_identical_values_are_both_counted(self):
        first = self.upload(pdf(cells()), "one.pdf")
        second = [
            (x, y, "SECOND" if t == "TRANS-ANONIMO" else t) for x, y, t in cells()
        ]
        self.upload(pdf(second), "two.pdf", first)
        (row,) = self.active(first)
        self.assertEqual(row["payload"]["quantity"], 106)
        self.assertEqual(row["payload"]["price"], 28.06)
        self.assertEqual(row["payload"]["fees"], 5.9)

    def test_absent_order_reference_does_not_group(self):
        first = self.upload(
            pdf([(x, y, "-" if t == "ORDER-ANONIMO" else t) for x, y, t in cells()]),
            "one.pdf",
        )
        self.upload(pdf(partial_cells(order="-")), "two.pdf", first)
        self.assertEqual(len(self.active(first)), 2)
