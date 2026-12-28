from __future__ import annotations

import unittest
from datetime import date

import pandas as pd

from app.schemas.market import AnalysisInstrumentInput, AnalysisRequest
from app.services.analysis_frames import build_rolling_frame


class RollingReturnPositionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.series = {
            "TEST": pd.DataFrame(
                {
                    "date": pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"]),
                    "price": [100.0, 110.0, 121.0],
                }
            )
        }

    def _rolling(self, position: str) -> pd.DataFrame:
        return build_rolling_frame(
            series_by_symbol=self.series,
            requested_start=date(2026, 1, 1),
            requested_end=date(2026, 1, 3),
            rolling_window_value=1,
            rolling_window_unit="day",
            rolling_window_position=position,
        )

    def test_end_is_the_backward_compatible_default(self) -> None:
        request = AnalysisRequest(
            instruments=[AnalysisInstrumentInput(provider="yahoo", symbol="TEST")],
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 3),
        )

        self.assertEqual(request.rolling_window_position, "end")

    def test_position_changes_only_the_dates(self) -> None:
        at_end = self._rolling("end")
        at_start = self._rolling("start")

        self.assertEqual(
            at_end["date"].dt.strftime("%Y-%m-%d").tolist(),
            ["2026-01-02", "2026-01-03"],
        )
        self.assertEqual(
            at_start["date"].dt.strftime("%Y-%m-%d").tolist(),
            ["2026-01-01", "2026-01-02"],
        )
        self.assertEqual(at_end["TEST"].tolist(), at_start["TEST"].tolist())
        self.assertAlmostEqual(float(at_end.iloc[0]["TEST"]), 10.0)
        self.assertAlmostEqual(float(at_end.iloc[1]["TEST"]), 10.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
