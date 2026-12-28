"""Backup automatico, giornata disegnata, riepilogo per tipo e filtri del registro."""

import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from _api_support import ApiTestCase
from app.db import automation as store
from app.db.instrument_cards import insert_instrument_card
from app.schemas.automation import AutomationPolicy
from app.services.automation import (
    AutomationManager,
    backup_next_at,
    backup_task,
    overview,
)
from app.services.backups import AutomaticBackup, store_automatic
from app.services.errors import ServiceError
from app.services.presence import Presence
from app.services.reminders import failed_backup


def instant(value):
    return datetime.fromisoformat(value).astimezone(UTC)


POLICY = AutomationPolicy()


def settings(enabled=True, time="03:00", enabled_at="2026-10-01T00:00:00+00:00"):
    return AutomaticBackup(enabled=enabled, time=time, enabled_at=enabled_at)


class BackupScheduleTests(unittest.TestCase):
    def test_off_by_default_and_once_a_day(self):
        now = instant("2026-10-10T03:05:00+02:00")
        self.assertIsNone(backup_task(now, POLICY, settings(enabled=False), {}))
        item = backup_task(now, POLICY, settings(), {})
        self.assertEqual(item["cycle"], "2026-10-10")
        done = {"completed_cycle": "2026-10-10", "last_due_key": "2026-10-10"}
        self.assertIsNone(backup_task(now, POLICY, settings(), done))
        # Prima delle 03:00 il giro del giorno non è ancora arrivato.
        early = instant("2026-10-11T02:59:00+02:00")
        self.assertIsNone(backup_task(early, POLICY, settings(), done))
        self.assertEqual(
            backup_next_at(early, POLICY, settings(), done),
            instant("2026-10-11T03:00:00+02:00"),
        )

    def test_missed_run_recovered_but_not_before_switching_on(self):
        # Server spento alle 03:00: il giro si recupera all'avvio.
        later = instant("2026-10-10T09:00:00+02:00")
        self.assertEqual(
            backup_task(later, POLICY, settings(), {})["cycle"], "2026-10-10"
        )
        # Acceso alle 08:00: il giro delle 03:00 di oggi non si recupera.
        fresh = settings(enabled_at=instant("2026-10-10T08:00:00+02:00").isoformat())
        self.assertIsNone(backup_task(later, POLICY, fresh, {}))
        self.assertEqual(
            backup_next_at(later, POLICY, fresh, {}),
            instant("2026-10-11T03:00:00+02:00"),
        )

    def test_error_waits_for_the_next_day_interrupted_is_retried(self):
        now = instant("2026-10-10T05:00:00+02:00")
        failed = {"status": "error", "last_due_key": "2026-10-10"}
        self.assertIsNone(backup_task(now, POLICY, settings(), failed))
        self.assertIsNotNone(
            backup_task(now, POLICY, settings(), {**failed, "status": "interrupted"})
        )
        tomorrow = now + timedelta(days=1)
        self.assertEqual(
            backup_task(tomorrow, POLICY, settings(), failed)["cycle"], "2026-10-11"
        )

    def test_time_is_read_in_the_automation_timezone(self):
        london = AutomationPolicy(timezone="Europe/London")
        now = instant("2026-10-10T03:30:00+02:00")  # 02:30 a Londra
        self.assertEqual(
            backup_task(now, london, settings(), {})["cycle"], "2026-10-09"
        )


class PresencePeriodTests(unittest.TestCase):
    def test_periods_are_kept_and_clipped_to_the_day(self):
        presence = Presence()
        start = instant("2026-10-10T08:40:00+02:00")
        for minute in range(0, 30):
            presence.touch(start + timedelta(minutes=minute))
        back = instant("2026-10-10T14:10:00+02:00")
        presence.touch(back)
        now = back + timedelta(minutes=1)
        periods = presence.periods(instant("2026-10-10T00:00:00+02:00"), now)
        self.assertEqual(len(periods), 2)
        self.assertEqual(periods[0], (start, start + timedelta(minutes=29)))
        self.assertEqual(periods[1], (back, now))
        clipped = presence.periods(instant("2026-10-10T09:00:00+02:00"), now)
        self.assertEqual(clipped[0][0], instant("2026-10-10T09:00:00+02:00"))
        # Chi se n'è andato non allunga la fascia fino a adesso.
        gone = back + timedelta(hours=2)
        self.assertEqual(presence.periods(start, gone)[-1], (back, back))


class AutomationPageTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.now = instant("2026-10-12T11:00:00+02:00")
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
        store.save_policy(
            AutomationPolicy(
                enabled=True,
                fx_enabled=False,
                holdings_enabled=False,
                quotes_enabled=False,
                history_time="10:00",
            )
        )
        self.backup = Mock(
            return_value=SimpleNamespace(
                filename="market_cache-x.sqlite3", directory="/tmp/b", size_bytes=10
            )
        )
        self.manager = AutomationManager(
            clock=lambda: self.now,
            downloader=Mock(return_value={"status": "updated", "message": "ok"}),
            presence=Presence(),
            backup=self.backup,
        )

    def test_automatic_backup_runs_once_and_is_logged(self):
        self.assertFalse(self.manager.run_backup())
        store_automatic(True, "03:00", self.now - timedelta(days=2))
        self.assertTrue(self.manager.run_backup())
        self.assertFalse(self.manager.run_backup())
        self.backup.assert_called_once()
        runs = store.runs(target="backup")
        self.assertEqual([run["status"] for run in runs], ["updated"])
        self.assertEqual(runs[0]["label"], "Backup del database")
        # Il backup non conta fra le acquisizioni né nel riepilogo per tipo.
        data = overview(self.now)
        self.assertEqual(data["backup"]["last_status"], "updated")
        self.assertEqual(
            datetime.fromisoformat(data["backup"]["next_at"]),
            instant("2026-10-13T03:00:00+02:00"),
        )
        self.assertNotIn("backup", {row["target"] for row in data["summary"]})
        self.assertIsNone(failed_backup())

    def test_failed_backup_goes_to_diagnostics_and_todo(self):
        self.backup.side_effect = ServiceError("Backup non riuscito: disco pieno")
        store_automatic(True, "03:00", self.now - timedelta(days=2))
        self.assertTrue(self.manager.run_backup())
        run = store.runs(target="backup", outcome="error")[0]
        self.assertEqual(run["result"]["error_code"], "backup_failed")
        self.assertIn("disco pieno", run["result"]["message"])
        self.assertEqual(failed_backup().kind, "backup")
        self.setup_and_login()
        reminders = self.client.get("/api/reminders").json()
        self.assertIn("backup", [item["kind"] for item in reminders["results"]])
        # Un backup riuscito dopo l'errore toglie la voce.
        self.assertEqual(self.client.post("/api/admin/backups").status_code, 200)
        self.assertIsNone(failed_backup())

    def test_backup_settings_api_and_admin_boundary(self):
        self.setup_and_login()
        listed = self.client.get("/api/admin/backups").json()
        self.assertEqual(listed["automatic"]["enabled"], False)
        saved = self.client.put(
            "/api/admin/backups/automatic", json={"enabled": True, "time": "04:30"}
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["time"], "04:30")
        self.assertTrue(saved.json()["next_at"])
        self.assertEqual(
            self.client.put(
                "/api/admin/backups/automatic", json={"enabled": True, "time": "4:30"}
            ).status_code,
            422,
        )
        automation = self.client.get("/api/admin/automation").json()
        self.assertEqual(automation["backup"]["time"], "04:30")
        self.client.post(
            "/api/users", json={"username": "viewer", "password": "password-sicura"}
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "viewer", "password": "password-sicura"},
        )
        self.assertEqual(
            self.client.put(
                "/api/admin/backups/automatic", json={"enabled": False}
            ).status_code,
            403,
        )
        reminders = self.client.get("/api/reminders").json()
        self.assertNotIn("backup", [item["kind"] for item in reminders["results"]])

    def test_day_summary_and_run_filters(self):
        self.manager.run_one()
        data = overview(self.now)
        day = data["day"]
        self.assertEqual(day["date"], "2026-10-12")
        milan = next(m for m in day["markets"] if m["calendar"] == "XMIL")
        self.assertEqual(
            milan["sessions"][0]["start"],
            instant("2026-10-12T09:00:00+02:00").isoformat(),
        )
        self.assertEqual(
            [mark["status"] for mark in day["runs"]["history"]], ["updated"]
        )
        history = next(row for row in data["summary"] if row["target"] == "history")
        self.assertEqual(history["counts"], {"updated": 1})
        self.assertEqual(len(store.runs(target="history", outcome="updated")), 1)
        self.assertEqual(store.runs(outcome="error"), [])
        self.assertEqual(len(store.runs(query="titolo")), 1)
        self.assertEqual(store.runs(query="50%_"), [])
        self.setup_and_login()
        response = self.client.get(
            "/api/admin/automation/runs?target=history&outcome=updated&q=Titolo"
        )
        self.assertEqual(len(response.json()["results"]), 1)
        self.assertEqual(
            self.client.get("/api/admin/automation/runs?target=nope").status_code, 422
        )


if __name__ == "__main__":
    unittest.main()
