"""Snapshot stabili, migrazione v2 e ritenzione con date sparse."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date
from types import SimpleNamespace
from unittest.mock import Mock

from _api_support import ApiTestCase
from app.db.connection import get_connection
from app.db.instrument_cards import (
    get_asset_allocation,
    get_instrument_card,
    insert_holding_snapshot,
    insert_instrument_card,
    list_holding_snapshots,
    upsert_asset_allocation,
)
from app.schemas.automation import RetentionPolicy
from app.schemas.instrument_card import HoldingRefreshRequest
from app.services.holding_retention import months_before, prune_holdings
from app.services.holding_snapshots import HoldingSnapshotError, HoldingSnapshotService


class AutomaticHoldingsTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.card = insert_instrument_card(
            {
                "morningstar_item_range": 0,
                "status": "active",
                "primary_identifier": "IE00B4L5Y983",
                "primary_identifier_type": "isin",
                "isin": "IE00B4L5Y983",
                "name": "Fondo test",
                "instrument_type": "etf",
                "currency": "EUR",
            }
        )["id"]
        self.response = SimpleNamespace(
            fund={"code": "TEST"},
            rows=[
                {"name": "A", "weight_pct": 60.0, "position": 1},
                {"name": "B", "weight_pct": 40.0, "position": 2},
            ],
            as_of="2026-01-10",
            diagnostics={"weight_sum": 100},
            raw_metadata={
                "exposures": {
                    "source": "morningstar",
                    "sectors": [{"label": "Tech", "weight_pct": 100}],
                }
            },
            exposures={
                "source": "morningstar",
                "sectors": [{"label": "Tech", "weight_pct": 100}],
            },
            asset_allocation={
                "equity": 100,
                "bond": 0,
                "cash": 0,
                "other": 0,
                "not_classified": 0,
                "as_of": "2026-01-10",
            },
        )
        self.provider = Mock(fetch_holdings=Mock(return_value=self.response))
        self.service = HoldingSnapshotService(morningstar_service=self.provider)

    def refresh(self):
        return self.service.refresh(self.card, HoldingRefreshRequest(), automatic=True)

    def snapshot(self, day, *, source="morningstar", selected=False, fetched=None):
        return insert_holding_snapshot(
            self.card,
            {
                "source_type": source,
                "as_of": day,
                "fetched_at": fetched or f"{day}T12:00:00Z",
                "rows_count": 1,
                "status": "ok",
                "weight_sum": 100,
            },
            [{"name": "A", "weight_pct": 100}],
            set_as_selected=selected,
        )["id"]

    def test_row_order_and_transport_fields_do_not_make_duplicates(self):
        first = self.refresh()
        self.response.rows = [
            {**row, "position": index, "raw": {"volatile": True}}
            for index, row in enumerate(reversed(self.response.rows), 1)
        ]
        self.response.raw_metadata["session_cache"] = {"status": "renewed"}
        second = self.refresh()
        self.assertEqual(first.id, second.id)
        self.assertTrue(second.unchanged)
        self.assertEqual(len(list_holding_snapshots(self.card)), 1)

    def test_new_date_or_changed_weights_create_snapshot(self):
        first = self.refresh()
        self.response.as_of = "2026-01-11"
        second = self.refresh()
        self.response.rows[0]["weight_pct"] = 59
        third = self.refresh()
        self.assertEqual(len({first.id, second.id, third.id}), 3)

    def test_concurrent_acquisitions_are_atomic(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            snapshots = list(executor.map(lambda _: self.refresh(), range(2)))
        self.assertEqual(snapshots[0].id, snapshots[1].id)
        self.assertEqual(len(list_holding_snapshots(self.card)), 1)

    def test_weekly_acquisition_does_not_use_thirty_day_skip(self):
        self.refresh()
        self.refresh()
        self.assertEqual(self.provider.fetch_holdings.call_count, 2)

    def test_manual_csv_selection_and_allocation_are_preserved(self):
        pinned = self.snapshot("2026-01-01", source="manual_csv", selected=True)
        upsert_asset_allocation(self.card, {"equity": 30, "bond": 70, "cash": 0})
        downloaded = self.refresh()
        self.assertNotEqual(downloaded.id, pinned)
        self.assertEqual(
            get_instrument_card(self.card)["selected_snapshot"]["id"], pinned
        )
        self.assertEqual(get_asset_allocation(self.card)["equity"], 30)

    def test_older_provider_result_does_not_regress_selection_or_allocation(self):
        current = self.refresh()
        self.response.as_of = "2025-12-01"
        self.response.asset_allocation["equity"] = 20
        older = self.refresh()
        self.assertNotEqual(older.id, current.id)
        self.assertEqual(
            get_instrument_card(self.card)["selected_snapshot"]["id"], current.id
        )
        self.assertEqual(get_asset_allocation(self.card)["equity"], 100)

    def test_invalid_empty_snapshot_does_not_replace_current(self):
        current = self.refresh()
        self.response.rows = []
        self.response.as_of = "2026-01-11"
        with self.assertRaises(HoldingSnapshotError):
            self.refresh()
        self.assertEqual(
            get_instrument_card(self.card)["selected_snapshot"]["id"], current.id
        )

    def test_all_four_retention_bands_preserve_newest_and_sparse_periods(self):
        days = [
            "2026-09-15",
            "2026-09-16",
            "2026-09-23",  # weekly
            "2026-08-03",
            "2026-08-29",
            "2026-07-20",  # monthly
            "2026-04-03",
            "2026-06-30",
            "2024-01-02",
            "2024-03-31",  # quarterly
            "2022-01-01",
            "2022-12-31",
            "2020-06-10",
        ]  # annual
        ids = {day: self.snapshot(day) for day in days}
        removed = prune_holdings(self.card, RetentionPolicy(), date(2026, 10, 11))
        remaining = {row["as_of"] for row in list_holding_snapshots(self.card)}
        expected = {
            "2026-09-16",
            "2026-09-23",
            "2026-08-29",
            "2026-07-20",
            "2026-06-30",
            "2024-03-31",
            "2022-12-31",
            "2020-06-10",
        }
        self.assertEqual(remaining, expected)
        self.assertEqual(removed, len(days) - len(expected))
        with get_connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM holding_snapshot_rows WHERE snapshot_id=?",
                    (ids["2022-01-01"],),
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM instrument_holdings_sources WHERE snapshot_key=?",
                    (ids["2022-01-01"],),
                ).fetchone()[0],
                0,
            )
        self.assertEqual(
            prune_holdings(self.card, RetentionPolicy(), date(2026, 10, 11)), 0
        )

    def test_selected_and_manual_are_always_protected(self):
        pinned = self.snapshot("2022-01-01", selected=True)
        manual = self.snapshot("2022-02-01", source="manual_csv")
        newest = self.snapshot("2022-12-31")
        self.snapshot("2022-03-01")
        self.assertEqual(
            prune_holdings(self.card, RetentionPolicy(), date(2026, 10, 11)), 1
        )
        self.assertEqual(
            {row["id"] for row in list_holding_snapshots(self.card)},
            {pinned, manual, newest},
        )

    def test_missing_asof_uses_download_date_and_latest_fetch_breaks_ties(self):
        self.snapshot(None, fetched="2022-01-10T12:00:00Z")
        keep = self.snapshot(None, fetched="2022-12-20T12:00:00Z")
        first = self.snapshot("2026-08-01", fetched="2026-08-02T12:00:00Z")
        latest = self.snapshot("2026-08-01", fetched="2026-08-03T12:00:00Z")
        prune_holdings(self.card, RetentionPolicy(), date(2026, 10, 11))
        ids = {row["id"] for row in list_holding_snapshots(self.card)}
        self.assertEqual(ids, {keep, latest})
        self.assertNotIn(first, ids)

    def test_cutoffs_use_calendar_months_and_leap_year(self):
        self.assertEqual(months_before(date(2024, 3, 31), 1), date(2024, 2, 29))
        self.assertEqual(months_before(date(2024, 2, 29), 12), date(2023, 2, 28))
        # Le date sul confine rimangono nella fascia più dettagliata.
        days = [
            "2026-09-10",
            "2026-09-11",
            "2026-09-12",
            "2026-07-10",
            "2026-07-11",
            "2026-07-12",
            "2023-10-10",
            "2023-10-11",
            "2023-12-31",
        ]
        for day in days:
            self.snapshot(day)
        prune_holdings(self.card, RetentionPolicy(), date(2026, 10, 11))
        self.assertEqual(
            {row["as_of"] for row in list_holding_snapshots(self.card)},
            {
                "2026-09-10",
                "2026-09-12",
                "2026-07-10",
                "2026-07-12",
                "2023-10-10",
                "2023-12-31",
            },
        )

    def test_retention_rolls_back_if_delete_fails(self):
        old = self.snapshot("2022-01-01")
        self.snapshot("2022-12-31")
        with get_connection() as db:
            db.execute(
                "CREATE TRIGGER prevent_delete BEFORE DELETE ON holding_snapshots BEGIN SELECT RAISE(ABORT, 'test'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            prune_holdings(self.card, RetentionPolicy(), date(2026, 10, 11))
        with get_connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM instrument_holdings_sources WHERE snapshot_key=?",
                    (old,),
                ).fetchone()[0],
                1,
            )
        self.assertEqual(len(list_holding_snapshots(self.card)), 2)

    def test_scheduler_adapter_downloads_then_prunes_even_when_unchanged(self):
        from datetime import datetime
        from unittest.mock import patch

        from app.schemas.automation import AutomationPolicy
        from app.services.automation import acquire, task

        self.snapshot("2022-01-01")
        self.snapshot("2022-12-31")
        item = task(
            "holdings", self.card, "Fondo", "2026-01-10", "2026-01-10:2026-01-11"
        )
        now = datetime(2026, 1, 11, 10, tzinfo=UTC)
        with patch(
            "app.services.automation.HoldingSnapshotService", return_value=self.service
        ):
            result = acquire(item, AutomationPolicy(), now)
            unchanged = acquire(item, AutomationPolicy(), now)
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["removed_snapshots"], 1)
        self.assertEqual(unchanged["status"], "unchanged")
        self.assertEqual(unchanged["removed_snapshots"], 0)
        self.assertEqual(len(list_holding_snapshots(self.card)), 2)

    def test_undated_old_duplicate_cannot_regress_selected_composition(self):
        self.response.as_of = None
        old = self.refresh()
        with get_connection() as db:
            db.execute(
                "UPDATE holding_snapshots SET fetched_at='2024-01-01T10:00:00Z' WHERE id=?",
                (old.id,),
            )
        self.response.as_of = "2026-01-10"
        current = self.refresh()
        self.response.as_of = None
        self.response.asset_allocation["equity"] = 20
        duplicate = self.refresh()
        self.assertEqual(duplicate.id, old.id)
        self.assertTrue(duplicate.unchanged)
        self.assertEqual(
            get_instrument_card(self.card)["selected_snapshot"]["id"], current.id
        )
        self.assertEqual(get_asset_allocation(self.card)["equity"], 100)
