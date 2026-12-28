"""Lo script che converte l'Excel delle cripto nel formato di scambio.

L'Excel vero non e' nel repository: qui se ne costruisce uno minimo con le stesse
tabelle, e si controllano le regole della conversione una per una.
"""

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

SCRIPT = Path(__file__).resolve().parents[2] / "tools/crypto/excel_to_registry.py"


def load_script():
    spec = importlib.util.spec_from_file_location("excel_to_registry_probe", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # le dataclass cercano il modulo per nome
    spec.loader.exec_module(module)
    return module


m = load_script()


def run_quietly(argv):
    """Lancia lo script senza stampare nulla; restituisce il codice d'uscita."""
    with (
        contextlib.redirect_stdout(io.StringIO()),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        return m.main(argv)


D = datetime
HEADERS = {
    "Depositi": ["ID", "Quantità", "Valuta", "Fees", "Valuta fees", "Conto", "Data"],
    "Prelievi": ["ID", "Quantità", "Valuta", "Fees", "Valuta fees", "Conto", "Data"],
    "Swap": [
        "ID",
        "Data",
        "Q.1 (venduta)",
        "Valuta_v",
        "Q.2 (acquistata)",
        "Valuta_a",
        "Fees",
        "Valuta fees",
        "Conto",
        "QxPv",
        "Flag",
    ],
    "Trasf": ["ID", "Quantità", "Valuta", "Fees", "Valuta fees", "Da", "A", "Data"],
    "Bridge": [
        "ID",
        "Quantità_1",
        "Valuta_1",
        "Quantità_2",
        "Valuta_2",
        "Fees_1",
        "Valuta_fees_1",
        "Conto_1",
        "Fees_2",
        "Valuta_fees_2",
        "Conto_2",
        "Data",
    ],
    "Pool_deposito": [
        "ID",
        "Quantità 1",
        "Valuta 1",
        "Quantità 2",
        "Valuta 2",
        "Token LP",
        "Fees",
        "Valuta fees",
        "Pool",
        "Conto",
        "Data",
        "Valore 1",
        "Valore 2",
    ],
    "Pool_rew": [
        "ID",
        "Quantità",
        "Valuta",
        "Fees",
        "Valuta fees",
        "Pool",
        "Conto",
        "Data",
        "PlusValenza / Valore iniziale",
    ],
    "Stake": ["ID", "Quantità", "Valuta", "Fees", "Valuta fees", "Conto", "Data"],
    "Unstake": ["ID", "Quantità", "Valuta", "Fees", "Valuta fees", "Conto", "Data"],
    "Stake_rewards": [
        "ID",
        "Quantità",
        "Valuta",
        "Fees",
        "Valuta fees",
        "Conto",
        "Data",
        "PlusValenza / Valore iniziale",
        "Note",
    ],
    "Borrow": [
        "ID",
        "Collaterale",
        "Valuta_1",
        "Prestito",
        "Valuta_2",
        "Fees",
        "Valuta fees",
        "Conto",
        "Data",
    ],
    "Borrow_rep": [
        "ID",
        "Collaterale",
        "Valuta_1",
        "Prestito",
        "Valuta_2",
        "Fees",
        "Valuta fees",
        "Conto",
        "Data",
    ],
    "Fees_gen": ["ID", "Fees", "Valuta fees", "Conto", "Data", "Motivo"],
    "Arrotondamenti": ["ID", "Quantità", "Valuta", "Conto", "Data", "Attivo", "Motivo"],
}

ROWS = {
    "Depositi": [
        ["d00001", 1000, "eur", 1, "eur", "Exchange", D(2022, 6, 1, 10)],
        ["d00002", 500, "eur", 0, "eur", "Exchange", D(2023, 2, 1, 10)],
        ["d00002", 500, "eur", 0, "eur", "Exchange", D(2023, 2, 2, 10)],
    ],
    "Prelievi": [],
    "Swap": [
        # acquisto con commissione in euro: costo = euro + commissione
        [
            "sc00001",
            D(2022, 6, 1, 11),
            600,
            "eur",
            0.01,
            "BTC",
            2,
            "eur",
            "Exchange",
            0,
            "Acquisto",
        ],
        # acquisto con commissione nell'asset ricevuto
        [
            "sc00002",
            D(2023, 2, 1, 11),
            300,
            "eur",
            0.1,
            "ETH",
            0.0001,
            "ETH",
            "Exchange",
            0,
            None,
        ],
        # scambio fra cripto, ora legale
        [
            "sc00003",
            D(2023, 7, 1, 12),
            0.05,
            "ETH",
            100,
            "USDC",
            0.5,
            "USDC",
            "Exchange",
            90.5,
            None,
        ],
    ],
    "Trasf": [
        ["ts00001", 0.004, "BTC", 0.0001, "BTC", "Exchange", "Wallet", D(2022, 7, 1, 9)]
    ],
    "Bridge": [],
    "Pool_deposito": [],
    "Pool_rew": [],
    "Stake": [
        ["st00001", 0.002, "BTC", 0, "BTC", "Wallet", D(2022, 8, 1)],
        ["st00002", 0.002, "BTC", 0.00001, "BTC", "Wallet", D(2023, 8, 1)],
    ],
    "Unstake": [],
    "Stake_rewards": [
        ["sr00001", 0.0001, "BTC", 0, "BTC", "Wallet", D(2022, 9, 1), 0, None],
        ["air00001", 5, "TKN", 0, "BNB", "Exchange", D(2023, 9, 1), 12.5, None],
        ["sr00002", 0.0002, "BTC", 0, "BTC", "Wallet", D(2023, 10, 1), 6, "Cashback"],
    ],
    "Borrow": [],
    "Borrow_rep": [],
    "Fees_gen": [
        ["fg00001", 10, "USDC", "Exchange", D(2023, 11, 1), "Scam"],
        ["fg00002", 0.00001, "ETH", "Exchange", D(2023, 11, 2), "Approvazione"],
    ],
    "Arrotondamenti": [
        ["ar00001", 0.5, "USDC", "Exchange", D(2023, 12, 1), True, "Aggiustamento"],
        ["ar00002", -0.1, "USDC", "Exchange", D(2023, 12, 2), False, "Non attivo"],
        ["ar00003", 0.00002, "BTC", "Wallet", D(2023, 12, 31), True, "Fine anno"],
        ["ar00004", 1, "USDC", "Exchange", D(2023, 12, 3), True, "Da saltare"],
    ],
}

SHEET_OF = {
    "Depositi": "Depositi_prelievi",
    "Prelievi": "Depositi_prelievi",
    "Swap": "Scambi",
    "Trasf": "Trasferimenti",
    "Bridge": "Trasferimenti",
    "Pool_deposito": "Pool",
    "Pool_rew": "Pool",
    "Pool_prelievo": "Pool",
    "Stake": "Staking",
    "Stake_rewards": "Staking",
    "Unstake": "Staking",
    "Borrow": "Borrow",
    "Borrow_rep": "Borrow",
    "Fees_gen": "Fees generiche",
    "Arrotondamenti": "Fees generiche",
}

CORRECTIONS = """
[conversione]
fuso = "Europe/Rome"
inizio_fiscale = "2023-01-01T00:00"

[venue."Borsa"]
tipo = "manual"
custodia = "platform"
contenitore = "Borsa"
bollo_trattenuto = true

[venue."Portafoglio"]
tipo = "wallet"
custodia = "self"
contenitore = "Ledger"

[conti]
"Exchange" = { venue = "Borsa" }
"Wallet" = { venue = "Portafoglio", rete = "bitcoin" }

[asset]
"eur" = { simbolo = "EUR", nome = "Euro", tipo = "fiat" }
"BTC" = { tipo = "coin" }
"ETH" = { tipo = "coin" }
"USDC" = { tipo = "stablecoin" }
"BNB" = { tipo = "coin" }
"TKN" = { nome = "Token", manuale = true }

[pool]

[proventi]
conti_interessi = []

[[salta]]
id = "ar00004"
motivo = "prova"

[[riclassifica]]
id = "fg00001"
tipo = "spend"
ora = "2024-04-05T22:51:59"
motivo = "truffa"

[[riclassifica]]
id = "ar00003"
tipo = "reward"
sottotipo = "interest"
dichiarato = false
motivo = "non dichiarato"

[apertura]
strati_aperti = []
figli = { Cong2022 = "2022-12-31T00:00" }
pool = []

[prezzi]
un_giorno_avanti = [["2024-01-05", "2024-01-06"]]
"""


def add_table(ws, name, header, rows, column=1, row=1):
    for index, value in enumerate(header):
        ws.cell(row=row, column=column + index, value=value)
    for offset, values in enumerate(rows, start=1):
        for index, value in enumerate(values):
            ws.cell(row=row + offset, column=column + index, value=value)
    last_col = ws.cell(row=row, column=column + len(header) - 1).column_letter
    first_col = ws.cell(row=row, column=column).column_letter
    end = row + max(len(rows), 1)
    ws.add_table(Table(displayName=name, ref=f"{first_col}{row}:{last_col}{end}"))


def build_workbook(path: Path) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    columns: dict[str, int] = {}
    pool_prelievo = [
        "ID",
        "Quantità 1",
        "Valuta 1",
        "Quantità 2",
        "Valuta 2",
        "Token LP",
        "Fees",
        "Valuta fees",
        "Pool",
        "Conto",
        "Data",
        "Valore 1",
        "Valore 2",
    ]
    tables = {**HEADERS, "Pool_prelievo": pool_prelievo}
    for name, header in tables.items():
        sheet = SHEET_OF[name]
        ws = wb[sheet] if sheet in wb.sheetnames else wb.create_sheet(sheet)
        column = columns.get(sheet, 1)
        add_table(ws, name, header, ROWS.get(name, []), column=column)
        columns[sheet] = column + len(header) + 1
    info = wb.create_sheet("API_Info")
    add_table(
        info,
        "Coin",
        ["Simbolo", "Coin", "Simbolo coingecko", "Attivo", "Note"],
        [
            ["BTC", "bitcoin", "bitcoin", True, None],
            ["ETH", "ethereum", "ethereum", True, None],
            ["USDC", "usd-coin", "usd-coin", True, None],
            ["BNB", "binancecoin", "binancecoin", True, None],
        ],
    )
    prices = wb.create_sheet("Prezzi Storici")
    add_table(
        prices,
        "Prezzi_storici",
        ["Date", "BTC", "DOGE", "ETH"],
        [
            [D(2024, 1, 3), 40000, 0.1, None],
            [D(2024, 1, 4), 40616, 0.1, 2080.39],
            # Avanti di un giorno: sono le chiusure del 4 e del 5.
            [D(2024, 1, 5), 40376.019880448854, 0.1, 0],
            [D(2024, 1, 6), 40269.19, 0.1, "n/d"],
            [D(2024, 1, 7), 40125.34, 0.1, 2046.16],
            # La copia che la macro aggiunge in fondo.
            [D(2024, 1, 8), 40125.34, 0.1, 2046.16],
        ],
    )
    utxo = wb.create_sheet("UTXO")
    lot_header = [
        "ID",
        "Quantità",
        "Valuta",
        "Valore (eur)",
        "Data",
        "ID figlio",
        "Quantità utilizzata",
    ]
    add_table(
        utxo,
        "UTXO_Tab",
        lot_header,
        [
            ["UT00001", 0.0101, "BTC", 602, D(2022, 6, 1, 11), "Cong2022", 0.0101],
            ["UT00002", 0.0101, "BTC", 602, D(2022, 12, 31), None, None],
        ],
    )
    data = wb.create_sheet("Dati Complessivi")
    add_table(
        data, "Tab_agg", ["Valuta", "Totale", "Exchange", "Wallet"], [["BTC", 0, 0, 0]]
    )
    year = wb.create_sheet("2023")
    add_table(
        year,
        "Box2023",
        [
            "Container",
            "Valore finale anno precedente",
            "Investito",
            "Valore iniziale",
            "Valore finale",
        ],
        [["Borsa", 0, 1000, 1000, 1100.5], ["Totale", None, None, None, 1100.5]],
    )
    add_table(
        year,
        "Lots2023",
        ["ID", "Bollo 0,2%"],
        [["UT00002", 1.234], ["UT00003", 1]],
        column=8,
    )
    wb.save(path)


class ExcelToRegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        folder = Path(cls.tmp.name)
        cls.excel = folder / "prova.xlsx"
        cls.corrections = folder / "correzioni.toml"
        build_workbook(cls.excel)
        cls.corrections.write_text(CORRECTIONS, encoding="utf-8")
        cls.out = folder / "registro.json"
        cls.report = folder / "rapporto.md"
        code = run_quietly(
            [
                str(cls.excel),
                "--correzioni",
                str(cls.corrections),
                "--out",
                str(cls.out),
                "--rapporto",
                str(cls.report),
            ]
        )
        cls.code = code
        cls.registry = json.loads(cls.out.read_text(encoding="utf-8"))
        cls.ops = {op["source_ref"]: op for op in cls.registry["operations"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def op(self, excel_id):
        matches = [op for ref, op in self.ops.items() if ref.endswith("/" + excel_id)]
        self.assertEqual(len(matches), 1, excel_id)
        return matches[0]

    def test_numbers_keep_fifteen_significant_digits(self):
        self.assertEqual(m.dec(0.0032394499999999996), Decimal("0.00323945"))
        self.assertEqual(m.dec("85,073.8206\xa0"), Decimal("85073.8206"))
        self.assertEqual(m.text(Decimal("1.2300")), "1.23")
        self.assertEqual(m.text(Decimal("1E-7")), "0.0000001")

    def test_conversion_succeeds_with_complete_corrections(self):
        self.assertEqual(self.code, 0)
        self.assertEqual(self.registry["format"], "crypto-registry/1")

    def test_buy_cost_includes_euro_fee_and_times_are_utc(self):
        op = self.op("sc00001")
        self.assertEqual(op["kind"], "buy")
        self.assertEqual(op["eur_value"], "602")
        self.assertEqual(op["at"], "2022-06-01T09:00:00Z")  # ora legale: UTC+2
        roles = [(leg["asset"], leg["quantity"], leg["role"]) for leg in op["legs"]]
        self.assertEqual(
            roles, [("EUR", "-600", "out"), ("BTC", "0.01", "in"), ("EUR", "-2", "fee")]
        )

    def test_fee_in_received_asset_is_a_fee_leg(self):
        op = self.op("sc00002")
        self.assertEqual(op["at"], "2023-02-01T10:00:00Z")  # ora solare: UTC+1
        self.assertIn(
            {
                "venue": "Borsa",
                "network": None,
                "asset": "ETH",
                "quantity": "-0.0001",
                "role": "fee",
            },
            op["legs"],
        )

    def test_swap_between_cryptos_is_forced_not_relevant(self):
        op = self.op("sc00003")
        self.assertEqual((op["kind"], op["relevance"]), ("swap", "no"))
        self.assertEqual(op["eur_value"], "90.5")

    def test_transfer_moves_between_venues_with_network(self):
        op = self.op("ts00001")
        self.assertEqual(
            op["legs"][1],
            {
                "venue": "Portafoglio",
                "network": "bitcoin",
                "asset": "BTC",
                "quantity": "0.004",
                "role": "in",
            },
        )
        self.assertEqual(op["legs"][2]["venue"], "Borsa")

    def test_duplicated_ids_stay_distinct_by_row(self):
        refs = sorted(ref for ref in self.ops if ref.endswith("/d00002"))
        self.assertEqual(refs, ["Depositi#3/d00002", "Depositi#4/d00002"])

    def test_native_staking_keeps_only_a_non_zero_fee(self):
        self.assertFalse(any(ref.endswith("/st00001") for ref in self.ops))
        self.assertEqual(self.op("st00002")["kind"], "fee")

    def test_reward_subtypes(self):
        self.assertEqual(self.op("air00001")["subtype"], "airdrop")
        self.assertEqual(self.op("sr00002")["subtype"], "cashback")
        self.assertEqual(self.op("sr00001")["subtype"], "staking")
        self.assertEqual(self.op("air00001")["eur_value"], "12.5")

    def test_corrections_skip_and_reclassify(self):
        self.assertFalse(any(ref.endswith("/ar00004") for ref in self.ops))
        self.assertFalse(
            any(ref.endswith("/ar00002") for ref in self.ops)
        )  # non attiva
        spend = self.op("fg00001")
        self.assertEqual(
            (spend["kind"], spend["as_loss"], spend["legs"][0]["role"]),
            ("spend", False, "out"),
        )
        # L'ora corretta (ora italiana, letta sulla catena) vince su quella dell'Excel,
        # che resta nella nota.
        self.assertEqual(spend["at"], "2024-04-05T20:51:59Z")
        self.assertIn("ora nell'Excel", spend["note"])
        reward = self.op("ar00003")
        self.assertEqual(
            (reward["kind"], reward["declared"], reward["eur_value"]),
            ("reward", False, "0"),
        )
        adjustment = self.op("ar00001")
        self.assertEqual(
            (adjustment["kind"], adjustment["reason"]), ("adjustment", "Aggiustamento")
        )

    def test_corrections_add_an_adjustment_the_excel_lacks(self):
        extra = Path(self.tmp.name) / "aggiungi.toml"
        extra.write_text(
            CORRECTIONS
            + """
[[aggiungi]]
id = "cz00001"
conto = "Wallet"
asset = "BTC"
quantita = "0.001"
ora = "2024-03-01T10:00:00"
motivo = "rendimento mai registrato"

[[aggiungi]]
id = "cz00002"
conto = "Wallet"
asset = "BTC"
ora = "2024-03-01T10:00:00"
motivo = "senza quantita'"
""",
            encoding="utf-8",
        )
        converter, _builder, registry = m.convert(self.excel, extra)
        [added] = [
            op
            for op in registry["operations"]
            if op["source_ref"] == "Correzioni/cz00001"
        ]
        self.assertEqual(
            (added["kind"], added["at"], added["reason"]),
            ("adjustment", "2024-03-01T09:00:00Z", "rendimento mai registrato"),
        )
        self.assertEqual(
            added["legs"],
            [
                {
                    "venue": "Portafoglio",
                    "network": "bitcoin",
                    "asset": "BTC",
                    "quantity": "0.001",
                    "role": "in",
                }
            ],
        )
        self.assertEqual(
            converter.errors,
            ["correzioni: [[aggiungi]] n. 2 (cz00002): manca quantita"],
        )

    def test_registry_balances_match_the_excel_macro(self):
        converter, _builder, _registry = m.convert(self.excel, self.corrections)
        registry = m.registry_balances(converter.operations)
        excel = m.excel_balances(converter.tables)
        # l'unica differenza e' la rettifica saltata dal file di correzioni
        self.assertEqual(
            m.differences(registry, excel),
            [(("Exchange", "USDC"), Decimal("90"), Decimal("91"), Decimal("-1"))],
        )

    def test_opening_lot_takes_cost_from_excel_and_quantity_from_registry(self):
        opening = self.registry["tax_opening"]
        self.assertEqual(opening["start"], "2022-12-31T23:00:00Z")
        [lot] = opening["lots"]
        # 0.01 comprato - 0.0001 di commissione + 0.0001 di provento; l'Excel diceva 0.0101
        self.assertEqual(
            (lot["asset"], lot["quantity"], lot["cost_eur"]), ("BTC", "0.01", "602")
        )
        self.assertEqual(lot["source_ref"], "UTXO_Tab#3/UT00002")

    def test_tax_years_from_the_container_box(self):
        [year] = self.registry["tax_years"]
        self.assertEqual(year["year"], 2023)
        self.assertEqual(
            year["income_eur"], "18.5"
        )  # il provento non dichiarato non conta
        self.assertEqual(year["stamp_duty_per_lot_eur"], "2.23")
        self.assertEqual(
            year["containers"],
            [
                {
                    "container": "Borsa",
                    "previous_final_value": "0",
                    "invested": "1000",
                    "initial_value": "1000",
                    "final_value": "1100.5",
                    "stamp_duty_withheld": False,
                }
            ],
        )

    def test_assets_and_venues(self):
        assets = {a["symbol"]: a for a in self.registry["assets"]}
        self.assertEqual(assets["BTC"]["coingecko_id"], "bitcoin")
        self.assertEqual(
            (assets["EUR"]["kind"], assets["EUR"]["manual"]), ("fiat", False)
        )
        self.assertTrue(assets["TKN"]["manual"])
        self.assertEqual(
            [v["name"] for v in self.registry["venues"]], ["Borsa", "Portafoglio"]
        )

    def test_missing_account_is_an_error(self):
        broken = Path(self.tmp.name) / "rotte.toml"
        broken.write_text(
            CORRECTIONS.replace(
                '"Wallet" = { venue = "Portafoglio", rete = "bitcoin" }', ""
            ),
            encoding="utf-8",
        )
        out = Path(self.tmp.name) / "rotto.json"
        code = run_quietly(
            [
                str(self.excel),
                "--correzioni",
                str(broken),
                "--out",
                str(out),
                "--rapporto",
                str(out.with_suffix(".md")),
            ]
        )
        self.assertEqual(code, 1)
        self.assertFalse(out.exists())  # solo il rapporto
        self.assertTrue(out.with_suffix(".md").exists())

    def test_prices_of_the_registry_assets_with_the_day_fixed(self):
        prices = {item["asset"]: item for item in self.registry["prices"]}
        self.assertEqual(set(prices), {"BTC", "ETH"})  # DOGE non ha operazioni
        btc = prices["BTC"]
        self.assertEqual((btc["currency"], btc["source"]), ("EUR", "excel"))
        days = [day for day, _ in btc["points"]]
        self.assertEqual(days, ["2024-01-03", "2024-01-04", "2024-01-05", "2024-01-07"])
        # Il 4 vale la riga spostata del 5, non quella arrotondata.
        self.assertAlmostEqual(btc["points"][1][1], 40376.01988044885, places=6)
        self.assertEqual(btc["points"][2][1], 40269.19)
        # Zero e testo non sono prezzi.
        self.assertEqual(
            prices["ETH"]["points"], [["2024-01-04", 2080.39], ["2024-01-07", 2046.16]]
        )
        report = self.report.read_text(encoding="utf-8")
        self.assertIn("## Prezzi dell'Excel", report)
        self.assertIn("ripete la penultima", report)
        self.assertIn("non portate: DOGE", report)

    def test_price_points_stay_on_one_line(self):
        text = self.out.read_text(encoding="utf-8")
        self.assertIn('["2024-01-03", 40000.0]', text)

    def test_output_is_deterministic(self):
        _c, _b, again = m.convert(self.excel, self.corrections)
        self.assertEqual(again, self.registry)


if __name__ == "__main__":
    unittest.main()
