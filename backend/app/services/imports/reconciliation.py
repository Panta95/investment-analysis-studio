"""Match newly uploaded drafts with other drafts and recorded transactions.

Reconcile only on writes. Old recorded transactions are never mutated here.
"""

from __future__ import annotations

from app.core.diagnostics import diagnostics, request_id
from app.db import broker_imports as db
from app.db.history import encode
from app.db.history_transactions import transaction_snapshot
from app.db.instrument_cards import card_columns
from app.db.transactions import list_transactions
from app.services.imports.fingerprint import digest
from app.services.imports.matching import (
    close,
    combined_origins,
    differences,
    execution_refs,
    same_identity,
    transaction_differences,
)
from app.services.imports.order_merge import merge_orders
from app.services.imports.orders import order_key
from app.services.imports.view import view_row
from app.services.settlement import settled_cash
from app.services.transaction_history import comparable_snapshot


def reconcile_upload(service, c, user_id, portfolio_id, new_ids):
    handled = merge_orders(c, user_id, portfolio_id, new_ids)

    def load():
        return [
            db.decode(r)
            for r in c.execute(
                "SELECT r.* FROM import_rows r JOIN import_batches b ON b.id=r.batch_id WHERE b.user_id=? AND b.portfolio_id=?",
                (user_id, portfolio_id),
            )
        ]

    rows = load()
    txs = list_transactions(portfolio_id)
    cards = [
        dict(r) for r in c.execute(f"SELECT {card_columns(c)} FROM instrument_cards")
    ]
    consumed = _pair_identical(c, rows, new_ids)
    if consumed:
        rows = load()
    for row, kind, identifier, matches in _decisions(rows, txs, new_ids, handled):
        if row["id"] in consumed:
            continue
        if kind == "row":
            other = next(r for r in rows if r["id"] == identifier)
            if _merge_rows(c, row, other, consumed):
                consumed.update((row["id"], other["id"]))
            continue
        tx = next((t for t in txs if t["id"] == identifier), None)
        if tx is not None:
            _match_transaction(service, c, row, tx, matches, rows, txs, cards)


def _pair_identical(c, rows, new_ids) -> set:
    """Eseguiti Zurich identici: un PDF per ciascuna riga uguale dell'Excel.

    Due eseguiti della stessa giornata con quantità e totale uguali si
    distinguono soltanto per il numero dell'eseguito, che l'Excel non riporta:
    ogni PDF descrive una delle righe uguali, e quale sia è indifferente. Si
    accoppiano nell'ordine dei documenti quando le righe uguali vengono da un
    solo Excel e i PDF hanno numeri diversi; il resto torna al confronto.
    """
    groups = {}
    for row in rows:
        source = row["source"]
        if (
            source.get("broker") != "zurich"
            or not source.get("type")
            or row["transaction_id"]
            or row["merged_into"]
            or source.get("errors")
            or source.get("excluded")
        ):
            continue
        key = (
            source.get("instrument_key"),
            source["type"],
            source.get("trade_date"),
            source.get("quantity"),
            source.get("total"),
        )
        groups.setdefault(key, []).append(row)
    consumed = set()
    for group in groups.values():
        sheets = [r for r in group if not execution_refs(r["source"])]
        documents = [r for r in group if execution_refs(r["source"])]
        refs = [ref for r in documents for ref in execution_refs(r["source"])]
        if (
            len(sheets) < 2
            or not documents
            or len({r["document_id"] for r in sheets}) != 1
            or len(set(refs)) != len(refs)
            or not any(r["id"] in new_ids for r in group)
        ):
            continue
        sheets.sort(key=lambda r: r["ordinal"])
        documents.sort(key=lambda r: (r["source"].get("execution_time") or "", r["id"]))
        for document, sheet in zip(documents, sheets, strict=False):
            if _merge_rows(c, document, sheet, consumed):
                consumed.update((document["id"], sheet["id"]))
    return consumed


