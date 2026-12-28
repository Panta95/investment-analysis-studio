"""Explicit, read-only comparison context for the import review UI."""

from itertools import combinations

from app.services.imports.matching import execution_refs, same_identity
from app.services.imports.orders import (
    aggregate_as_parts,
    effective_source,
    execution_signature,
    executions,
    order_key,
    part_key,
    split_maps,
)


def origin_key(origin):
    return origin["document_id"], origin["locator"]


def aggregation_proposals(row, related, documents):
    if any(
        p.get("execution_occurrence_id")
        for r in [row, *related]
        for p in r["source"].get("order_executions", [])
    ):
        return []
    proposals = []
    own = {origin_key(o) for o in row["origins"]}
    for a, b in combinations(documents, 2):
        if (
            not a["can_use"]
            or not b["can_use"]
            or not ({origin_key(a), origin_key(b)} & own)
        ):
            continue
        pending = {d["comparison_row_id"] for d in (a, b)} - {None}
        if len(pending) > 1:
            continue
        donor = next((r for r in related if r["id"] in pending), None)
        selected = {origin_key(a), origin_key(b)}
        recorded = [
            r
            for r in related
            if r["transaction_id"]
            and any(origin_key(o) in selected for o in r["origins"])
        ]
        targets = {r["transaction_id"] for r in recorded}
        targets.update(
            r["target_id"]
            for r in [row, *([donor] if donor else [])]
            if r["target_id"] not in (None, "new")
        )
        if len(targets) > 1:
            continue
        sources = [effective_source(row)]
        if donor:
            sources.append(effective_source(donor))
        if recorded:
            sources.append(
                effective_source(
                    max(
                        reversed(recorded),
                        key=lambda r: len(
                            r["source"].get("order_executions", [r["source"]])
                        ),
                    )
                )
            )
        try:
            combined = aggregate_as_parts(sources, [a["extracted"], b["extracted"]])
        except ValueError:
            continue
        proposals.append(
            {
                "documents": [
                    {"document_id": d["document_id"], "locator": d["locator"]}
                    for d in (a, b)
                ],
                "comparison_row_id": donor["id"] if donor else None,
                "target_id": next(iter(targets), None),
                "preview": {
                    **combined["payload"],
                    "total": combined["total"],
                    "parts": len(combined["order_executions"]),
                },
            }
        )
    return proposals


def same_day_and_type(a, b):
    """Condizione necessaria sia di same_identity sia di una chiave d'ordine
    uguale: due dizionari letti invece di un confronto completo.

    La revisione confronta ogni riga con tutte quelle del portafoglio, e con
    qualche centinaio di contabili il confronto completo su ogni coppia rendeva
    lenta ogni anteprima, e quindi ogni «Aggrega».
    """
    return a.get("type") == b.get("type") and a.get("trade_date") == b.get("trade_date")


def related_rows(row, all_rows):
    source = row["source"]
    key = order_key(source)
    return [
        r
        for r in all_rows
        if r["id"] != row["id"]
        and not r["merged_into"]
        and same_day_and_type(source, r["source"])
        and (
            same_identity(source, r["source"])
            or (key is not None and order_key(r["source"]) == key)
        )
    ]


def review_context(row, all_rows, candidates, errors):
    related = related_rows(row, all_rows)
    documents = _documents(row, related)
    refs = execution_refs(row["source"])
    return {
        "aggregations": aggregation_proposals(row, related, documents)
        if not row["transaction_id"] and not row["merged_into"]
        else [],
        "reasons": errors,
        "documents": documents,
        "transactions": [
            _candidate_transaction(tx, all_rows, refs) for tx in candidates
        ],
        "comparisons": [
            {
                "row_id": r["id"],
                "version": r["version"],
                "payload": {**r["source"].get("payload", {}), **r["overrides"]},
                "overrides": list(r["overrides"]),
            }
            for r in related
        ],
        "can_distinct": _can_distinct(row, related, refs),
        "order_members": _order_members(row, related, refs),
    }


def _documents(row, related):
    """Un elemento per documento d'origine della riga e delle righe collegate."""
    choices = {}
    for owner in [*related, row]:
        choices.update(owner["source"].get("execution_choices", {}))
    splits = split_maps([r["source"] for r in [*related, row]])
    documents_by_origin = {}
    for owner in [row, *related]:
        counterpart = (
            owner["id"] != row["id"]
            and not owner["transaction_id"]
            and same_identity(row["source"], owner["source"])
        )
        for origin in owner["origins"]:
            key = (origin["document_id"], origin["locator"])
            document = documents_by_origin.setdefault(
                key, _document(row, origin, choices, splits)
            )
            if counterpart and document["comparison_row_id"] is None:
                document["comparison_row_id"] = owner["id"]
    return list(documents_by_origin.values())


def _document(row, origin, choices, splits):
    source = origin.get("extracted", {})
    try:
        choice = choices.get(part_key(source, splits))
        unknown_part = False
    except ValueError:
        choice, unknown_part = None, True
    signature = execution_signature(source)
    return {
        **origin,
        "comparison_row_id": None,
        "accepted": bool(choice and signature == execution_signature(choice["source"])),
        "needs_review": bool(
            unknown_part or (choice and signature not in choice["alternatives"])
        ),
        "can_use": bool(
            source
            and not source.get("errors")
            and not source.get("excluded")
            and same_identity(row["source"], source)
        ),
    }


def _candidate_transaction(tx, all_rows, refs):
    linked = [r for r in all_rows if r["transaction_id"] == tx["id"]]
    known = set().union(*(execution_refs(r["source"]) for r in linked))
    orders = {
        p.get("broker_order")
        for r in linked
        for p in executions(r["source"])
        if p.get("broker_order")
    }
    return {
        **tx,
        # Shown beside the documents: the ledger itself stores no refs.
        "broker_order": ", ".join(sorted(orders)) or None,
        "broker_id": ", ".join(sorted(known)) or None,
        "can_keep": not refs or bool(known and refs <= known),
    }


def _can_distinct(row, related, refs):
    same_order = any(
        order_key(row["source"]) is not None
        and order_key(r["source"]) == order_key(row["source"])
        for r in related
    )
    return (
        not row["source"].get("order_executions")
        and not same_order
        and not any(refs & execution_refs(r["source"]) for r in related)
    )


def _order_members(row, related, refs):
    if not order_key(row["source"]):
        return 0
    return len(
        set().union(
            refs,
            *(
                execution_refs(r["source"])
                for r in related
                if order_key(r["source"]) == order_key(row["source"])
            ),
        )
    )
