"""Undoable fiscal inputs; projections are regenerated in the same transaction."""

import json
from contextvars import ContextVar

from app.db.connection import get_connection
from app.db.history import ActionDraft
from app.services.errors import ConflictError

command_context = ContextVar("fiscal_command", default=None)


def snapshot(user_id):
    with get_connection() as c:
        return {
            "profiles": [
                dict(r)
                for r in c.execute(
                    "SELECT instrument_key,values_json,conflict_json FROM instrument_tax_profiles WHERE user_id=? ORDER BY instrument_key",
                    (user_id,),
                )
            ],
            "wallets": [
                dict(r)
                for r in c.execute(
                    "SELECT id,name,values_json,automatic FROM tax_wallets WHERE user_id=? ORDER BY id",
                    (user_id,),
                )
            ],
            "members": [
                dict(r)
                for r in c.execute(
                    "SELECT p.portfolio_id,p.wallet_id FROM tax_wallet_portfolios p JOIN tax_wallets w ON w.id=p.wallet_id WHERE w.user_id=? ORDER BY p.portfolio_id",
                    (user_id,),
                )
            ],
            "overrides": [
                dict(r)
                for r in c.execute(
                    "SELECT s.id,s.wallet_id,s.override_json FROM tax_settlements s JOIN tax_wallets w ON w.id=s.wallet_id WHERE w.user_id=? AND s.override_json!='{}' ORDER BY s.id",
                    (user_id,),
                )
            ],
        }


def fiscal_mutation(user_id, label, callback):
    from app.services.history import HistoryService, MutationResult

    def mutate():
        before = snapshot(user_id)
        response = callback()
        after = snapshot(user_id)
        action = (
            None
            if before == after
            else ActionDraft(
                kind="tax",
                operation="update",
                label=label,
                before=before,
                after=after,
                dependencies={},
                resources={
                    "portfolio_ids": sorted(
                        {
                            m["portfolio_id"]
                            for s in (before, after)
                            for m in s["members"]
                        }
                    )
                },
            )
        )
        return MutationResult(response=response, action=action)

    context = command_context.get() or {
        "method": "POST",
        "path": "/tax-inputs",
        "body": {},
    }
    return (
        HistoryService()
        .run_mutation(
            user_id,
            **context,
            authorize=lambda: HistoryService.authorize_mutation(user_id),
            mutate=mutate,
        )
        .response
    )


class TaxHistoryHandler:
    def check(self, user_id, action, direction):
        expected = json.loads(
            action["after_json" if direction == "undo" else "before_json"]
        )
        if snapshot(user_id) != expected:
            raise ConflictError(
                "Le impostazioni fiscali sono cambiate dopo questa azione.",
                code="history_state_conflict",
            )

    def apply(self, user_id, action, direction):
        from app.services.tax.wallets import now

        target = json.loads(
            action["before_json" if direction == "undo" else "after_json"]
        )
        with get_connection() as c:
            profiles = {r["instrument_key"]: r for r in target["profiles"]}
            for r in c.execute(
                "SELECT instrument_key FROM instrument_tax_profiles WHERE user_id=?",
                (user_id,),
            ).fetchall():
                if r[0] not in profiles:
                    c.execute(
                        "DELETE FROM instrument_tax_profiles WHERE user_id=? AND instrument_key=?",
                        (user_id, r[0]),
                    )
            for p in profiles.values():
                c.execute(
                    """INSERT INTO instrument_tax_profiles VALUES(?,?,1,?,?) ON CONFLICT(user_id,instrument_key)
                    DO UPDATE SET values_json=excluded.values_json,conflict_json=excluded.conflict_json,revision=revision+1""",
                    (
                        user_id,
                        p["instrument_key"],
                        p["values_json"],
                        p["conflict_json"],
                    ),
                )
            ids = {w["id"] for w in target["wallets"]}
            for w in c.execute(
                "SELECT id FROM tax_wallets WHERE user_id=?", (user_id,)
            ).fetchall():
                if w[0] not in ids:
                    c.execute(
                        "DELETE FROM account_movements WHERE tax_settlement_id IN (SELECT id FROM tax_settlements WHERE wallet_id=?)",
                        (w[0],),
                    )
                    c.execute("DELETE FROM tax_wallets WHERE id=?", (w[0],))
            for w in target["wallets"]:
                c.execute(
                    """INSERT INTO tax_wallets(id,user_id,name,revision,values_json,created_at,updated_at,automatic)
                    VALUES(?,?,?,1,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,values_json=excluded.values_json,
                    automatic=excluded.automatic,revision=revision+1,updated_at=excluded.updated_at""",
                    (
                        w["id"],
                        user_id,
                        w["name"],
                        w["values_json"],
                        now(),
                        now(),
                        w["automatic"],
                    ),
                )
            c.execute(
                "DELETE FROM tax_wallet_portfolios WHERE wallet_id IN (SELECT id FROM tax_wallets WHERE user_id=?)",
                (user_id,),
            )
            c.executemany(
                "INSERT INTO tax_wallet_portfolios VALUES(?,?)",
                [(m["portfolio_id"], m["wallet_id"]) for m in target["members"]],
            )
            c.execute(
                "UPDATE tax_settlements SET override_json='{}',revision=revision+1 WHERE wallet_id IN (SELECT id FROM tax_wallets WHERE user_id=?) AND override_json!='{}'",
                (user_id,),
            )
            # A deleted wallet took its settlements along: the replay rebuilds
            # them with the same ids, and keeps the corrections stored here.
            for s in target["overrides"]:
                c.execute(
                    """INSERT INTO tax_settlements(id,wallet_id,values_json,override_json)
                    VALUES(?,?,'{}',?) ON CONFLICT(id) DO UPDATE
                    SET override_json=excluded.override_json,revision=revision+1""",
                    (s["id"], s["wallet_id"], s["override_json"]),
                )
            c.execute(
                "DELETE FROM account_movements WHERE tax_settlement_id IN (SELECT s.id FROM tax_settlements s JOIN tax_wallets w ON w.id=s.wallet_id WHERE w.user_id=? AND w.automatic=0)",
                (user_id,),
            )
            c.execute(
                "DELETE FROM tax_events WHERE wallet_id IN (SELECT id FROM tax_wallets WHERE user_id=? AND automatic=0)",
                (user_id,),
            )
