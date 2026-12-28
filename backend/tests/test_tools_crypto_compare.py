"""La prova del nove delle cripto (tools/checks/crypto_excel_compare.py): le parti pure.

Il confronto vero legge l'Excel dell'utente e una sandbox, e si esegue a mano; qui si
provano i nomi degli scarti, i prezzi del giorno e il confronto degli strati.
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "checks" / "crypto_excel_compare.py"
D = Decimal


def _load():
    sys.path.insert(0, str(ROOT / "tools" / "crypto"))
    spec = importlib.util.spec_from_file_location("crypto_excel_compare_probe", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # le dataclass cercano il modulo per nome
    spec.loader.exec_module(module)
    return module


compare = _load()


class CompareTests(unittest.TestCase):
    def test_gaps_need_a_name_except_small_rounding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "scarti.toml"
            path.write_text(
                '[[scarto]]\nfase = "2024"\nasset = "BTC"\nnome = "A1"\neur = 140\n',
                encoding="utf-8",
            )
            names = compare.Explanations(path)
            gap = compare.Gap("2024", "BTC", D("1140.4"), D("1000"), "eur")
            self.assertEqual(names.name(gap), "A1")
            # L'importo atteso vale entro un euro.
            far = compare.Gap("2024", "BTC", D("1150"), D("1000"), "eur")
            self.assertIsNone(names.name(far))
            small = compare.Gap("2023", "ETH", D("10.2"), D("10"), "eur")
            self.assertTrue(names.name(small).startswith("arrotondamento"))
            total = compare.Gap("2023", "*", D("10.2"), D("10"), "eur")
            self.assertIsNone(names.name(total))
            self.assertEqual(names.unused(), [])

    def test_one_name_can_cover_several_phases_and_assets(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "scarti.toml"
            path.write_text(
                '[[scarto]]\nfase = ["2024", "oggi"]\nasset = ["CRO", "SOL"]\n'
                'nome = "R7"\n',
                encoding="utf-8",
            )
            names = compare.Explanations(path)
            for phase, asset in (("2024", "CRO"), ("oggi", "SOL")):
                gap = compare.Gap(phase, asset, D(10), D(0), "eur")
                self.assertEqual(names.name(gap), "R7")
            self.assertIsNone(
                names.name(compare.Gap("2025", "CRO", D(10), D(0), "eur"))
            )
            self.assertIsNone(
                names.name(compare.Gap("2024", "ETH", D(10), D(0), "eur"))
            )

    def test_the_price_of_a_missing_day_is_the_last_of_the_week(self):
        points = {"2024-12-28": D(10), "2024-12-30": D(11)}
        self.assertEqual(compare.price_on(points, "2024-12-31"), D(11))
        self.assertIsNone(compare.price_on({"2024-12-01": D(9)}, "2024-12-31"))

    def test_lots_are_compared_by_cost_and_optionally_by_quantity(self):
        gaps = []
        totals = compare.compare_lots(
            "apertura",
            {"BTC": (D(1), D("100.004")), "ETH": (D(2), D(50))},
            {"BTC": (D(1), D(100)), "ETH": (D("2.5"), D(50))},
            gaps,
            quantities=True,
        )
        self.assertEqual(totals, (D("150.004"), D(150)))
        self.assertEqual([(g.asset, g.unit) for g in gaps], [("ETH", "q")])


if __name__ == "__main__":
    unittest.main()
