"""Quando la composizione di un fondo e' vecchia. Aritmetica sul calendario:
niente database, e va letta come tale."""

from __future__ import annotations

import unittest
from datetime import date, timedelta

from app.services.snapshot_freshness import (
    SNAPSHOT_STALE_DAYS,
    is_snapshot_stale,
    snapshot_age_days,
)


class SnapshotAgeTests(unittest.TestCase):
    def test_a_plain_date_is_read(self) -> None:
        self.assertEqual(snapshot_age_days("2026-07-15", date(2026, 7, 25)), 10)

    def test_a_full_moment_is_read_too(self) -> None:
        """`as_of` e' una data, `fetched_at` un istante: la stessa funzione
        risponde a entrambi, perche' chi chiama passa quello che ha."""
        self.assertEqual(
            snapshot_age_days("2026-07-15T10:00:00+00:00", date(2026, 7, 25)), 10
        )

    def test_no_date_is_no_age(self) -> None:
        self.assertIsNone(snapshot_age_days(None))
        self.assertIsNone(snapshot_age_days(""))

    def test_an_unreadable_date_is_no_age(self) -> None:
        self.assertIsNone(snapshot_age_days("il mese scorso"))


class SnapshotStaleTests(unittest.TestCase):
    def test_a_snapshot_of_yesterday_is_current(self) -> None:
        yesterday = (date.today() - timedelta(days=1)).isoformat()

        self.assertFalse(is_snapshot_stale({"as_of": yesterday}))

    def test_a_snapshot_of_two_months_ago_is_not(self) -> None:
        old = (date.today() - timedelta(days=60)).isoformat()

        self.assertTrue(is_snapshot_stale({"as_of": old}))

    def test_the_threshold_is_a_month(self) -> None:
        edge = (date.today() - timedelta(days=SNAPSHOT_STALE_DAYS)).isoformat()

        self.assertFalse(is_snapshot_stale({"as_of": edge}))

    def test_a_missing_snapshot_is_the_stalest_of_all(self) -> None:
        """Non c'e' niente di piu' vecchio di un dato che manca."""
        self.assertTrue(is_snapshot_stale(None))
        self.assertTrue(is_snapshot_stale({}))

    def test_without_as_of_the_download_date_answers(self) -> None:
        """Le fonti non dichiarano sempre la data della composizione; quando
        manca, quel che si sa e' quando la si e' presa."""
        old = (date.today() - timedelta(days=90)).isoformat()

        self.assertTrue(is_snapshot_stale({"fetched_at": f"{old}T09:00:00+00:00"}))
        self.assertFalse(
            is_snapshot_stale({"fetched_at": f"{date.today().isoformat()}T09:00:00"})
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
