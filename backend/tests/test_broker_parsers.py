import unittest

from _broker_import_support import (
    FUND_HEADERS,
    ISIN,
    cells,
    compact_trade_cells,
    directa_cells,
    directa_lines,
    form_pdf,
    pdf,
    trade_row,
    xlsx,
)
from app.services.errors import ServiceError
from app.services.imports.parsers import HEADERS, number, parse_document


class BrokerParserTests(unittest.TestCase):
    def test_excel_fund_columns_normalize_headers_and_operation_whitespace(self):
        headers = [f"  {h.upper().replace(' ', chr(10))}  " for h in FUND_HEADERS]
        values = trade_row()[:11] + ["6,95", None, " ", None]
        values[2] = " Compravendita \n titoli "
        # Include an unrelated column and move every recognized column.
        headers.append("Note")
        values.append("Informazione aggiuntiva")
        row = parse_document("funds.xlsx", xlsx([values[::-1]], headers[::-1]))[0]
        self.assertFalse(row["errors"])
        self.assertIsNone(row["excluded"])
        self.assertEqual(row["type"], "buy")
        self.assertEqual(row["quantity"], 53)
        self.assertEqual(row["total"], 1490.13)
        self.assertEqual(row["payload"]["fees"], 6.95)
        self.assertEqual(row["details"]["Descrizione"], values[2])
        self.assertEqual(row["details"][FUND_HEADERS[11]], "6,95")
        self.assertIsNone(row["details"]["Commissioni amministrato"])

    def test_excel_sums_all_costs_and_accepts_blank_or_absent_optional_fees(self):
        for costs, expected in [
            (["6,95", 1.05, "0,50", "1,50"], 10),
            (["0,10", "0,20", None, None], 0.3),
            ([None, "", " \n ", None], 0),
            ([0, 0, 0, 0], 0),
        ]:
            with self.subTest(costs=costs):
                row = parse_document(
                    "funds.xlsx", xlsx([trade_row()[:11] + costs], FUND_HEADERS)
                )[0]
                self.assertFalse(row["errors"])
                self.assertEqual(row["payload"]["fees"], expected)
                self.assertEqual(
                    [row["details"][h] for h in FUND_HEADERS[11:]],
                    [None if cost == "" else cost for cost in costs],
                )
        for fee_header in (HEADERS[-1], FUND_HEADERS[11]):
            for value, expected in ((None, 0), (0, 0), ("6,95", 6.95)):
                with self.subTest(header=fee_header, value=value):
                    row = parse_document(
                        "one-cost.xlsx",
                        xlsx([trade_row()[:11] + [value]], HEADERS[:11] + [fee_header]),
                    )[0]
                    self.assertFalse(row["errors"])
                    self.assertEqual(row["payload"]["fees"], expected)

    def test_excel_rejects_missing_required_or_duplicate_recognized_headers(self):
        values = trade_row()[:11] + [0, 0, 0, 0]
        for position in range(11):
            with self.subTest(missing=FUND_HEADERS[position]):
                with self.assertRaises(ServiceError):
                    parse_document(
                        "missing.xlsx",
                        xlsx(
                            [values[:position] + values[position + 1 :]],
                            FUND_HEADERS[:position] + FUND_HEADERS[position + 1 :],
                        ),
                    )
        with self.assertRaises(ServiceError):
            parse_document(
                "no-primary-fees.xlsx",
                xlsx([trade_row()[:11] + [0, 0]], HEADERS[:11] + FUND_HEADERS[12:14]),
            )
        for header in FUND_HEADERS:
            with self.subTest(duplicate=header):
                with self.assertRaises(ServiceError):
                    parse_document(
                        "duplicate.xlsx",
                        xlsx([values + [0]], FUND_HEADERS + [f" {header.upper()} \n"]),
                    )

    def test_excel_invalid_costs_and_formulas_are_row_errors(self):
        for position in range(11, 15):
            for invalid in ("non numerico", "1.23,4", "NaN", "=1+1"):
                with self.subTest(column=FUND_HEADERS[position], value=invalid):
                    values = trade_row()[:11] + [0, 0, 0, 0]
                    values[position] = invalid
                    row = parse_document("funds.xlsx", xlsx([values], FUND_HEADERS))[0]
                    self.assertTrue(row["errors"])
                    self.assertNotIn("fees", row["payload"])

    def test_excel_classifies_all_sample_operation_categories(self):
        rows = [trade_row() for _ in range(107)] + [
            trade_row(kind="V") for _ in range(2)
        ]
        for kind, count in [
            ("Stacco Cedole", 2),
            ("Rimborso", 1),
            ("Scarico giro Interno Depositi", 16),
        ]:
            for _ in range(count):
                r = trade_row()
                r[2] = kind
                r[5] = " "
                rows.append(r)
        parsed = parse_document("movimenti.xlsx", xlsx(rows))
        self.assertEqual(len(parsed), 128)
        self.assertEqual(sum(r["type"] == "buy" for r in parsed), 107)
        self.assertEqual(sum(bool(r["excluded"]) for r in parsed), 16)
        self.assertEqual(sum(bool(r["errors"]) for r in parsed), 0)

    def test_pdf_templates_reconcile_all_five_examples(self):
        for kind, bond, total in [
            ("buy", False, 1490.13),
            ("sell", False, 2287.37),
            ("buy", True, 2035.85),
            ("dividend", True, 30.63),
            ("redemption", True, 1999.75),
        ]:
            with self.subTest(kind=kind, bond=bond):
                row = parse_document("contabile.pdf", pdf(cells(kind, bond)))[0]
                self.assertFalse(row["errors"])
                p = row["payload"]
                gross = (
                    p["amount"]
                    if kind == "dividend"
                    else p["quantity"] * p["price"] * (0.01 if bond else 1)
                )
                cash = (
                    gross + p["fees"] + p["accrued_interest"]
                    if kind == "buy"
                    else gross - p["fees"] - p["tax"] + p["accrued_interest"]
                )
                self.assertAlmostEqual(cash, total, places=2)
                self.assertEqual(row["total"], total)
                if kind == "buy" and bond:
                    self.assertEqual(p["accrued_interest"], 13)
                    self.assertEqual(row["details"]["ritenuta_disaggio"], 0.19)

    def test_missing_pdf_cell_and_unrecognized_page_fail_closed(self):
        values = cells()
        values = [v for v in values if v[2] != "28,06000"]
        self.assertTrue(parse_document("x.pdf", pdf(values))[0]["errors"])
        self.assertTrue(parse_document("x.pdf", pdf([]))[0]["errors"])

    def test_compact_trade_layout_preserves_all_amounts(self):
        for kind, bond in (("buy", False), ("buy", True), ("sell", False)):
            for nested in (False, True):
                with self.subTest(kind=kind, bond=bond, nested=nested):
                    expected = parse_document("old.pdf", pdf(cells(kind, bond)))[0]
                    actual = parse_document(
                        "compact.pdf", form_pdf(compact_trade_cells(kind, bond), nested)
                    )[0]
                    self.assertFalse(actual["errors"])
                    self.assertIsNone(actual["error_code"])
                    self.assertEqual(actual, expected)

    def test_compact_layout_missing_or_ambiguous_values_fail_closed(self):
        original = compact_trade_cells("buy", True)
        for offset in range(0, 101, 10):
            value = next(v for v in original if v[0] == 443 and v[1] == 320 + offset)
            for ambiguous in (False, True):
                with self.subTest(offset=offset, ambiguous=ambiguous):
                    values = (
                        original + [(444, value[1], value[2])]
                        if ambiguous
                        else [v for v in original if v != value]
                    )
                    row = parse_document("compact.pdf", form_pdf(values))[0]
                    self.assertEqual(
                        row["error_code"],
                        "pdf_cell_ambiguous" if ambiguous else "pdf_cell_missing",
                    )

    def test_compact_layout_requires_labels_and_reconciled_fees(self):
        values = compact_trade_cells("buy", True)
        without_labels = [v for v in values if v[0] != 342]
        self.assertEqual(
            parse_document("unknown.pdf", pdf(without_labels))[0]["error_code"],
            "pdf_cell_missing",
        )
        wrong_fees = [
            (x, y, "9,00 EUR" if x == 443 and y == 390 else t) for x, y, t in values
        ]
        row = parse_document("wrong.pdf", pdf(wrong_fees))[0]
        self.assertEqual(row["error_code"], "pdf_reconciliation_failed")

    def test_form_cells_are_read_once_with_composed_coordinates(self):
        for nested in (False, True):
            for kind in ("buy", "sell", "dividend", "redemption"):
                with self.subTest(nested=nested, kind=kind):
                    values = cells(kind, bond=True)
                    expected = parse_document("flat.pdf", pdf(values))[0]
                    actual = parse_document("forms.pdf", form_pdf(values, nested))[0]
                    self.assertFalse(actual["errors"])
                    for field in ("payload", "total", "trade_date", "isin", "name"):
                        self.assertEqual(actual[field], expected[field])

    def test_distinct_operations_in_forms_still_fail_closed(self):
        values = cells("dividend", bond=True)
        values += [(x, y + 150, t) for x, y, t in values]
        row = parse_document("two.pdf", form_pdf(values))[0]
        self.assertEqual(row["error_code"], "pdf_anchor_multiple")

    def test_dash_exchange_rate_is_only_accepted_for_euro(self):
        for currency in ("EUR", "USD"):
            with self.subTest(currency=currency):
                values = [
                    (x, y, "-" if t == "1,00000" else currency if t == "EUR" else t)
                    for x, y, t in cells("dividend", bond=True)
                ]
                row = parse_document("coupon.pdf", form_pdf(values))[0]
                if currency == "EUR":
                    self.assertFalse(row["errors"])
                    self.assertEqual(row["payload"]["fx_rate"], 1)
                    self.assertEqual(row["payload"]["amount"], 35)
                    self.assertEqual(row["payload"]["tax"], 4.37)
                    self.assertEqual(row["total"], 30.63)
                else:
                    self.assertTrue(row["errors"])

    def test_synthetic_pdf_samples_remain_readable(self):
        for kind in ("buy", "sell"):
            for name, content in (
                ("nota.pdf", pdf(directa_cells(directa_lines(kind)))),
                ("contabile.pdf", form_pdf(compact_trade_cells(kind, False), True)),
            ):
                with self.subTest(kind=kind, name=name):
                    rows = parse_document(name, content)
                    self.assertTrue(rows)
                    self.assertTrue(all(not row["errors"] for row in rows))
                    self.assertEqual(rows[0]["payload"]["type"], kind)

    def test_currency_formulas_bad_numbers_and_malformed_files(self):
        row = trade_row()
        row[7] = "USD"
        self.assertTrue(parse_document("x.xlsx", xlsx([row]))[0]["excluded"])
        row = trade_row()
        row[8] = "=1+1"
        self.assertTrue(parse_document("x.xlsx", xlsx([row]))[0]["errors"])
        for value in ["NaN", "1.23,4", "1,23abc", float("inf")]:
            with self.assertRaises(ValueError):
                number(value)
        for filename, content in [
            ("x.pdf", b"%PDF-broken"),
            ("x.xls", b"foo"),
            ("x.xlsx", b"PKbroken"),
        ]:
            with self.assertRaises(ServiceError):
                parse_document(filename, content)


