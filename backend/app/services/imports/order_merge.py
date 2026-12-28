"""Merge the drafts of one broker order into a single canonical row."""

from __future__ import annotations

from app.core.diagnostics import diagnostics, request_id
from app.db import broker_imports as db
from app.db.history import encode
from app.db.history_transactions import transaction_snapshot
from app.db.transactions import list_transactions
from app.services.imports.fingerprint import digest
from app.services.imports.matching import (
    combined_origins,
    execution_refs,
    transaction_differences,
)
from app.services.imports.orders import aggregate_order, effective_source, order_key
from app.services.transaction_history import comparable_snapshot


def merge_orders(c, user_id, portfolio_id, new_ids, reviewed_row_id=None):
    """Aggregate the orders touched by new_ids; returns the rows handled here."""
    rows = [
        db.decode(r)
        for r in c.execute(
            "SELECT r.* FROM import_rows r JOIN import_batches b ON b.id=r.batch_id "
            "WHERE b.user_id=? AND b.portfolio_id=? ORDER BY b.created_at,r.ordinal,r.id",
            (user_id, portfolio_id),
        )
    ]
    txs = {t["id"]: t for t in list_transactions(portfolio_id)}
    touched = {order_key(r["source"]) for r in rows if r["id"] in new_ids} - {None}
    handled = set()
    for key in touched:
        group = [
            r for r in rows if not r["merged_into"] and order_key(r["source"]) == key
        ]
        incoming = [r for r in group if r["id"] in new_ids]
        if len(group) < 2 or not incoming:
            continue
        if _left_to_review(group, incoming, reviewed_row_id):
            continue
        pending = [r for r in group if not r["transaction_id"]]
        if any(r["source"].get("explicit_new_part") for r in pending):
            handled.update(r["id"] for r in incoming)
            continue
        if _repeated_without_decision(group):
            continue
        handled |= _merge_group(c, group, incoming, pending, txs, reviewed_row_id)
    return handled


def _has_occurrences(row):
    return any(
        p.get("execution_occurrence_id")
        for p in row["source"].get("order_executions", [])
    )


def _left_to_review(group, incoming, reviewed_row_id):
    """Groups that stay as they are: a corrected tranche, or a single execution."""
    if reviewed_row_id and any(
        r["id"] == reviewed_row_id and _has_occurrences(r) for r in incoming
    ):
        # Correcting a selected tranche must not consume unselected PDFs.
        return True
    refs = set().union(*(execution_refs(r["source"]) for r in group))
    # A single execution still uses the ordinary source reconciliation,
    # including the existing explicit resolution for corrected PDFs.
    return len(refs) < 2 and not any(
        r["source"].get("execution_choices")
        or r["source"].get("execution_splits")
        or _has_occurrences(r)
        for r in group
    )


def _repeated_without_decision(group):
    """Repeated refs without a previous decision remain separately selectable."""
    if any(
        r["source"].get("order_executions")
        or r["source"].get("execution_splits")
        or r["source"].get("execution_choices")
        for r in group
    ):
        return False
    raw_refs = [r["source"].get("broker_id") for r in group]
    return len(set(raw_refs)) < len(raw_refs)


