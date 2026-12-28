from __future__ import annotations

import unittest

from app.services.price_anomalies import detect_spikes


def _series(values: list[tuple[str, float]]) -> list[dict[str, object]]:
    return [{"date": d, "price": p} for d, p in values]


class DetectSpikesTests(unittest.TestCase):
    def test_flags_spike_that_reverts(self) -> None:
        points = _series(
            [
                ("2024-01-01", 100.0),
                ("2024-01-02", 101.0),
                ("2024-01-03", 100.5),
                ("2024-01-04", 140.0),  # spike +39%
                ("2024-01-05", 101.0),  # rientra
                ("2024-01-06", 102.0),
                ("2024-01-07", 101.5),
            ]
        )
        candidates = detect_spikes(points)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["date"], "2024-01-04")
        self.assertEqual(candidates[0]["reason"], "spike-rientro")
        self.assertGreater(candidates[0]["pct_change"], 30)

    def test_ignores_normal_volatility(self) -> None:
        points = _series([(f"2024-02-{d:02d}", 100.0 + d) for d in range(1, 20)])
        self.assertEqual(detect_spikes(points), [])

    def test_does_not_flag_step_change_that_stays(self) -> None:
        # Un salto grande ma che NON rientra (nuovo livello): non e' un errore.
        points = _series(
            [
                ("2024-03-01", 100.0),
                ("2024-03-02", 100.5),
                ("2024-03-03", 101.0),
                ("2024-03-04", 140.0),
                ("2024-03-05", 141.0),
                ("2024-03-06", 140.5),
                ("2024-03-07", 141.5),
            ]
        )
        self.assertEqual(detect_spikes(points), [])

    def test_flags_spike_on_last_point(self) -> None:
        points = _series(
            [
                ("2024-04-01", 100.0),
                ("2024-04-02", 100.5),
                ("2024-04-03", 101.0),
                ("2024-04-04", 100.5),
                ("2024-04-05", 160.0),  # ultimo punto anomalo, senza domani
            ]
        )
        candidates = detect_spikes(points)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["date"], "2024-04-05")
        self.assertEqual(candidates[0]["reason"], "ultimo-punto")
        self.assertIsNone(candidates[0]["next_price"])

    def test_short_series_returns_nothing(self) -> None:
        self.assertEqual(detect_spikes(_series([("2024-01-01", 100.0)])), [])

    def test_skips_non_numeric_and_non_positive(self) -> None:
        points = [
            {"date": "2024-01-01", "price": 100.0},
            {"date": "2024-01-02", "price": None},
            {"date": "2024-01-03", "price": 0},
            {"date": "2024-01-04", "price": 101.0},
            {"date": "2024-01-05", "price": 100.5},
        ]
        # Non deve sollevare: filtra i punti non validi.
        self.assertEqual(detect_spikes(points), [])


if __name__ == "__main__":
    unittest.main()
