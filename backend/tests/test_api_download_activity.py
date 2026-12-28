"""La fascia "Scarico …": il registro dei download in corso e il suo endpoint.

Il registro è in memoria e condiviso dal processo: ogni prova lo lascia vuoto
come l'ha trovato, anche quando la funzione registrata fallisce.
"""

from __future__ import annotations

import unittest

from _api_support import ApiTestCase
from app.db.instrument_cards import insert_instrument_card
from app.services.acquisition_lock import card_operation
from app.services.download_activity import (
    DownloadActivity,
    automatic,
    download_activity,
)


class RegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = DownloadActivity()

    def test_empty_registry_is_not_busy(self) -> None:
        snapshot = self.registry.snapshot()
        self.assertFalse(snapshot["busy"])
        self.assertEqual(snapshot["running"], [])
        self.assertEqual((snapshot["total"], snapshot["done"]), (0, 0))

    def test_track_registers_until_the_end_even_on_error(self) -> None:
        with self.assertRaises(RuntimeError):
            with self.registry.track("history", card_id="c1"):
                running = self.registry.snapshot()["running"]
                self.assertEqual(
                    [(item.activity, item.card_id) for item in running],
                    [("history", "c1")],
                )
                raise RuntimeError("provider giù")
        self.assertFalse(self.registry.snapshot()["busy"])

    def test_nested_same_operation_is_one_row(self) -> None:
        with (
            self.registry.track("quotes", card_id="c1"),
            self.registry.track("quotes", card_id="c1"),
        ):
            self.assertEqual(len(self.registry.snapshot()["running"]), 1)
            with self.registry.track("history", card_id="c1"):
                self.assertEqual(len(self.registry.snapshot()["running"]), 2)

    def test_batch_counts_steps_and_stays_busy_between_items(self) -> None:
        with self.registry.batch(3) as step:
            step()
            snapshot = self.registry.snapshot()
            self.assertTrue(snapshot["busy"])  # nessuna scheda in corso, ma il lotto sì
            self.assertEqual((snapshot["done"], snapshot["total"]), (1, 3))
        self.assertFalse(self.registry.snapshot()["busy"])

    def test_pending_is_shown_only_while_something_runs(self) -> None:
        self.registry.set_pending(4)
        self.assertEqual(self.registry.snapshot()["pending"], 0)
        with self.registry.track("holdings", card_id="c1"):
            self.assertEqual(self.registry.snapshot()["pending"], 4)

    def test_automation_marks_its_downloads(self) -> None:
        with self.registry.track("fx", label="USD/EUR"):
            self.assertEqual(self.registry.snapshot()["running"][0].source, "manual")
        with automatic(), self.registry.track("fx", label="USD/EUR"):
            self.assertEqual(
                self.registry.snapshot()["running"][0].source, "automation"
            )


class DownloadActivityApiTests(ApiTestCase):
    def tearDown(self) -> None:
        download_activity.set_pending(0)
        super().tearDown()

    def test_requires_login(self) -> None:
        self.assertEqual(self.client.get("/api/activity").status_code, 401)

    def test_idle(self) -> None:
        self.setup_and_login()
        response = self.client.get("/api/activity")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {"busy": False, "running": [], "total": 0, "done": 0, "pending": 0},
        )

    def test_a_card_download_is_shown_with_the_card_name(self) -> None:
        self.setup_and_login()
        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IE00B4L5Y983",
                    "primary_identifier_type": "isin",
                    "instrument_type": "etf",
                    "isin": "IE00B4L5Y983",
                    "name": "iShares Core MSCI World",
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        seen: list[dict] = []

        @card_operation(activity="history")
        def download(card_id: str) -> None:
            seen.append(self.client.get("/api/activity").json())

        download(card_id)

        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0]["busy"])
        [item] = seen[0]["running"]
        self.assertEqual(item["activity"], "history")
        self.assertEqual(item["card_id"], card_id)
        self.assertEqual(item["label"], "iShares Core MSCI World")
        self.assertEqual(item["source"], "manual")
        self.assertFalse(self.client.get("/api/activity").json()["busy"])


if __name__ == "__main__":
    unittest.main()
