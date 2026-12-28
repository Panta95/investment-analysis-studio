"""Calendari reali, ricevute persistenti, recupero e confine amministrativo."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from threading import Event, Thread
from unittest.mock import Mock, patch

import _temp
from _api_support import ApiTestCase
from app.db import automation as store
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.schemas.automation import AutomationPolicy
from app.services.automation import AutomationManager, acquire, due_tasks, overview
from app.services.market_calendar import (
    daily_cutoff,
    expected_session,
    holdings_due,
    next_history,
    quote_slot,
    resolve_calendar,
)
from app.services.presence import Presence
from app.services.price_freshness import expected_price_session, last_expected_session


def instant(value):
    return datetime.fromisoformat(value).astimezone(UTC)


def card(kind="etf", **extra):
    return {
        "id": "test",
        "name": "ETF prova",
        "instrument_type": kind,
        "exchange": "XMIL",
        "yahoo_symbol": "TEST.MI",
        **extra,
    }


class CalendarTests(unittest.TestCase):
    def setUp(self):
        # Il giro del mattino: la seduta del giorno prima.
        self.policy = AutomationPolicy(
            enabled=True, fx_enabled=False, history_time="10:00"
        )

    def test_friday_is_downloaded_saturday_not_monday(self):
        friday = instant("2026-10-09T20:00:00+02:00")
        self.assertEqual(
            next_history("XMIL", friday, self.policy).date(), date(2026, 10, 10)
        )
        saturday = instant("2026-10-10T11:00:00+02:00")
        monday = instant("2026-10-12T11:00:00+02:00")
        self.assertEqual(
            expected_session("XMIL", daily_cutoff(saturday, self.policy)),
            date(2026, 10, 9),
        )
        self.assertEqual(
            expected_session("XMIL", daily_cutoff(monday, self.policy)),
            date(2026, 10, 9),
        )
        self.assertEqual(
            next_history("XMIL", saturday, self.policy).date(), date(2026, 10, 13)
        )

    def test_milan_and_new_york_have_different_holidays(self):
        now = instant("2026-07-03T16:00:00+02:00")
        self.assertIsNotNone(quote_slot("XMIL", now, self.policy))
        self.assertIsNone(quote_slot("XNYS", now, self.policy))

    def test_early_close_and_lunch_break(self):
        self.assertIsNotNone(
            quote_slot("XNYS", instant("2026-11-27T17:30:00Z"), self.policy)
        )
        self.assertIsNone(
            quote_slot("XNYS", instant("2026-11-27T18:30:00Z"), self.policy)
        )
        self.assertIsNone(
            quote_slot("XHKG", instant("2026-10-09T04:30:00Z"), self.policy)
        )
        self.assertIsNotNone(
            quote_slot("XHKG", instant("2026-10-09T05:30:00Z"), self.policy)
        )

    def test_local_window_restricts_session(self):
        policy = self.policy.model_copy(update={"market_windows": {}})
        policy = AutomationPolicy(
            **{
                **policy.model_dump(),
                "market_windows": {"XMIL": {"start": "10:00", "end": "12:00"}},
            }
        )
        self.assertIsNone(
            quote_slot("XMIL", instant("2026-10-09T09:30:00+02:00"), policy)
        )
        self.assertIsNotNone(
            quote_slot("XMIL", instant("2026-10-09T10:29:00+02:00"), policy)
        )
        self.assertIsNone(
            quote_slot("XMIL", instant("2026-10-09T12:00:00+02:00"), policy)
        )
        self.assertIsNone(
            quote_slot("XMIL", instant("2026-10-10T10:30:00+02:00"), policy)
        )

    def test_dst_uses_rome_not_host_timezone(self):
        before = daily_cutoff(instant("2026-03-28T10:00:00+01:00"), self.policy)
        after = daily_cutoff(instant("2026-03-29T10:00:00+02:00"), self.policy)
        self.assertEqual(before.astimezone(UTC).hour, 9)
        self.assertEqual(after.astimezone(UTC).hour, 8)
        self.assertIsNotNone(
            quote_slot("XNYS", instant("2026-03-09T13:30:00Z"), self.policy)
        )
        self.assertIsNone(
            quote_slot("XNYS", instant("2026-03-06T13:30:00Z"), self.policy)
        )

    def test_holdings_wait_for_history_after_good_friday(self):
        saturday = daily_cutoff(instant("2026-04-04T11:00:00+02:00"), self.policy)
        self.assertIsNone(holdings_due("XMIL", saturday, self.policy))
        wednesday = daily_cutoff(instant("2026-04-08T11:00:00+02:00"), self.policy)
        self.assertEqual(holdings_due("XMIL", wednesday, self.policy), date(2026, 4, 4))

    def test_listing_override_suffix_and_visible_fallback(self):
        item = card(exchange="XETRA", yahoo_symbol="TEST.MI")
        self.assertEqual(resolve_calendar(item, self.policy).name, "XETR")
        self.assertEqual(resolve_calendar(item, self.policy, quotes=True).name, "XMIL")
        self.assertTrue(
            resolve_calendar(
                card(exchange=None, yahoo_symbol=None), self.policy
            ).fallback
        )
        self.policy.card_calendars["test"] = "XNYS"
        self.assertEqual(resolve_calendar(item, self.policy, quotes=True).name, "XNYS")

    def test_quotes_only_for_quoted_kinds_and_with_someone_present(self):
        now = instant("2026-10-09T11:00:00+02:00")
        cards = [
            card(kind, id=kind)
            for kind in ["etf", "fund", "stock", "bond", "certificate", "index"]
        ]
        alone = due_tasks(self.policy, now, cards, {})
        self.assertFalse([row for row in alone if row["target"] == "quotes"])
        tasks = due_tasks(self.policy, now, cards, {}, arrival=now)
        self.assertEqual(
            {row["key"] for row in tasks if row["target"] == "quotes"},
            {"etf", "stock", "certificate"},
        )
        self.assertEqual(len([row for row in tasks if row["target"] == "history"]), 6)
        self.assertEqual(tasks[0]["target"], "quotes")

    def test_expected_session_context_does_not_leak(self):
        now = instant("2026-10-12T12:00:00Z")
        with expected_price_session(date(2026, 10, 8)):
            self.assertEqual(last_expected_session(now), date(2026, 10, 8))
        self.assertEqual(last_expected_session(now), date(2026, 10, 9))

    def test_nonexistent_time_moves_forward_and_repeated_time_runs_once(self):
        policy = self.policy.model_copy(update={"history_time": "02:30"})
        before = daily_cutoff(instant("2026-03-29T03:15:00+02:00"), policy)
        after = daily_cutoff(instant("2026-03-29T03:30:00+02:00"), policy)
        self.assertEqual(before.date(), date(2026, 3, 28))
        self.assertEqual(
            (after.date(), after.hour, after.minute), (date(2026, 3, 29), 3, 30)
        )
        first = daily_cutoff(instant("2026-10-25T02:35:00+02:00"), policy)
        repeated = daily_cutoff(instant("2026-10-25T02:15:00+01:00"), policy)
        self.assertEqual(first, repeated)
        self.assertEqual(first.date(), date(2026, 10, 25))


class EveningHistoryTests(unittest.TestCase):
    """Il giro delle 19:00 prende la seduta del giorno, se la borsa ha chiuso."""

    def setUp(self):
        self.policy = AutomationPolicy(enabled=True, fx_enabled=False)

    def test_default_is_the_evening_of_the_session(self):
        self.assertEqual(self.policy.history_time, "19:00")
        self.assertEqual(self.policy.quote_interval_minutes, 15)
        self.assertEqual(self.policy.history_retry_minutes, 120)
        friday = daily_cutoff(instant("2026-10-09T19:30:00+02:00"), self.policy)
        self.assertEqual(expected_session("XMIL", friday), date(2026, 10, 9))
        # New York chiude alle 22:00 italiane: alle 19:00 è ancora aperta.
        self.assertEqual(expected_session("XNYS", friday), date(2026, 10, 8))
        before = daily_cutoff(instant("2026-10-09T18:59:00+02:00"), self.policy)
        self.assertEqual(expected_session("XMIL", before), date(2026, 10, 8))

    def test_no_evening_run_without_a_new_session(self):
        friday = instant("2026-10-09T20:00:00+02:00")
        monday = next_history("XMIL", friday, self.policy)
        self.assertEqual((monday.date(), monday.hour), (date(2026, 10, 12), 19))
        # Dopo il cambio dell'ora il giro resta alle 19:00 italiane.
        sunday = instant("2026-10-25T12:00:00+01:00")
        after_dst = next_history("XMIL", sunday, self.policy)
        self.assertEqual(after_dst.astimezone(UTC).hour, 18)

    def test_easter_holidays_have_no_evening_run(self):
        # Venerdì santo e Pasquetta Milano è chiusa.
        thursday = instant("2026-04-02T20:00:00+02:00")
        self.assertEqual(
            next_history("XMIL", thursday, self.policy).date(), date(2026, 4, 7)
        )


class AutomationTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.now = instant("2026-10-10T11:00:00+02:00")
        self.card = insert_instrument_card(
            {
                "morningstar_item_range": 0,
                "status": "active",
                "primary_identifier": "TEST.MI",
                "primary_identifier_type": "ticker",
                "instrument_type": "stock",
                "name": "Titolo test",
                "currency": "EUR",
                "exchange": "XMIL",
                "yahoo_symbol": "TEST.MI",
            }
        )
        self.policy = AutomationPolicy(
            enabled=True,
            fx_enabled=False,
            holdings_enabled=False,
            quotes_enabled=False,
            history_time="10:00",
        )
        store.save_policy(self.policy)
        self.download = Mock(return_value={"status": "updated", "message": "ok"})
        self.presence = Presence()
        self.manager = AutomationManager(
            clock=lambda: self.now, downloader=self.download, presence=self.presence
        )

    def test_one_cumulative_run_after_restart_no_weekend_duplicates(self):
        self.assertTrue(self.manager.run_one())
        self.assertFalse(self.manager.run_one())
        self.now = instant("2026-10-12T11:00:00+02:00")
        self.assertFalse(
            AutomationManager(
                clock=lambda: self.now, downloader=self.download
            ).run_one()
        )
        self.now = instant("2026-10-16T11:00:00+02:00")
        self.assertTrue(self.manager.run_one())
        self.assertEqual(self.download.call_count, 2)
        self.assertEqual(self.download.call_args.args[0]["expected"], "2026-10-15")

    def test_late_close_retried_every_interval_until_published(self):
        self.manager.save(
            self.policy.model_copy(
                update={"history_time": "19:00", "history_retry_minutes": 60}
            )
        )
        self.now = instant("2026-10-09T19:00:00+02:00")
        self.download.return_value = {"status": "pending"}
        self.assertTrue(self.manager.run_one())
        self.now = instant("2026-10-09T19:45:00+02:00")
        self.assertFalse(self.manager.run_one())
        self.now = instant("2026-10-09T20:00:00+02:00")
        self.assertTrue(self.manager.run_one())
        self.assertFalse(self.manager.run_one())
        self.download.return_value = {"status": "updated"}
        self.now = instant("2026-10-09T21:05:00+02:00")
        self.assertTrue(self.manager.run_one())
        self.now = instant("2026-10-09T23:00:00+02:00")
        self.assertFalse(self.manager.run_one())
        self.assertEqual({row["expected_date"] for row in store.runs()}, {"2026-10-09"})
        self.assertEqual(self.download.call_count, 3)

    def test_errors_are_not_retried_within_the_day(self):
        self.download.return_value = {"status": "error"}
        self.assertTrue(self.manager.run_one())
        self.now = instant("2026-10-10T15:00:00+02:00")
        self.assertFalse(self.manager.run_one())

    def test_late_data_retries_daily_including_closed_days(self):
        self.download.return_value = {"status": "pending", "message": "Non pubblicato"}
        self.assertTrue(self.manager.run_one())
        self.assertFalse(self.manager.run_one())
        self.now = instant("2026-10-11T11:00:00+02:00")
        self.download.return_value = {"status": "unchanged"}
        self.assertTrue(self.manager.run_one())
        self.now = instant("2026-10-12T11:00:00+02:00")
        self.assertFalse(self.manager.run_one())

    def test_error_isolated_and_retry_does_not_repeat_success(self):
        second = insert_instrument_card(
            {
                "morningstar_item_range": 0,
                "status": "active",
                "primary_identifier": "OTHER.MI",
                "primary_identifier_type": "ticker",
                "name": "Altro",
                "instrument_type": "stock",
                "currency": "EUR",
                "exchange": "XMIL",
            }
        )
        self.download.side_effect = [
            RuntimeError("provider fermo"),
            {"status": "updated"},
        ]
        self.assertTrue(self.manager.run_one())
        self.assertTrue(self.manager.run_one())
        self.assertFalse(self.manager.run_one())
        self.assertEqual({row["status"] for row in store.runs()}, {"error", "updated"})
        self.assertIn(second["id"], {row["item_key"] for row in store.runs()})

    def test_interrupted_claim_retried_without_replaying_completed(self):
        item = due_tasks(self.policy, self.now, store.cards(), store.states())[0]
        store.claim(item, self.now)
        self.assertFalse(self.manager.run_one())
        store.recover_interrupted()
        self.assertTrue(self.manager.run_one())
        self.assertEqual(
            {row["status"] for row in store.runs()}, {"updated", "interrupted"}
        )

    def test_concurrent_ticks_claim_only_once(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(lambda _: self.manager.run_one(), range(2)))
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(len(store.runs()), 1)

    def test_disable_allows_current_download_but_no_next(self):
        started, release = Event(), Event()

        def slow(*args):
            started.set()
            self.assertTrue(release.wait(5))
            return {"status": "updated"}

        self.manager.downloader = slow
        worker = Thread(target=self.manager.run_one)
        worker.start()
        try:
            self.assertTrue(started.wait(5))
            self.manager.save(self.policy.model_copy(update={"enabled": False}))
            # Acquisizione in corso senza lock DB: letture e configurazione rispondono.
            self.assertEqual(overview(self.now)["running_count"], 1)
        finally:
            release.set()
            worker.join(5)
        self.assertFalse(self.manager.run_one())
        self.assertEqual(store.runs()[0]["status"], "updated")

    def quotes_only(self):
        self.manager.save(
            self.policy.model_copy(
                update={"history_enabled": False, "quotes_enabled": True}
            )
        )

    def test_quotes_follow_whoever_is_connected(self):
        self.quotes_only()
        self.now = instant("2026-10-09T10:05:00+02:00")
        self.assertFalse(self.manager.run_one())
        self.presence.touch(self.now)
        self.assertTrue(self.manager.run_one())
        self.assertFalse(self.manager.run_one())
        self.now = instant("2026-10-09T10:12:00+02:00")
        self.presence.touch(self.now)
        self.assertFalse(self.manager.run_one())
        # Un intervallo dopo l'arrivo, a borsa aperta.
        self.now = instant("2026-10-09T10:20:00+02:00")
        self.presence.touch(self.now)
        self.assertTrue(self.manager.run_one())
        self.assertFalse(self.manager.run_one())
        # Andato via: nessuna lettura, e gli slot persi non si recuperano.
        self.now = instant("2026-10-09T14:12:00+02:00")
        self.assertFalse(self.manager.run_one())
        self.assertEqual(self.download.call_count, 2)
        self.assertEqual(
            [row["due_key"] for row in reversed(store.runs())],
            ["2026-10-09T08:05:00+00:00", "2026-10-09T08:20:00+00:00"],
        )

    def test_evening_arrival_reads_once_with_the_market_closed(self):
        self.quotes_only()
        self.presence = Presence(timeout=timedelta(days=1))
        self.manager.presence = self.presence
        self.now = instant("2026-10-09T21:00:00+02:00")
        self.presence.touch(self.now)
        self.assertTrue(self.manager.run_one())
        self.now = instant("2026-10-09T21:40:00+02:00")
        self.assertFalse(self.manager.run_one())
        # Il mattino dopo è sabato: la presenza continua, la borsa resta chiusa.
        self.now = instant("2026-10-10T10:00:00+02:00")
        self.assertFalse(self.manager.run_one())
        self.assertEqual(self.download.call_count, 1)

    def test_coming_back_soon_does_not_read_again(self):
        self.quotes_only()
        self.now = instant("2026-10-09T10:05:00+02:00")
        self.presence.touch(self.now)
        self.assertTrue(self.manager.run_one())
        self.now = instant("2026-10-09T10:15:00+02:00")
        self.assertTrue(self.presence.touch(self.now))
        self.assertFalse(self.manager.run_one())
        self.now = instant("2026-10-09T10:30:00+02:00")
        self.presence.touch(self.now)
        self.assertTrue(self.manager.run_one())

    def test_heartbeat_wakes_the_worker_and_reports_new_quotes(self):
        self.setup_and_login()
        with (
            patch("app.api.market.presence", self.presence),
            patch("app.api.market.automation") as worker,
            patch("app.api.market.utcnow", return_value=self.now),
        ):
            first = self.client.post("/api/presence")
            self.client.post("/api/presence")
        self.assertEqual(first.status_code, 200)
        self.assertIsNone(first.json()["quotes_version"])
        worker.wake.assert_called_once()
        self.quotes_only()
        self.assertTrue(self.manager.run_one())
        with patch("app.api.market.presence", self.presence):
            later = self.client.post("/api/presence").json()
        self.assertEqual(later["quotes_version"], self.now.isoformat())

    def test_holdings_once_weekly_and_retry_if_failed(self):
        with get_connection() as db:
            db.execute(
                "UPDATE instrument_cards SET instrument_type='etf' WHERE id=?",
                (self.card["id"],),
            )
        self.manager.save(
            self.policy.model_copy(
                update={"history_enabled": False, "holdings_enabled": True}
            )
        )
        self.download.return_value = {"status": "error"}
        self.assertTrue(self.manager.run_one())
        self.now = instant("2026-10-11T11:00:00+02:00")
        self.download.return_value = {"status": "unchanged"}
        self.assertTrue(self.manager.run_one())
        self.now = instant("2026-10-14T11:00:00+02:00")
        self.assertFalse(self.manager.run_one())
        self.now = instant("2026-10-17T11:00:00+02:00")
        self.assertTrue(self.manager.run_one())

    def test_acquisition_uses_expected_date_and_marks_late_data(self):
        item = due_tasks(self.policy, self.now, store.cards(), store.states())[0]
        response = Mock(
            results=[
                Mock(
                    model_dump=Mock(
                        return_value={"status": "unchanged", "last_date": "2026-10-08"}
                    )
                )
            ]
        )
        with patch(
            "app.services.automation.InstrumentCardService.refresh_prices",
            return_value=response,
        ) as refresh:
            result = acquire(item, self.policy, self.now)
        self.assertEqual(result["status"], "pending")
        self.assertEqual(refresh.call_args.kwargs["end_date"], date(2026, 10, 9))

    def test_a_matured_bond_closes_at_redemption_instead_of_waiting(self):
        """Il MOT non pubblica la chiusura del rimborso: non la si aspetta."""
        from app.services.errors import MarketDataError
        from app.services.market_data import AnalysisService

        bond = insert_instrument_card(
            {
                "morningstar_item_range": 0,
                "status": "active",
                "primary_identifier": "IT0005217390",
                "primary_identifier_type": "isin",
                "isin": "IT0005217390",
                "instrument_type": "bond",
                "name": "BTP rimborsato",
                "currency": "EUR",
                "exchange": "XMIL",
                "maturity_date": "2026-10-09",
                "issue_price": 100,
            }
        )
        item = next(
            task
            for task in due_tasks(self.policy, self.now, store.cards(), store.states())
            if task["key"] == bond["id"]
        )
        self.assertEqual(item["expected"], "2026-10-09")
        with patch.object(
            AnalysisService,
            "refresh_history",
            side_effect=MarketDataError("nessuna seduta"),
        ):
            result = acquire(item, self.policy, self.now)
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["results"][0]["last_date"], "2026-10-09")

    def test_admin_only_configuration_and_detail(self):
        self.assertEqual(self.client.get("/api/admin/automation").status_code, 401)
        self.setup_and_login()
        original = self.client.get("/api/admin/automation").json()
        self.assertEqual(original["policy"]["history_time"], "10:00")
        policy = {**original["policy"], "enabled": False, "history_time": "11:15"}
        self.assertEqual(
            self.client.put("/api/admin/automation", json=policy).status_code, 200
        )
        self.assertEqual(store.get_policy().history_time, "11:15")
        for extra in (
            {"timezone": "Mars"},
            {"history_time": "25:15"},
            {"default_calendar": "UNKNOWN"},
            {"quote_interval_minutes": 0},
            {"retention": {"weekly_months": 6, "monthly_months": 3}},
            {"market_windows": {"XMIL": {"start": "17:00", "end": "09:00"}}},
        ):
            self.assertEqual(
                self.client.put(
                    "/api/admin/automation", json={**policy, **extra}
                ).status_code,
                422,
            )
        self.client.post(
            "/api/users", json={"username": "viewer", "password": "password-sicura"}
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "viewer", "password": "password-sicura"},
        )
        for url in (
            "/api/admin/automation",
            "/api/admin/automation/runs",
        ):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(
            self.client.put("/api/admin/automation", json=policy).status_code, 403
        )

    def test_run_results_and_policy_survive_database_reopen(self):
        self.setup_and_login()
        self.manager.run_one()
        row = self.client.get("/api/admin/automation/runs").json()["results"][0]
        self.assertEqual(row["result"]["message"], "ok")
        from app.db.schema import init_db

        init_db()
        self.assertTrue(store.get_policy().enabled)
        self.assertEqual(len(store.runs()), 1)
        self.assertFalse(self.manager.run_one())

    def test_new_install_defaults_off(self):
        with get_connection() as db:
            db.execute("DELETE FROM automation_policy")
        self.assertFalse(store.get_policy().enabled)
        self.assertFalse(self.manager.run_one())

    def test_manual_acquisition_lock_rechecks_disable_before_network(self):
        from app.services.acquisition_lock import card_lock

        waiting, release = Event(), Event()

        def manual():
            with card_lock(self.card["id"]):
                waiting.set()
                release.wait(5)

        manual_thread = Thread(target=manual)
        manual_thread.start()
        worker = Thread(target=self.manager.run_one)
        try:
            self.assertTrue(waiting.wait(5))
            worker.start()
            self.manager.save(self.policy.model_copy(update={"enabled": False}))
        finally:
            release.set()
            manual_thread.join(5)
            worker.join(5)
        self.download.assert_not_called()
        self.assertEqual(store.runs(), [])

    def test_fx_includes_accounts_of_other_users_once_per_currency(self):
        self.setup_and_login()
        self.client.post(
            "/api/accounts", json={"name": "Dollari admin", "currency": "USD"}
        )
        self.client.post(
            "/api/users", json={"username": "other", "password": "password-sicura"}
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login", json={"username": "other", "password": "password-sicura"}
        )
        self.client.post(
            "/api/accounts", json={"name": "Dollari altro", "currency": "USD"}
        )
        self.client.post(
            "/api/accounts", json={"name": "Sterline altro", "currency": "GBP"}
        )
        self.assertEqual(store.currencies(), ["GBP", "USD"])
        policy = self.policy.model_copy(
            update={"fx_enabled": True, "history_enabled": False}
        )
        tasks = due_tasks(policy, self.now, store.cards(), {})
        self.assertEqual([row["key"] for row in tasks], ["GBP", "USD"])
        with (
            patch(
                "app.services.automation.fx.refresh_rates",
                return_value=[{"status": "updated"}],
            ) as refresh,
            patch(
                "app.services.automation.fx.get_rate",
                return_value={"rate_date": "2026-10-09"},
            ),
        ):
            outcome = acquire(tasks[0], policy, self.now)
        self.assertEqual(outcome["status"], "updated")
        self.assertEqual(refresh.call_args.kwargs["end_date"], date(2026, 10, 9))

    def test_backup_restores_policy_and_receipts_without_replaying(self):
        from pathlib import Path

        from app.db.schema import init_db
        from app.services.backups import BackupService

        self.manager.run_one()
        backup = BackupService().create()
        with _temp.overridden_settings(
            db_path=Path(backup.directory) / backup.filename
        ):
            init_db()
            self.assertEqual(store.get_policy(), self.policy)
            self.assertEqual(len(store.runs()), 1)
            self.assertFalse(self.manager.run_one())

    def test_scheduler_lifecycle_downloads_in_background(self):
        started = Event()

        def download(*args):
            started.set()
            return {"status": "updated"}

        self.manager.downloader = download
        try:
            self.manager.startup()
            self.assertTrue(started.wait(5))
        finally:
            self.manager.shutdown()
        self.assertFalse(self.manager.threads)
        self.assertEqual(store.runs()[0]["status"], "updated")

    def test_bad_calendar_is_recorded_without_stopping_other_cards(self):
        second = insert_instrument_card(
            {
                "morningstar_item_range": 0,
                "status": "active",
                "primary_identifier": "US",
                "primary_identifier_type": "ticker",
                "name": "USA",
                "instrument_type": "stock",
                "currency": "USD",
                "exchange": "XNYS",
            }
        )
        real_expected = expected_session

        def partial_calendar(name, cutoff):
            if name == "XMIL":
                raise ValueError("Intervallo non coperto")
            return real_expected(name, cutoff)

        with patch(
            "app.services.automation.expected_session", side_effect=partial_calendar
        ):
            tasks = due_tasks(self.policy, self.now, store.cards(), {})
        bad = next(row for row in tasks if row["key"] == self.card["id"])
        good = next(row for row in tasks if row["key"] == second["id"])
        self.assertEqual(acquire(bad, self.policy, self.now)["status"], "error")
        self.assertEqual(good["expected"], "2026-10-09")
        self.assertNotIn("planning_error", good)

    def test_pending_overview_reports_immediate_recovery(self):
        info = overview(self.now)
        self.assertEqual(info["cards"][0]["next_history_at"], self.now.isoformat())

    def test_series_lock_covers_manual_refresh_by_symbol(self):
        from app.services.price_ingestion import price_attempt

        entered, waiting, release, second_entered = Event(), Event(), Event(), Event()

        def manual():
            with price_attempt("yahoo", "TEST.MI"):
                entered.set()
                release.wait(5)

        def automatic():
            waiting.set()
            with price_attempt("yahoo", "TEST.MI"):
                second_entered.set()

        first = Thread(target=manual)
        first.start()
        self.assertTrue(entered.wait(5))
        second = Thread(target=automatic)
        second.start()
        try:
            self.assertTrue(waiting.wait(5))
            self.assertFalse(second_entered.wait(0.1))
        finally:
            release.set()
            first.join(5)
            second.join(5)
        self.assertTrue(second_entered.is_set())

    def test_actual_history_service_skips_provider_when_expected_session_cached(self):
        from app.db.cache import upsert_prices

        upsert_prices(
            "yahoo",
            "TEST.MI",
            [
                {
                    "trade_date": "2026-10-09",
                    "close": 100,
                    "adj_close": 100,
                    "fetched_at": "2026-10-10T08:00:00Z",
                }
            ],
        )
        provider = Mock()
        provider.download_history.side_effect = AssertionError(
            "La cache copre già la seduta attesa"
        )
        manager = AutomationManager(clock=lambda: self.now)
        with patch("app.services.market_downloads.get_provider", return_value=provider):
            self.assertTrue(manager.run_one())
        provider.download_history.assert_not_called()
        self.assertEqual(store.runs()[0]["status"], "skipped")