def _decisions(rows, txs, new_ids, handled):
    """Rows with exactly one counterpart, a draft or a transaction.

    Determine all candidates before any merge, so repeated executions cannot
    become artificially unique as the loop consumes the first match.
    """
    pending = [r for r in rows if not r["transaction_id"] and not r["merged_into"]]
    decisions = []
    for row in pending:
        if (
            row["id"] not in new_ids
            or row["id"] in handled
            or row["source"].get("errors")
            or row["source"].get("excluded")
            or row["source"].get("explicit_new_part")
        ):
            continue
        groups = _counterparts(row, rows, txs)
        if len(groups) != 1:
            continue
        (kind, identifier), matches = next(iter(groups.items()))
        if _ambiguous(row, kind, pending, new_ids):
            continue
        decisions.append((row, kind, identifier, matches))
    return decisions


def _counterparts(row, rows, txs):
    """Drafts and transactions that describe the same operation, grouped by target."""
    source = row["source"]
    groups = {}
    for other in rows:
        if (
            other["id"] == row["id"]
            or other["merged_into"]
            or other["document_id"] == row["document_id"]
            or not same_identity(source, other["source"])
        ):
            continue
        target = other["transaction_id"] or (
            other["target_id"] if other["target_id"] != "new" else None
        )
        groups.setdefault(
            ("tx", target) if target else ("row", other["id"]), []
        ).append(other)
    for tx in txs:
        if not same_identity(source, tx):
            continue
        origins = [r for r in rows if r["transaction_id"] == tx["id"]]
        refs = set().union(*(execution_refs(r["source"]) for r in origins))
        if execution_refs(source) and refs and not execution_refs(source) & refs:
            continue
        groups.setdefault(("tx", tx["id"]), origins)
    return groups


def _ambiguous(row, kind, pending, new_ids) -> bool:
    """Symmetric uniqueness, including every new row in this upload."""
    peers = [
        r
        for r in pending
        if r["id"] != row["id"] and same_identity(row["source"], r["source"])
    ]
    if kind == "row":
        return len(peers) != 1
    return any(r["id"] in new_ids for r in peers)


def _merge_rows(c, row, other, consumed) -> bool:
    """Merge two drafts of the same operation; True when one absorbed the other."""
    if (
        other["id"] in consumed
        or other["source"].get("errors")
        or other["source"].get("excluded")
    ):
        return False
    if (
        order_key(row["source"])
        and order_key(row["source"]) == order_key(other["source"])
        and not differences(other["source"], row["source"])
    ):
        # Identical PDF economics do not establish that two files are
        # the same fill. Keep both drafts for explicit aggregation.
        return False
    diff = differences(other["source"], row["source"])
    # Explicit corrections/target choices need a human comparison.
    if _manual(other) or _manual(row) or other["target_id"]:
        diff.append(
            {
                "field": "manual_overrides",
                "current": "Correzioni manuali",
                "incoming": "Nuova fonte",
            }
        )
    if diff:
        row["source"]["reconciliation"] = {
            "kind": "conflict",
            "source_row_id": other["id"],
            "source_version": other["version"],
            "differences": diff,
        }
        c.execute(
            "UPDATE import_rows SET source_json=?,version=version+1 WHERE id=?",
            (encode(row["source"]), row["id"]),
        )
        diagnostics.emit("import.conflict", level="WARNING", count=len(diff))
        return False
    # Within one batch retain the existing row; across batches the
    # current workspace owns the canonical row.
    winner, donor = (
        (other, row) if other["batch_id"] == row["batch_id"] else (row, other)
    )
    primary = (
        row["source"] if row["source"].get("source_kind") == "pdf" else other["source"]
    )
    source = dict(primary)
    source["reconciliation"] = {"kind": "merged", "differences": []}
    source["diagnostic_reference"] = request_id.get()
    c.execute(
        "UPDATE import_rows SET source_json=?,origins_json=?,version=version+1 WHERE id=?",
        (
            encode(source),
            encode(combined_origins(winner["origins"], donor["origins"])),
            winner["id"],
        ),
    )
    c.execute(
        "UPDATE import_rows SET merged_into=?,version=version+1 WHERE id=?",
        (winner["id"], donor["id"]),
    )
    diagnostics.emit("import.merged", count=2)
    return True


