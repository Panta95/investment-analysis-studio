"""Explicit ownership-scoped snapshots; immutable documents/results are only guards."""

import json

from app.db.connection import get_connection
from app.db.history import timestamp, utc_now

QUERIES = {
    "coupon_dismissals": "SELECT t.* FROM coupon_dismissals t JOIN portfolios p ON p.id=t.portfolio_id WHERE p.user_id=? ORDER BY t.id",
    "portfolios": "SELECT * FROM portfolios WHERE user_id=? ORDER BY id",
    "portfolio_transactions": "SELECT t.* FROM portfolio_transactions t JOIN portfolios p ON p.id=t.portfolio_id WHERE p.user_id=? ORDER BY t.id",
    "portfolio_positions": "SELECT t.* FROM portfolio_positions t JOIN portfolios p ON p.id=t.portfolio_id WHERE p.user_id=? ORDER BY t.id",
    "portfolio_categories": "SELECT t.* FROM portfolio_categories t JOIN portfolios p ON p.id=t.portfolio_id WHERE p.user_id=? ORDER BY t.portfolio_id,t.card_id",
    "portfolio_organization": "SELECT t.* FROM portfolio_organization t JOIN portfolios p ON p.id=t.portfolio_id WHERE p.user_id=? ORDER BY t.portfolio_id",
    "target_models": "SELECT * FROM target_models WHERE user_id=? ORDER BY id",
    "target_model_cards": "SELECT t.* FROM target_model_cards t JOIN target_models m ON m.id=t.model_id WHERE m.user_id=? ORDER BY t.model_id,t.card_id",
    "equivalent_groups": "SELECT * FROM equivalent_groups WHERE user_id=? ORDER BY id",
    "equivalent_group_members": "SELECT * FROM equivalent_group_members WHERE user_id=? ORDER BY group_id,card_id",
    "watchlists": "SELECT * FROM watchlists WHERE user_id=? ORDER BY id",
    "import_rows": "SELECT r.* FROM import_rows r JOIN import_batches b ON b.id=r.batch_id WHERE b.user_id=? ORDER BY r.id",
    "construction_mappings": "SELECT * FROM construction_mappings WHERE user_id=? ORDER BY id",
    "construction_projects": "SELECT * FROM construction_projects WHERE user_id=? ORDER BY id",
    "private_card_notes": "SELECT * FROM private_card_notes WHERE user_id=? ORDER BY card_id",
    "listing_preferences": "SELECT * FROM listing_preferences WHERE user_id=? ORDER BY isin,currency",
}
KEYS = {
    "portfolio_categories": ("portfolio_id", "card_id"),
    "portfolio_organization": ("portfolio_id",),
    "target_model_cards": ("model_id", "card_id"),
    "equivalent_group_members": ("group_id", "card_id"),
    "private_card_notes": ("user_id", "card_id"),
    "listing_preferences": ("user_id", "isin", "currency"),
}
REVISIONED = {
    "portfolio_organization",
    "target_models",
    "construction_projects",
    "equivalent_groups",
}


def comparable(snapshot):
    return {
        table: [
            {
                k: v
                for k, v in row.items()
                if table not in REVISIONED or k not in {"revision", "updated_at"}
            }
            for row in rows
        ]
        for table, rows in snapshot.items()
    }


def snapshot(user_id):
    with get_connection() as c:
        return {
            table: [dict(r) for r in c.execute(query, (user_id,))]
            for table, query in QUERIES.items()
        }


def guard(user_id):
    with get_connection() as c:
        return {
            "movements": [
                dict(r)
                for r in c.execute(
                    "SELECT m.* FROM account_movements m JOIN accounts a ON a.id=m.account_id WHERE a.user_id=? ORDER BY m.id",
                    (user_id,),
                )
            ],
            "runs": [
                dict(r)
                for r in c.execute(
                    "SELECT id,status,snapshot_json FROM construction_runs WHERE user_id=? ORDER BY id",
                    (user_id,),
                )
            ],
        }


def restore(current, wanted):
    # UPDATE in place: deleting/recreating executions would cascade their movements.
    with get_connection() as c:
        for table in QUERIES:
            keys = KEYS.get(table, ("id",))

            def index(rows, keys=keys):
                return {tuple(r[k] for k in keys): r for r in rows}

            old, new = index(current[table]), index(wanted[table])
            where = " AND ".join(f"{k}=?" for k in keys)
            for key in old.keys() - new.keys():
                c.execute(f"DELETE FROM {table} WHERE {where}", key)
            for key, row in new.items():
                if key not in old:
                    cols = list(row)
                    c.execute(
                        f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                        [row[k] for k in cols],
                    )
                elif row != old[key]:
                    if table in REVISIONED:
                        row = {**row, "revision": old[key]["revision"] + 1}
                        if "updated_at" in row:
                            row["updated_at"] = timestamp(utc_now())
                    cols = [k for k in row if k not in keys]
                    c.execute(
                        f"UPDATE {table} SET {','.join(f'{k}=?' for k in cols)} WHERE {where}",
                        [row[k] for k in cols] + list(key),
                    )


def rewrite(value, source, target):
    """Only typed references, never free text, original documents or raw symbols."""
    if isinstance(value, list):
        return [rewrite(v, source, target) for v in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if (
            key in {"card_id", "cardId", "implementation_card_id", "benchmark_card_id"}
            and item == source
        ):
            result[key] = target
        elif key == "card_ids" and isinstance(item, list):
            result[key] = list(
                dict.fromkeys(target if v == source else v for v in item)
            )
        else:
            result[key] = rewrite(item, source, target)
    return result


def encoded(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
