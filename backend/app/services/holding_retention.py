"""Diradamento per data di portafoglio; nessuna copia per periodi mancanti."""

from calendar import monthrange
from datetime import date

from app.db.connection import transaction
from app.schemas.automation import RetentionPolicy


def months_before(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def prune_holdings(card_id: str, policy: RetentionPolicy, today: date) -> int:
    weekly = months_before(today, policy.weekly_months)
    monthly = months_before(today, policy.monthly_months)
    quarterly = months_before(today, policy.quarterly_years * 12)
    with transaction() as db:
        snapshots = db.execute(
            "SELECT id, source_type, is_selected, as_of, fetched_at FROM holding_snapshots WHERE card_id=?",
            (card_id,),
        ).fetchall()
        buckets = {}
        protected = set()
        dated = []
        for snapshot in snapshots:
            if snapshot["source_type"] == "manual_csv":
                protected.add(snapshot["id"])
                continue
            if snapshot["is_selected"]:
                protected.add(snapshot["id"])
            try:
                day = date.fromisoformat(
                    str(snapshot["as_of"] or snapshot["fetched_at"])[:10]
                )
            except (TypeError, ValueError):
                protected.add(snapshot["id"])
                continue
            if day > today:
                protected.add(snapshot["id"])
                continue
            if day >= weekly:
                key = ("week", *day.isocalendar()[:2])
            elif day >= monthly:
                key = ("month", day.year, day.month)
            elif day >= quarterly:
                key = ("quarter", day.year, (day.month - 1) // 3)
            else:
                key = ("year", day.year)
            rank = (day, snapshot["fetched_at"], snapshot["id"])
            if key not in buckets or rank > buckets[key]:
                buckets[key] = rank
            dated.append(snapshot["id"])
        keep = protected | {rank[2] for rank in buckets.values()}
        removed = [key for key in dated if key not in keep]
        for key in removed:
            db.execute(
                "DELETE FROM instrument_holdings_sources WHERE card_id=? AND snapshot_key=?",
                (card_id, key),
            )
            db.execute(
                "DELETE FROM holding_snapshots WHERE card_id=? AND id=?", (card_id, key)
            )
    return len(removed)