def _merge_group(c, group, incoming, pending, txs, reviewed_row_id):
    current_batch = incoming[0]["batch_id"]
    winner = next((r for r in pending if r["batch_id"] == current_batch), incoming[0])
    targets = {
        r["transaction_id"] or r["target_id"]
        for r in group
        if (r["transaction_id"] or r["target_id"]) not in (None, "new")
    }
    problem = None
    if len(targets) > 1:
        problem = "L’ordine è già collegato a più transazioni: verifica il registro prima di aggregarlo."
    elif targets and not targets <= txs.keys():
        problem = "Una transazione dell’ordine è stata eliminata: recuperala dalla cronologia prima di aggiungere eseguiti."
    try:
        source = aggregate_order([effective_source(r) for r in group])
    except ValueError as exc:
        problem = str(exc)
    if problem:
        for row in incoming:
            row["source"]["order_error"] = problem
            c.execute(
                "UPDATE import_rows SET source_json=?,version=version+1 WHERE id=?",
                (encode(row["source"]), row["id"]),
            )
        return {row["id"] for row in incoming}

    source.pop("order_error", None)
    target_id = next(iter(targets), None)
    diff = _pending_differences(pending, source, reviewed_row_id)
    overrides = _merged_overrides(winner, pending, diff)
    target_snapshot = None
    if target_id:
        tx = txs[target_id]
        diff.extend(_target_differences(group, pending, tx, reviewed_row_id))
        overrides = {"card_id": tx["card_id"], "note": tx.get("note"), **overrides}
        target_snapshot = digest(comparable_snapshot(transaction_snapshot(target_id)))
    source["reconciliation"] = {
        "kind": "conflict" if diff else "matched" if target_id else "merged",
        "differences": diff,
    }
    source["diagnostic_reference"] = request_id.get()
    origins = []
    for row in group:
        origins = combined_origins(origins, row["origins"])
    c.execute(
        "UPDATE import_rows SET source_json=?,origins_json=?,overrides_json=?,target_id=?,target_snapshot=?,version=version+1 WHERE id=?",
        (
            encode(source),
            encode(origins),
            encode(overrides),
            target_id,
            target_snapshot,
            winner["id"],
        ),
    )
    for donor in pending:
        if donor["id"] != winner["id"]:
            c.execute(
                "UPDATE import_rows SET merged_into=?,version=version+1 WHERE id=?",
                (winner["id"], donor["id"]),
            )
    refs = set().union(*(execution_refs(r["source"]) for r in group))
    diagnostics.emit("import.merged", count=len(refs))
    return {r["id"] for r in pending}


def _pending_differences(pending, source, reviewed_row_id):
    """Manual values and open conflicts that the aggregate would override."""
    diff = []
    for row in pending:
        accepted_single = row["id"] == reviewed_row_id or (
            row["source"].get("reconciliation", {}).get("resolved")
            and not row["source"].get("order_executions")
        )
        for field in (
            sorted(set(row["overrides"]) - {"card_id", "note"})
            if not accepted_single
            else []
        ):
            diff.append(
                {
                    "field": field,
                    "current": row["overrides"][field],
                    "incoming": source["payload"].get(field),
                }
            )
        if row["target_id"] == "new":
            diff.append(
                {
                    "field": "manual_overrides",
                    "current": "Eseguito distinto",
                    "incoming": "Totali degli eseguiti PDF",
                }
            )
        old_meta = row["source"].get("reconciliation", {})
        if old_meta.get("kind") == "conflict" and not old_meta.get("resolved"):
            diff.extend(old_meta.get("differences", []))
    return diff


def _merged_overrides(winner, pending, diff):
    """Card and note of the pending rows; a disagreement becomes a difference."""
    overrides = dict(winner["overrides"])
    if winner["source"].get("reconciliation", {}).get("resolved") and not winner[
        "source"
    ].get("order_executions"):
        overrides = {k: v for k, v in overrides.items() if k in ("card_id", "note")}
    for row in pending:
        for field in ("card_id", "note"):
            if field not in row["overrides"]:
                continue
            if field in overrides and overrides[field] != row["overrides"][field]:
                diff.append(
                    {
                        "field": "manual_overrides",
                        "current": overrides[field],
                        "incoming": row["overrides"][field],
                    }
                )
            else:
                overrides[field] = row["overrides"][field]
    return overrides


def _target_differences(group, pending, tx, reviewed_row_id):
    recorded = [r for r in group if r["transaction_id"] == tx["id"]]
    # Earlier versions of this order remain linked for undo/redo.
    # Compare the fullest recorded version, not an old partial fill.
    if recorded and not any(
        r["id"] == reviewed_row_id and r["target_id"] == tx["id"] for r in pending
    ):
        baseline = max(
            reversed(recorded), key=lambda r: len(execution_refs(r["source"]))
        )
        return transaction_differences(baseline["source"].get("payload", {}), tx)
    if not recorded:
        return [
            {
                "field": "manual_overrides",
                "current": "Destinazione scelta manualmente",
                "incoming": "Ordine aggregato",
            }
        ]
    return []