def _manual(row) -> bool:
    """Correzioni manuali della riga. La scheda scelta per la denominazione del
    broker (Zurich) non lo è: ogni riga con quel nome la riceve comunque."""
    overrides = dict(row["overrides"])
    if overrides.get("card_id") and overrides["card_id"] == row["source"].get(
        "alias_card_id"
    ):
        overrides.pop("card_id")
    return bool(overrides)


def _match_transaction(service, c, row, tx, matches, rows, txs, cards):
    """Point a draft at the recorded transaction it describes."""
    identifier = tx["id"]
    diff = []
    for other in matches:
        diff.extend(differences(other["source"], row["source"]))
    source = _reuse_prior_pdf(row, matches, diff)
    if not close(source.get("total"), abs(settled_cash(tx))):
        diff.append(
            {
                "field": "total",
                "current": abs(settled_cash(tx)),
                "incoming": source.get("total"),
            }
        )
    row["overrides"] = {"card_id": tx["card_id"], "note": tx.get("note")}
    row["target_id"] = identifier
    row["target_snapshot"] = digest(
        comparable_snapshot(transaction_snapshot(identifier))
    )
    view = view_row(service, row, cards, txs, rows)
    if (
        source.get("source_kind") == "xlsx"
        and not diff
        and any(r["transaction_id"] for r in matches)
    ):
        _fill_missing_from(tx, row, view["missing"])
        view = view_row(service, row, cards, txs, rows)
    financial = transaction_differences(view["payload"], tx)
    if financial and _needs_review(service, source, tx, matches, rows, txs, cards):
        diff.extend(financial)
    source["reconciliation"] = {
        "kind": "conflict" if diff else "matched",
        "differences": diff,
        "pdf_added": source.get("source_kind") == "pdf"
        and not _has_recorded_pdf(matches),
    }
    source["diagnostic_reference"] = request_id.get()
    origins = row["origins"]
    for other in matches:
        origins = combined_origins(origins, other["origins"])
    c.execute(
        "UPDATE import_rows SET source_json=?,origins_json=?,overrides_json=?,target_id=?,target_snapshot=?,version=version+1 WHERE id=?",
        (
            encode(source),
            encode(origins),
            encode(row["overrides"]),
            identifier,
            row["target_snapshot"],
            row["id"],
        ),
    )
    diagnostics.emit(
        "import.conflict" if diff else "import.matched",
        level="WARNING" if diff else "INFO",
        count=len(diff),
    )


def _reuse_prior_pdf(row, matches, diff):
    """Reuse a previously confirmed PDF when a later Excel omits taxes/rateo.

    Keep the new Excel in origins for auditability."""
    source = row["source"]
    prior_pdf = next(
        (
            r
            for r in matches
            if r["transaction_id"] and r["source"].get("source_kind") == "pdf"
        ),
        None,
    )
    if source.get("source_kind") == "xlsx" and prior_pdf and not diff:
        source = dict(prior_pdf["source"])
        source.pop("reconciliation", None)
        row["source"] = source
    return source


def _fill_missing_from(tx, row, missing):
    """A cumulative Excel still omits taxes/rateo. Reuse only missing fields
    from its uniquely matched recorded event."""
    for field in missing:
        if tx.get(field) is not None:
            row["overrides"][field] = tx[field]
            if field == "tax":
                row["overrides"]["tax_source"] = tx.get("tax_source", "legacy")


def _needs_review(service, source, tx, matches, rows, txs, cards) -> bool:
    """Source disagreement or changed manual values require review;
    adding fields missing from an Excel is a normal integration."""
    if (
        not matches
        or source.get("source_kind") != "pdf"
        or any(set(r["overrides"]) - {"card_id", "note"} for r in matches)
    ):
        return True
    return any(
        transaction_differences(
            view_row(service, prior, cards, txs, rows)["payload"], tx
        )
        for prior in matches
        if prior["transaction_id"]
    )


def _has_recorded_pdf(matches) -> bool:
    return any(
        o.get("extracted", {}).get("source_kind") == "pdf"
        for r in matches
        if r["transaction_id"]
        for o in r["origins"]
    )
