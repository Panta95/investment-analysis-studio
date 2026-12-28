"""Policy e ricevute persistenti, incluse nei backup SQLite ordinari."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from uuid import uuid4

from app.db.connection import get_connection, transaction
from app.db.instrument_cards import card_columns
from app.db.timestamps import utc_now_iso
from app.schemas.automation import AutomationPolicy


def get_policy() -> AutomationPolicy:
    with get_connection() as db:
        row = db.execute(
            "SELECT policy_json FROM automation_policy WHERE id=1"
        ).fetchone()
    return AutomationPolicy.model_validate_json(row[0]) if row else AutomationPolicy()


def save_policy(policy: AutomationPolicy) -> None:
    with transaction() as db:
        db.execute(
            """INSERT INTO automation_policy(id, policy_json, updated_at) VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET policy_json=excluded.policy_json, updated_at=excluded.updated_at""",
            (policy.model_dump_json(), utc_now_iso()),
        )


def cards() -> list[dict]:
    with get_connection() as db:
        return [
            dict(row)
            for row in db.execute(
                f"SELECT {card_columns(db)} FROM instrument_cards ORDER BY name, id"
            )
        ]


def currencies() -> list[str]:
    with get_connection() as db:
        rows = db.execute(
            "SELECT currency FROM instrument_cards UNION SELECT currency FROM accounts"
        )
        return sorted(
            {
                str(row[0]).upper()
                for row in rows
                if row[0] and str(row[0]).upper() != "EUR"
            }
        )


def states() -> dict[tuple[str, str], dict]:
    with get_connection() as db:
        return {
            (row["target"], row["item_key"]): dict(row)
            for row in db.execute("SELECT * FROM automation_state")
        }


def claim(task: dict, at: datetime) -> str | None:
    run_id = str(uuid4())
    with transaction() as db:
        # Ricevuta unica anche con due tick simultanei o un riavvio.
        inserted = db.execute(
            """INSERT OR IGNORE INTO automation_runs
            (id, target, item_key, label, due_key, expected_date, calendar, status, started_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?)""",
            (
                run_id,
                task["target"],
                task["key"],
                task["label"],
                task["due_key"],
                task.get("expected"),
                task.get("calendar"),
                at.isoformat(),
            ),
        )
        if not inserted.rowcount:
            return None
        db.execute(
            """INSERT INTO automation_state(target, item_key, last_attempt_at, last_due_key, status)
            VALUES (?, ?, ?, ?, 'running') ON CONFLICT(target,item_key) DO UPDATE SET
            last_attempt_at=excluded.last_attempt_at, last_due_key=excluded.last_due_key, status='running'""",
            (task["target"], task["key"], at.isoformat(), task["due_key"]),
        )
    return run_id


# Lo storico dei giri cresce di una riga per scheda a ogni quarto d'ora di
# presenza. La scadenza vive in automation_state: i giri vecchi servono solo
# alla consultazione.
RUN_RETENTION_DAYS = 90


def finish(run_id: str, task: dict, result: dict, at: datetime) -> None:
    status = result["status"]
    complete = status in {"updated", "unchanged", "skipped"}
    with transaction() as db:
        db.execute(
            "DELETE FROM automation_runs WHERE started_at < ? AND status != 'running'",
            ((at - timedelta(days=RUN_RETENTION_DAYS)).isoformat(),),
        )
        db.execute(
            "UPDATE automation_runs SET status=?, finished_at=?, result_json=? WHERE id=?",
            (status, at.isoformat(), json.dumps(result, ensure_ascii=False), run_id),
        )
        db.execute(
            """UPDATE automation_state SET status=?, message=?,
            completed_cycle=CASE WHEN ? THEN ? ELSE completed_cycle END,
            last_success_at=CASE WHEN ? THEN ? ELSE last_success_at END
            WHERE target=? AND item_key=?""",
            (
                status,
                result.get("message"),
                complete,
                task["cycle"],
                complete,
                at.isoformat(),
                task["target"],
                task["key"],
            ),
        )


def recover_interrupted() -> None:
    with transaction() as db:
        # Togliere la ricevuta permette un solo nuovo tentativo della scadenza
        # interrotta. Le acquisizioni sono idempotenti (upsert/hash).
        db.execute(
            "UPDATE automation_runs SET status='interrupted', due_key=due_key || ':interrupted:' || id, finished_at=? WHERE status='running'",
            (utc_now_iso(),),
        )
        db.execute(
            "UPDATE automation_state SET status='interrupted' WHERE status='running'"
        )


def latest_quotes_at() -> str | None:
    """Quando un giro automatico ha portato l'ultima quotazione nuova."""
    with get_connection() as db:
        return db.execute(
            "SELECT MAX(finished_at) FROM automation_runs WHERE target='quotes' AND status='updated'"
        ).fetchone()[0]


#: I gruppi di esiti del filtro del registro.
OUTCOMES = {
    "error": ("error", "interrupted"),
    "pending": ("pending", "unavailable", "running"),
    "updated": ("updated",),
    "unchanged": ("unchanged", "skipped"),
}


def runs(
    limit: int = 100,
    offset: int = 0,
    *,
    target: str | None = None,
    outcome: str | None = None,
    query: str | None = None,
) -> list[dict]:
    clauses, params = [], []
    if target:
        clauses.append("target = ?")
        params.append(target)
    if outcome in OUTCOMES:
        statuses = OUTCOMES[outcome]
        clauses.append(f"status IN ({','.join('?' * len(statuses))})")
        params.extend(statuses)
    if query and query.strip():
        clauses.append("label LIKE ? ESCAPE '\\'")
        escaped = (
            query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        params.append(f"%{escaped}%")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_connection() as db:
        rows = db.execute(
            f"SELECT * FROM automation_runs {where} ORDER BY started_at DESC, rowid DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        )
        return [_run(row) for row in rows]


def _run(row) -> dict:
    result = dict(row)
    result["result"] = json.loads(result.pop("result_json") or "{}")
    return result
