from __future__ import annotations

import unittest

from app.services.holdings_normalization import normalize_holding_records


def _records(weights: list[float]) -> list[dict[str, object]]:
    return [
        {"name": f"Titolo {index}", "isin": f"XX{index:010d}", "weighting": weight}
        for index, weight in enumerate(weights)
    ]


class WeightMultiplierTests(unittest.TestCase):
    def test_fractions_are_converted_to_percentages(self) -> None:
        rows, diagnostics = normalize_holding_records(
            _records([0.6, 0.3, 0.1]), limit=10
        )

        self.assertAlmostEqual(rows[0]["weight_pct"], 60.0)
        self.assertAlmostEqual(diagnostics["weight_sum"], 100.0, places=4)

    def test_percentages_are_left_untouched(self) -> None:
        rows, diagnostics = normalize_holding_records(
            _records([60.0, 30.0, 10.0]), limit=10
        )

        self.assertAlmostEqual(rows[0]["weight_pct"], 60.0)
        self.assertAlmostEqual(diagnostics["weight_sum"], 100.0, places=4)

    def test_many_small_percentages_are_not_multiplied(self) -> None:
        """Un ETF equal-weight o obbligazionario diversificato ha ogni peso sotto
        l'1,5% pur essendo gia' espresso in percentuale: la somma, non il massimo,
        distingue le frazioni dalle percentuali."""
        weights = [0.2] * 500  # 500 posizioni allo 0,2% -> somma 100%
        rows, diagnostics = normalize_holding_records(_records(weights), limit=500)

        self.assertAlmostEqual(rows[0]["weight_pct"], 0.2, places=6)
        self.assertAlmostEqual(diagnostics["weight_sum"], 100.0, places=4)

    def test_truncated_percentages_are_not_multiplied(self) -> None:
        """Fondo sintetico troncato a 10.000 righe, peso massimo 0,34%,
        somma 88% (il resto e' oltre il limite di righe del provider)."""
        weights = [0.34] + [0.0088] * 9_999  # somma ~88, massimo 0,34
        rows, diagnostics = normalize_holding_records(_records(weights), limit=500)

        self.assertAlmostEqual(rows[0]["weight_pct"], 0.34, places=6)
        self.assertLess(diagnostics["weight_sum"], 105.0)

    def test_fractions_summing_below_one_are_still_converted(self) -> None:
        """Frazioni troncate: somma 0,6 (cioe' il 60%) -> vanno moltiplicate."""
        rows, diagnostics = normalize_holding_records(
            _records([0.3, 0.2, 0.1]), limit=10
        )

        self.assertAlmostEqual(rows[0]["weight_pct"], 30.0, places=6)
        self.assertAlmostEqual(diagnostics["weight_sum"], 60.0, places=4)


class TruncationDiagnosticsTests(unittest.TestCase):
    def test_weight_sum_describes_the_rows_actually_kept(self) -> None:
        """Lo stato dello snapshot deve riflettere cio' che finisce in database,
        non cio' che il provider aveva restituito prima della troncatura."""
        rows, diagnostics = normalize_holding_records(_records([0.5] * 200), limit=100)

        self.assertEqual(len(rows), 100)
        self.assertAlmostEqual(diagnostics["weight_sum"], 50.0, places=4)
        self.assertAlmostEqual(diagnostics["weight_sum_provider"], 100.0, places=4)
        self.assertEqual(diagnostics["rows_returned"], 100)
        self.assertEqual(diagnostics["rows_normalized"], 200)

    def test_raw_provider_record_is_not_persisted_per_row(self) -> None:
        rows, _ = normalize_holding_records(_records([100.0]), limit=10)

        self.assertNotIn("raw", rows[0])


if __name__ == "__main__":
    unittest.main()
