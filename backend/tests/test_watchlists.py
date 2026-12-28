from __future__ import annotations

import unittest

import _temp
from app.db.users import insert_user
from app.schemas.watchlist import WatchlistSaveRequest
from app.services.errors import NotFoundError
from app.services.watchlists import WatchlistService


class WatchlistServiceTests(_temp.IsolatedDataTestCase):
    temp_name = "watchlist"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.service = WatchlistService()

    def test_save_list_and_delete(self) -> None:
        payload = {
            "instruments": [{"provider": "morningstar", "symbol": "IE00B4L5Y983"}],
            "startDate": "2021-01-01",
            "endDate": "2026-01-01",
        }
        saved = self.service.save(
            self.user_id, WatchlistSaveRequest(name="Pensione", payload=payload)
        )
        self.assertEqual(saved.name, "Pensione")
        self.assertEqual(saved.payload["startDate"], "2021-01-01")

        listed = self.service.list(self.user_id)
        self.assertEqual(listed.total, 1)

        self.service.delete(self.user_id, saved.id)
        self.assertEqual(self.service.list(self.user_id).total, 0)
        with self.assertRaises(NotFoundError):
            self.service.delete(self.user_id, saved.id)

    def test_save_overwrites_same_name_case_insensitive(self) -> None:
        first = self.service.save(
            self.user_id, WatchlistSaveRequest(name="Mix", payload={"a": 1})
        )
        second = self.service.save(
            self.user_id, WatchlistSaveRequest(name="mix", payload={"a": 2})
        )

        self.assertEqual(first.id, second.id)
        listed = self.service.list(self.user_id)
        self.assertEqual(listed.total, 1)
        self.assertEqual(listed.results[0].payload, {"a": 2})
        self.assertEqual(listed.results[0].name, "mix")


if __name__ == "__main__":
    unittest.main()
