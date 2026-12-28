"""Gli estratti degli exchange innestati nel registro dell'Excel.

Riusa l'Excel sintetico di ``test_tools_excel_to_registry`` (conto «Exchange») e gli
affianca estratti di Binance e Nexo inventati, uno per regola dell'abbinamento.
"""

import csv
import json
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import ClassVar

import test_tools_excel_to_registry as base

m = base.m
histories = __import__("exchange_histories")

TH_HEADER = ["User ID", "Time", "Account", "Operation", "Coin", "Change", "Remark"]
# Ora UTC+1 fissa. L'Excel e' in ora italiana: d'estate un'ora avanti.
TH_ROWS = [
    ["2022-05-10 10:00:00", "Deposit", "LUNA", "100"],  # alias → LUNC, nuova
    ["2022-06-01 09:00:00", "Fiat Deposit", "EUR", "999"],  # conferma d00001
    ["2022-06-01 10:00:00", "Transaction Spend", "EUR", "-600"],  # conferma sc00001
    ["2022-06-01 10:00:00", "Transaction Buy", "BTC", "0.01"],
    ["2022-06-01 10:00:00", "Transaction Fee", "EUR", "-2"],
    ["2022-07-01 08:00:00", "Withdraw", "BTC", "-0.0041"],  # corregge ts00001
    ["2022-08-01 01:00:00", "Staking Rewards", "BNB", "0.001"],  # prima del 2023
    ["2022-08-02 01:00:00", "Staking Rewards", "BNB", "0.001"],
    ["2023-02-01 10:00:00", "Deposit", "EUR", "500"],  # conferma d00002 (due righe)
    ["2023-02-02 10:00:00", "Deposit", "EUR", "500"],
    ["2023-02-01 11:00:00", "Transaction Spend", "EUR", "-300"],  # conferma sc00002
    ["2023-02-01 11:00:00", "Transaction Buy", "ETH", "0.1"],
    ["2023-02-01 11:00:00", "Transaction Fee", "ETH", "-0.0001"],
    ["2023-07-01 11:00:00", "Binance Convert", "ETH", "-0.05"],  # conferma sc00003
    ["2023-07-01 11:00:01", "Binance Convert", "USDC", "99.5"],
    ["2023-08-31 23:30:00", "Launchpool Airdrop - System Distribution", "TKN", "5"],
    ["2024-03-01 02:00:00", "Simple Earn Locked Subscription", "BNB", "-0.002"],
    ["2024-03-02 02:00:00", "Simple Earn Locked Rewards", "BNB", "0.00001"],
    ["2024-03-03 02:00:00", "Simple Earn Locked Rewards", "BNB", "0.00002"],
    ["2025-05-10 02:00:00", "HODLer Airdrops Distribution", "XYZ", "3"],
    ["2025-05-11 02:00:00", "Binance Convert", "XYZ", "-3"],
    ["2025-05-11 02:00:01", "Binance Convert", "BNB", "0.0005"],
]
WITHDRAW_HEADER = [
    "Time",
    "Coin",
    "Network",
    "Amount",
    "Fee",
    "Address",
    "TXID",
    "Status",
]
WITHDRAW_ROWS = [
    ["2022-07-01 08:00:00", "BTC", "BTC", "0.0039", "0.0002", "x", "y", "Completed"],
    # dopo l'ultima riga dello storico: c'e' solo qui
    ["2026-11-07 10:00:00", "ETH", "ETH", "0.05", "0.001", "x", "y", "Completed"],
]
NEXO_HEADER = [
    "Transaction",
    "Type",
    "Input Currency",
    "Input Amount",
    "Output Currency",
    "Output Amount",
    "USD Equivalent",
    "Fee",
    "Fee Currency",
    "Details",
    "Date / Time (UTC)",
]
NEXO_ROWS = [
    [
        "a",
        "Interest",
        "BTC",
        "0.00000100",
        "BTC",
        "0.00000100",
        "$0.10",
        "-",
        "-",
        "approved / BTC Interest Earned",
        "2024-06-01 06:00:00",
    ],
    [
        "b",
        "Interest",
        "BTC",
        "0.00000200",
        "BTC",
        "0.00000200",
        "$0.20",
        "-",
        "-",
        "approved / BTC Interest Earned",
        "2024-06-02 06:00:00",
    ],
    [
        "c",
        "Interest",
        "EURX",
        "0.01",
        "EURX",
        "0.01",
        "$0.01",
        "-",
        "-",
        "approved / EURX Interest Earned",
        "2024-06-02 06:00:00",
    ],
    [
        "d",
        "Transfer To Pro Wallet",
        "EURX",
        "-100",
        "EURX",
        "100",
        "$100",
        "-",
        "-",
        "approved / transfer",
        "2024-06-03 06:00:00",
    ],
    [
        "e",
        "Top up Crypto",
        "BTC",
        "0.01",
        "BTC",
        "0.01",
        "$600",
        "-",
        "-",
        "approved / hash",
        "2024-06-04 06:00:00",
    ],
    [
        "f",
        "Interest",
        "BTC",
        "0.5",
        "BTC",
        "0.5",
        "$1",
        "-",
        "-",
        "pending / BTC Interest Earned",
        "2024-06-05 06:00:00",
    ],
]


