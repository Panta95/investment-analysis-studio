"""The policy is enforced before network access, independently of the UI."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

import _temp
from _api_support import ApiTestCase
from app.core.diagnostics import diagnostics
from app.db import automation as store
from app.db.instrument_cards import (
    get_instrument_card,
    insert_instrument_card,
    update_instrument_card,
)
from app.db.schema import init_db
from app.schemas.automation import AutomationPolicy
from app.schemas.instrument_card import HoldingRefreshRequest
from app.services.automation import AutomationManager, due_tasks
from app.services.backups import BackupService
from app.services.errors import ConflictError
from app.services.holding_snapshots import HoldingSnapshotService, refresh_holdings
from app.services.portfolios import PortfolioService


class HoldingsPolicyTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.card = insert_instrument_card(
            {
                "primary_identifier": "IE00B4L5Y983",
                "morningstar_item_range": 0,
                "status": "active",
                "primary_identifier_type": "isin",
                "isin": "IE00B4L5Y983",
                "name": "ETF test",
                "instrument_type": "etf",
                "currency": "EUR",
                "exchange": "XMIL",
            }
        )
        self.provider = Mock()
        self.service = HoldingSnapshotService(morningstar_service=self.provider)

    def policy(self, value):
        return update_instrument_card(
            self.card["id"],
            {"holdings_download_policy": value},
            {"holdings_download_policy"},
        )

    def csv(self):
        return self.service.refresh(
            self.card["id"],
            HoldingRefreshRequest(
                source_type="manual_csv",
                csv_text="Ticker,Name,ISIN,Weight (%),Sector,Country\nAAPL,Apple,US0378331005,100,Technology,United States\n",
                file_name="holdings.csv",
                set_as_selected=True,
            ),
        )

    def test_default_and_backup_preserve_policy(self):
        self.assertEqual(self.card["holdings_download_policy"], "enabled")
        self.policy("not_applicable")
        snapshot = self.csv()
        backup = BackupService().create()
        with _temp.overridden_settings(
            db_path=Path(backup.directory) / backup.filename
        ):
            init_db()
            card = get_instrument_card(self.card["id"])
            self.assertEqual(card["holdings_download_policy"], "not_applicable")
            self.assertEqual(card["selected_snapshot"]["id"], snapshot.id)

    def test_all_remote_entrypoints_block_even_with_force_but_csv_works(self):
        for policy in ("paused", "not_applicable"):
            self.policy(policy)
            for automatic in (False, True):
                with self.assertRaises(ConflictError):
                    self.service.refresh(
                        self.card["id"], HoldingRefreshRequest(), automatic=automatic
                    )
            # Deliberately pass the old enabled card: the service must re-read it.
            outcome = refresh_holdings(self.card["id"], self.card, force=True)
            self.assertEqual(outcome.status, "skipped")
            self.assertEqual(
                outcome.error_code,
                "holdings_download_paused"
                if policy == "paused"
                else "holdings_not_applicable",
            )
            self.assertTrue(self.csv().is_selected)
        self.provider.fetch_holdings.assert_not_called()

    def test_api_conflict_and_policy_permissions(self):
        self.setup_and_login()
        path = f"/api/cards/{self.card['id']}"
        self.assertEqual(
            self.client.patch(
                path, json={"holdings_download_policy": "paused"}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                path, json={"holdings_download_policy": None}
            ).status_code,
            422,
        )
        response = self.client.post(path + "/holdings/refresh", json={})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "holdings_download_paused")
        self.client.post(
            "/api/users", json={"username": "member", "password": "password-sicura"}
        )
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-sicura"},
        )
        self.assertEqual(
            self.client.patch(
                path, json={"holdings_download_policy": "enabled"}
            ).status_code,
            403,
        )

    def test_creation_and_unrelated_edits_preserve_explicit_policy(self):
        self.setup_and_login()
        response = self.client.post(
            "/api/cards",
            json={
                "primary_identifier": "IE00BK5BQT80",
                "isin": "IE00BK5BQT80",
                "name": "ETF senza holdings",
                "instrument_type": "etf",
                "currency": "EUR",
                "exchange": "XMIL",
                "yahoo_symbol": "TESTNEW.MI",
                "holdings_download_policy": "not_applicable",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        card = response.json()
        self.assertEqual(card["holdings_download_policy"], "not_applicable")
        changed = self.client.patch(
            f"/api/cards/{card['id']}", json={"name": "Nome corretto"}
        )
        self.assertEqual(changed.json()["holdings_download_policy"], "not_applicable")
        self.assertEqual(changed.json()["holding_snapshots"], [])

    def test_scheduler_excludes_paused_even_on_calendar_failure(self):
        policy = AutomationPolicy(
            enabled=True,
            holdings_enabled=True,
            history_enabled=False,
            quotes_enabled=False,
            fx_enabled=False,
        )
        now = datetime(2026, 10, 10, 12, tzinfo=UTC)
        for mode in ("paused", "not_applicable"):
            card = self.policy(mode)
            self.assertEqual(due_tasks(policy, now, [card], {}), [])
            with patch(
                "app.services.automation.expected_session",
                side_effect=ValueError("invalid calendar"),
            ):
                self.assertEqual(due_tasks(policy, now, [card], {}), [])

    def test_not_applicable_keeps_actual_coverage_without_missing_holdings_warning(
        self,
    ):
        service = PortfolioService()
        position = {
            **self.card,
            "card_id": self.card["id"],
            "id": "position",
            "weight_pct": 100,
            "holdings_download_policy": "not_applicable",
        }
        built = service._build_position(position, "weights")
        self.assertFalse(built.holdings_available)
        self.assertTrue(any("Holdings non previste" in w for w in built.warnings))
        self.assertFalse(any("Nessuno snapshot" in w for w in built.warnings))

    def test_policy_save_waits_for_inflight_download_and_blocks_next(self):
        entered, release, save_started = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )

        def download(*args):
            entered.set()
            self.assertTrue(release.wait(5))
            raise RuntimeError("simulated provider failure")

        def save():
            save_started.set()
            return self.policy("paused")

        with (
            patch.object(self.service, "_refresh_morningstar", side_effect=download),
            ThreadPoolExecutor(2) as pool,
        ):
            current = pool.submit(
                self.service.refresh, self.card["id"], HoldingRefreshRequest()
            )
            self.assertTrue(entered.wait(5))
            saving = pool.submit(save)
            self.assertTrue(save_started.wait(5))
            self.assertFalse(saving.done())
            release.set()
            with self.assertRaises(RuntimeError):
                current.result(timeout=5)
            self.assertEqual(
                saving.result(timeout=5)["holdings_download_policy"], "paused"
            )
            with self.assertRaises(ConflictError):
                self.service.refresh(self.card["id"], HoldingRefreshRequest())

    def test_returned_automation_error_has_level_and_run_context(self):
        policy = AutomationPolicy(
            enabled=True, holdings_enabled=False, quotes_enabled=False, fx_enabled=False
        )
        store.save_policy(policy)
        diagnostics.start(self.test_dir / "diagnostics")
        try:
            manager = AutomationManager(
                clock=lambda: datetime(2026, 10, 10, 12, tzinfo=UTC),
                downloader=lambda *args: {
                    "status": "error",
                    "error_code": "empty_data",
                    "provider": "yahoo",
                },
            )
            self.assertTrue(manager.run_one())
            events = diagnostics.events(level="ERROR")["events"]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["card_id"], self.card["id"])
            self.assertEqual(events[0]["activity"], "history")
            self.assertTrue(events[0]["operation_id"])
            self.assertEqual(events[0]["error_code"], "empty_data")
        finally:
            diagnostics.close()
            diagnostics.directory = None
            diagnostics.buffer.clear()