def directa(lines):
    return parse_document("nota.pdf", pdf(directa_cells(lines)))[0]


def replaced(lines, old, new):
    assert any(old in line for line in lines), old
    return [line.replace(old, new) for line in lines]


class DirectaParserTests(unittest.TestCase):
    def test_buy_and_sell_notes_reconcile_with_document_tax(self):
        buy = directa(directa_lines("buy"))
        self.assertFalse(buy["errors"])
        self.assertIsNone(buy["error_code"])
        self.assertEqual(buy["parser"], "directa-2")
        self.assertEqual(
            {k: buy[k] for k in ("type", "isin", "name", "currency")},
            {
                "type": "buy",
                "isin": ISIN,
                "name": "Strumento anonimo",
                "currency": "EUR",
            },
        )
        self.assertEqual(
            (buy["trade_date"], buy["execution_time"], buy["value_date"]),
            ("2025-05-07", "11:00:07", "2025-05-09"),
        )
        self.assertEqual(
            (buy["broker_order"], buy["broker_id"]), ("ORDINE1", "ORDINE1-110007")
        )
        self.assertEqual(buy["total"], 1492.78)
        self.assertEqual(
            {
                k: buy["payload"][k]
                for k in ("quantity", "price", "fees", "tax", "tax_source")
            },
            {
                "quantity": 53,
                "price": 28.11,
                "fees": 2.95,
                "tax": 0,
                "tax_source": "unknown",
            },
        )
        sell = directa(directa_lines("sell"))
        self.assertFalse(sell["errors"])
        p = sell["payload"]
        self.assertEqual(
            (p["fees"], p["tax"], p["tax_source"]), (4.35, 12.5, "document")
        )
        self.assertAlmostEqual(
            p["quantity"] * p["price"] - p["fees"] - p["tax"], sell["total"], places=2
        )
        self.assertEqual(sell["details"]["prezzo_medio_carico"], 95)
        self.assertEqual(sell["details"]["risultato_lordo"], 48.08)
        self.assertEqual(sell["details"]["commissioni"], -4.35)

    def test_label_variants_and_empty_amounts(self):
        free_buy = replaced(
            replaced(directa_lines("buy"), "Commissioni:  2,95", "Commissioni:"),
            "Debito 1.492,78",
            "Debito 1.489,83",
        )
        loss_sale = replaced(
            replaced(
                directa_lines("sell"), "Ritenuta: * -12,50 95,0000", "Ritenuta: *"
            ),
            "Credito 2.274,87",
            "Credito 2.287,37",
        )
        variants = {
            "commissioni vuote": (free_buy, 0, 0),
            "trattenuta troncata": (
                replaced(free_buy, "Capital Gain", "Trattenuta per Capital Ga"),
                0,
                0,
            ),
            "ritenuta vuota": (loss_sale, 4.35, 0),
            "best of book e giorno a una cifra": (
                replaced(
                    replaced(
                        directa_lines("sell"), "Eseguito", "Eseguito (Best of Book)"
                    ),
                    "7.05.2025",
                    "9.05.2025",
                ),
                4.35,
                12.5,
            ),
            "senza scadenza e intermediario": (
                [
                    line
                    for line in directa_lines("buy")
                    if not line.startswith(("Scadenza", "tramite"))
                ],
                2.95,
                0,
            ),
            "fase di negoziazione": (
                replaced(directa_lines("buy"), ISIN, f"{ISIN} (FASE CORRENTE)"),
                2.95,
                0,
            ),
        }
        for name, (lines, fees, tax) in variants.items():
            with self.subTest(name):
                row = directa(lines)
                self.assertFalse(row["errors"])
                self.assertEqual(
                    (row["payload"]["fees"], row["payload"]["tax"]), (fees, tax)
                )
        row = directa(variants["best of book e giorno a una cifra"][0])
        self.assertEqual(row["trade_date"], "2025-05-09")
        self.assertEqual(row["details"]["esecuzione"], "Best of Book")

    def test_bytes_before_the_pdf_header_are_tolerated(self):
        document = pdf(directa_cells(directa_lines("buy")))
        expected = parse_document("nota.pdf", document)
        self.assertEqual(parse_document("nota.pdf", b"\x15" + document), expected)
        with self.assertRaises(ServiceError):
            parse_document("nota.pdf", b"\x00" * 1024 + document)

    def test_executions_of_one_note_become_one_operation(self):
        lines = directa_lines("buy")
        position = next(i for i, line in enumerate(lines) if " Eseguito " in line)
        fills = [
            "7.05.2025  11:00:09  Eseguito  23  646,83  28,1230  9.05.2025",
            "7.05.2025  11:00:07  Eseguito  30  843,00  28,1000  9.05.2025",
        ]
        row = directa(lines[:position] + fills + lines[position + 1 :])
        self.assertFalse(row["errors"])
        self.assertEqual((row["quantity"], row["total"]), (53, 1492.78))
        self.assertEqual(row["execution_time"], "11:00:07")
        self.assertEqual(row["broker_id"], "ORDINE1-110007")
        p = row["payload"]
        # Il prezzo riproduce il controvalore, somma degli eseguiti arrotondati.
        self.assertAlmostEqual(p["quantity"] * p["price"], 1489.83, places=8)
        self.assertEqual(p["fees"], 2.95)
        self.assertEqual(
            row["details"]["eseguiti"],
            "30 a 28,1000 (11:00:07) · 23 a 28,1230 (11:00:09)",
        )
        self.assertEqual(
            directa(lines)["details"]["eseguiti"], "53 a 28,1100 (11:00:07)"
        )

    def test_price_reproduces_the_rounded_trade_value(self):
        # 17 x 37,915 = 644,555: la banca addebita 644,56 e accanto al
        # controvalore stampa 644,56 / 17 troncato, 37,9152.
        lines = directa_lines("buy")
        for old, new in (
            ("di: 53", "di: 17"),
            ("eseguito per: 53", "eseguito per: 17"),
            ("53  1.489,83  28,1100", "17  644,56  37,9150"),
            ("1.489,83  28,1100", "644,56  37,9152"),
            ("Debito 1.492,78", "Debito 647,51"),
        ):
            lines = replaced(lines, old, new)
        row = directa(lines)
        self.assertFalse(row["errors"])
        p = row["payload"]
        self.assertAlmostEqual(p["quantity"] * p["price"], 644.56, places=8)
        self.assertEqual(row["details"]["eseguiti"], "17 a 37,9150 (11:00:07)")

    def test_text_split_in_several_cells_is_read_as_one_line(self):
        lines = directa_lines("sell")
        expected = directa(lines)
        data = []
        for x, y, line in directa_cells(lines):
            for i, word in enumerate(line.split()):
                data.append((x + 30 * i, y + 0.5 * (i % 2), word))
        self.assertEqual(parse_document("nota.pdf", pdf(data))[0], expected)

    def test_unsupported_or_unreconciled_notes_need_review(self):
        sell = directa_lines("sell")
        execution = next(line for line in sell if " Eseguito " in line)
        cases = {
            "eseguiti in giorni diversi": sell[:11]
            + [
                execution.replace(" 23 ", " 13 ").replace("2.291,72", "1.295,32"),
                execution.replace("7.05.2025", "8.05.2025")
                .replace(" 23 ", " 10 ")
                .replace("2.291,72", "996,40"),
            ]
            + sell[12:],
            "eseguiti oltre la quantità": sell[:12] + [execution] + sell[12:],
            "eseguito per": replaced(sell, "eseguito per: 23", "eseguito per: 30"),
            "ordine eseguito in parte": replaced(
                sell, "per la vendita di: 23", "per la vendita di: 30"
            ),
            "totale": replaced(sell, "Credito 2.274,87", "Credito 2.270,00"),
            "controvalore": replaced(
                sell, "Controvalore:  2.291,72", "Controvalore:  2.291,00"
            ),
            "prezzo": replaced(sell, "2.291,72  99,6400", "2.291,72  98,6400"),
            "voce sconosciuta": sell[:14] + ["Tobin tax: -1,00"] + sell[14:],
            "tipo incoerente": replaced(
                sell, "Operazione: Vendita", "Operazione: Acquisto"
            ),
            "ritenuta su acquisto": replaced(
                replaced(directa_lines("buy"), "Capital Gain", "Ritenuta: 1,00"),
                "Debito 1.492,78",
                "Debito 1.493,78",
            ),
        }
        for name, lines in cases.items():
            with self.subTest(name):
                row = directa(lines)
                self.assertTrue(row["errors"])
                self.assertEqual(row["error_code"], "pdf_reconciliation_failed")

    def test_missing_lines_foreign_currency_and_other_brokers_fail_closed(self):
        lines = directa_lines("buy")
        for prefix in (
            "per l'acquisto",
            "Controvalore",
            "Totale",
            "7.05.2025  11:00:07  Eseguito",
        ):
            with self.subTest(missing=prefix):
                row = directa([line for line in lines if not line.startswith(prefix)])
                self.assertEqual(row["parser"], "directa-2")
                self.assertEqual(row["error_code"], "pdf_cell_missing")
        row = directa(lines + ["Totale a Vs. Debito 1.492,78"])
        self.assertEqual(row["error_code"], "pdf_cell_ambiguous")
        row = directa(replaced(lines, ISIN, "NON-UN-ISIN"))
        self.assertEqual(row["error_code"], "pdf_isin_missing")
        row = directa(replaced(lines, "Quantita'    Euro", "Quantita'    USD"))
        self.assertEqual(row["error_code"], "pdf_excluded")
        # Senza intestazione o firma Directa la pagina segue il lettore Fineco.
        for data in (
            directa_cells(lines[:1] + lines[2:]),
            [c for c in directa_cells(lines) if c[2] != "DIRECTA SIM"],
        ):
            row = parse_document("nota.pdf", pdf(data))[0]
            self.assertEqual(row["error_code"], "pdf_model_unknown")
            self.assertEqual(row["parser"], "fineco-7")