def write_csv(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


class ExchangeHistoriesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        folder = Path(cls.tmp.name)
        cls.excel = folder / "prova.xlsx"
        base.build_workbook(cls.excel)
        storici = folder / "storici"
        storici.mkdir()
        write_csv(
            storici / "Binance-Transaction-History-1(UTC+1).csv",
            TH_HEADER,
            [
                ["1", time, "Spot", op, coin, change, ""]
                for time, op, coin, change in TH_ROWS
            ],
        )
        write_csv(
            storici / "Binance-Withdraw-History-1(UTC+1).csv",
            WITHDRAW_HEADER,
            WITHDRAW_ROWS,
        )
        write_csv(storici / "nexo_transactions_1.csv", NEXO_HEADER, NEXO_ROWS)
        cls.storici = storici
        corrections = base.CORRECTIONS.replace(
            "[proventi]\nconti_interessi = []",
            "[proventi]\nconti_interessi = []\nnon_dichiarati_anni = [2025]",
        ) + (
            '\n[storici]\ncartella = "storici"\n\n[storici.binance]\nconto = "Exchange"\n'
            'fuso_ore = 1\nalias = { LUNA = { simbolo = "LUNC", fino_al = "2022-05-28T00:00" } }\n'
        )
        cls.corrections = folder / "correzioni.toml"
        cls.corrections.write_text(corrections, encoding="utf-8")
        cls.converter, _builder, cls.registry = m.convert(cls.excel, cls.corrections)
        [cls.history] = cls.converter.histories
        cls.ops = cls.registry["operations"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def excel_op(self, excel_id):
        [op] = [op for op in self.ops if op["source_ref"].endswith("/" + excel_id)]
        return op

    def new_ops(self, **filters):
        return [
            op
            for op in self.ops
            if op["source"] == "binance"
            and all(op.get(k) == v for k, v in filters.items())
        ]

    def test_matching_rows_confirm_excel_operations(self):
        for excel_id in ("d00001", "sc00001", "sc00002", "sc00003", "air00001"):
            op = self.excel_op(excel_id)
            self.assertEqual(op["source"], "excel", excel_id)
            self.assertTrue(op["confirmed_by"], excel_id)
        # l'airdrop confermato tiene il valore dell'Excel
        self.assertEqual(self.excel_op("air00001")["eur_value"], "12.5")
        self.assertEqual(len([r for r in self.history.confirmed if "/d00002" in r]), 2)

    def test_withdrawal_is_corrected_on_both_sides(self):
        legs = {
            (leg["venue"], leg["role"]): leg["quantity"]
            for leg in self.excel_op("ts00001")["legs"]
        }
        self.assertEqual(legs[("Borsa", "out")], "-0.0039")
        self.assertEqual(legs[("Borsa", "fee")], "-0.0002")
        self.assertEqual(legs[("Portafoglio", "in")], "0.0039")

    def test_unconfirmed_excel_operations_on_the_account_are_dropped(self):
        refs = {op["source_ref"] for op in self.ops}
        for excel_id in ("fg00001", "fg00002", "ar00001"):
            self.assertFalse(
                any(ref.endswith("/" + excel_id) for ref in refs), excel_id
            )
        self.assertEqual(len(self.history.dropped), 3)

    def test_internal_moves_are_ignored_and_daily_rewards_summed_by_month(self):
        [interest] = self.new_ops(subtype="interest")
        self.assertEqual(interest["legs"][0]["quantity"], "0.00003")
        self.assertEqual(
            (interest["valuation"], interest["declared"]), ("month_average", True)
        )
        self.assertIsNone(interest["eur_value"])
        [staking] = self.new_ops(subtype="staking")
        self.assertEqual(
            (staking["eur_value"], staking["declared"]), ("0", True)
        )  # prima del 2023

    def test_rewards_in_undeclared_year_have_zero_cost(self):
        [airdrop] = self.new_ops(subtype="airdrop")
        self.assertEqual((airdrop["declared"], airdrop["eur_value"]), (False, "0"))
        assets = {a["symbol"]: a for a in self.registry["assets"]}
        self.assertTrue(assets["XYZ"]["manual"])  # asset automatico

    def test_convert_sides_one_second_apart_make_one_swap(self):
        [swap] = self.new_ops(subtype="convert")
        quantities = sorted((leg["asset"], leg["quantity"]) for leg in swap["legs"])
        self.assertEqual(quantities, [("BNB", "0.0005"), ("XYZ", "-3")])
        self.assertEqual(swap["relevance"], "auto")

    def test_alias_and_withdrawal_after_the_history(self):
        [deposit] = self.new_ops(subtype="deposit")
        self.assertEqual(deposit["legs"][0]["asset"], "LUNC")
        [late] = self.new_ops(subtype="withdrawal")
        self.assertEqual([leg["quantity"] for leg in late["legs"]], ["-0.05", "-0.001"])

    def test_account_balance_follows_the_extract(self):
        held = {}
        for (account, asset), quantity in m.registry_balances(
            self.converter.operations
        ).items():
            if account == "Exchange" and quantity:
                held[asset] = quantity
        extract = histories.binance_balances(self.history.events)
        for asset, quantity in extract.items():
            self.assertEqual(held.get(asset), quantity, asset)

    def test_registry_is_still_deterministic(self):
        _c, _b, again = m.convert(self.excel, self.corrections)
        self.assertEqual(
            json.dumps(again, sort_keys=True), json.dumps(self.registry, sort_keys=True)
        )

    def test_nexo_reader(self):
        events, notes = histories.read_nexo(histories.NexoSettings(folder=self.storici))
        by_kind = {(e.kind, e.legs[0][0]): e for e in events}
        self.assertEqual(by_kind[("reward", "BTC")].legs[0][1], Decimal("0.000003"))
        self.assertEqual(by_kind[("reward", "eur")].legs[0][1], Decimal("0.01"))
        self.assertEqual(by_kind[("transfer", "BTC")].subtype, "deposit")
        self.assertEqual(
            len(events), 3
        )  # il passaggio a Pro non e' un fatto del registro
        self.assertTrue(any("pending" in note for note in notes))
        # gli istanti diventano ora italiana: 06:00 UTC d'estate sono le 08:00
        self.assertEqual(by_kind[("transfer", "BTC")].at_local, datetime(2024, 6, 4, 8))


class ExclusionTests(unittest.TestCase):
    """Cessioni e proventi tassati, e le esclusioni decise dall'utente."""

    ROWS: ClassVar[list[list[str]]] = [
        *TH_ROWS,
        ["2026-07-14 17:21:45", "Tax Liquidation", "BNB", "-0.0001"],
        ["2026-07-20 02:00:00", "HODLer Airdrops Distribution", "ABC", "7"],
        ["2026-07-21 02:00:00", "HODLer Airdrops Distribution", "DEF", "2"],
    ]

    def convert(self, extra=""):
        folder = Path(self.tmp.name)
        corrections = folder / "correzioni.toml"
        corrections.write_text(self.base_corrections + extra, encoding="utf-8")
        return m.convert(self.excel, corrections)

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        folder = Path(cls.tmp.name)
        cls.excel = folder / "prova.xlsx"
        base.build_workbook(cls.excel)
        storici = folder / "storici"
        storici.mkdir()
        write_csv(
            storici / "Binance-Transaction-History-1(UTC+1).csv",
            TH_HEADER,
            [
                ["1", time, "Spot", op, coin, change, ""]
                for time, op, coin, change in cls.ROWS
            ],
        )
        write_csv(
            storici / "Binance-Withdraw-History-1(UTC+1).csv",
            WITHDRAW_HEADER,
            WITHDRAW_ROWS,
        )
        cls.base_corrections = base.CORRECTIONS.replace(
            '"USDC" = { tipo = "stablecoin" }',
            '"USDC" = { tipo = "stablecoin", scambio_rilevante_dal = "2024-06-30" }',
        ).replace(
            "[proventi]\nconti_interessi = []",
            "[proventi]\nconti_interessi = []\nnon_dichiarati_anni = [2025]\nanni_esclusioni = [2026]",
        ) + (
            '\n[storici]\ncartella = "storici"\n\n[storici.binance]\nconto = "Exchange"\n'
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def find(registry, ref):
        [op] = [op for op in registry["operations"] if op["source_ref"] == ref]
        return op

    def test_paying_with_crypto_is_a_sale_valued_at_the_day(self):
        _c, _b, registry = self.convert()
        [sale] = [op for op in registry["operations"] if op.get("subtype") == "payment"]
        self.assertEqual((sale["kind"], sale["valuation"]), ("sell", "daily_close"))
        self.assertIsNone(sale["eur_value"])
        self.assertEqual([leg["quantity"] for leg in sale["legs"]], ["-0.0001"])

    def test_exclusions_change_only_the_treatment(self):
        rows = {
            time: number for number, (time, *_rest) in enumerate(self.ROWS, start=2)
        }
        sale_ref = f"Binance-Transaction-History#{rows['2026-07-14 17:21:45']}"
        airdrop_ref = f"Binance-Transaction-History#{rows['2026-07-20 02:00:00']}"
        extra = (
            f'\n[[escludi]]\nref = "{sale_ref}"\nmotivo = "pochi centesimi"\n'
            f'\n[[escludi]]\nref = "{airdrop_ref}"\nmotivo = "token senza mercato"\n'
        )
        before_converter, _b, _before = self.convert()
        converter, _b, registry = self.convert(extra)
        self.assertEqual(converter.errors, [])
        sale = self.find(registry, sale_ref)
        self.assertEqual(
            sale["tax_exclusion"], {"reason": "pochi centesimi", "effect": "cost_exits"}
        )
        airdrop = self.find(registry, airdrop_ref)
        self.assertEqual((airdrop["declared"], airdrop["eur_value"]), (False, "0"))
        self.assertEqual(airdrop["tax_exclusion"]["effect"], "zero_cost")
        self.assertNotIn("valuation", airdrop)
        # le quantita' non cambiano: stessi saldi con e senza esclusioni
        self.assertEqual(
            m.registry_balances(converter.operations),
            m.registry_balances(before_converter.operations),
        )
        # l'altro airdrop resta tassato
        other = self.find(
            registry, f"Binance-Transaction-History#{rows['2026-07-21 02:00:00']}"
        )
        self.assertEqual((other["declared"], other["valuation"]), (True, "daily_close"))

    def test_unknown_or_unmotivated_exclusion_is_an_error(self):
        converter, _b, _r = self.convert(
            '\n[[escludi]]\nref = "nessuna"\nmotivo = "x"\n'
        )
        self.assertTrue(any("nessuna" in error for error in converter.errors))
        converter, _b, _r = self.convert('\n[[escludi]]\nref = "sc00003"\n')
        self.assertTrue(any("senza motivo" in error for error in converter.errors))

    def test_swap_relevance_is_a_property_of_the_received_asset(self):
        converter, builder, registry = self.convert()
        assets = {a["symbol"]: a for a in registry["assets"]}
        self.assertEqual(assets["USDC"]["swap_relevant_from"], "2024-06-30")
        self.assertIsNone(assets["ETH"]["swap_relevant_from"])
        report = Path(self.tmp.name) / "rapporto.md"
        m.write_report(converter, builder, registry, report)
        text = report.read_text(encoding="utf-8")
        self.assertIn("### 2026 (3)", text)  # vendita per il bollo e due airdrop


if __name__ == "__main__":
    unittest.main()
