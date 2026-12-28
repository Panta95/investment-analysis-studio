"""Apply an explicit review choice to drafts, never to financial history."""

from copy import deepcopy
from dataclasses import dataclass

from app.db import broker_imports as db
from app.db.history import encode
from app.db.history_transactions import transaction_snapshot
from app.services.errors import ConflictError, ServiceError
from app.services.imports.fingerprint import digest
from app.services.imports.matching import combined_origins, same_identity
from app.services.imports.order_merge import merge_orders
from app.services.imports.orders import (
    aggregate_as_parts,
    aggregate_order,
    choose_execution,
    effective_source,
    execution_signature,
    executions,
    order_key,
    split_maps,
)
from app.services.imports.review import related_rows
from app.services.transaction_history import comparable_snapshot

_KEPT_FIELDS = (
    "card_id",
    "type",
    "trade_date",
    "quantity",
    "price",
    "amount",
    "fees",
    "tax",
    "tax_source",
    "accrued_interest",
    "fx_rate",
    "fees_currency",
    "tax_currency",
    "taxable_share",
    "generated_loss",
    "note",
)

_MESSAGES = {
    "aggregate_parts": "Tranche aggregate. Controlla quantità, prezzo medio e controvalore prima di registrare.",
    "keep_existing": "Operazione registrata conservata: nessun nuovo movimento.",
}


@dataclass
class _Choice:
    """The draft being rewritten by one review decision."""

    row: dict
    review: dict
    related: list
    decision: object
    fields: dict
    source: dict
    overrides: dict
    origins: list
    target_id: str | None
    target: dict | None = None
    donor: dict | None = None

    def keep_only_labels(self):
        self.overrides = {
            k: v for k, v in self.overrides.items() if k in ("note", "card_id")
        }

    def recorded_baseline(self):
        recorded = [r for r in self.related if r["transaction_id"] == self.target_id]
        if not recorded:
            return None
        return max(reversed(recorded), key=lambda r: len(executions(r["source"])))

    def merged_sources(self):
        sources = [effective_source(self.row)]
        if self.donor:
            sources.append(effective_source(self.donor))
        return sources


def apply_decision(service, c, user_id, row, batch, payload):
    preview = service.preview(user_id, batch["id"])
    if not payload.preview_token or preview["preview_token"] != payload.preview_token:
        raise ConflictError(
            "Il confronto è cambiato. Aggiorna l’anteprima prima di scegliere.",
            code="import_changed",
        )
    view = next(r for r in preview["rows"] if r["id"] == row["id"])
    choice = _choice(c, user_id, row, batch, view, payload)
    action = choice.decision.action
    if action == "manual" and choice.decision.document_id:
        _use_document(choice)
    elif action in _HANDLERS:
        _HANDLERS[action](choice)
    elif action != "manual":
        raise ServiceError("Scelta di riconciliazione non riconosciuta.")
    target_id, target, source = choice.target_id, choice.target, choice.source
    if target:
        choice.overrides.setdefault("card_id", target["card_id"])
        choice.overrides.setdefault("note", target.get("note"))
    source.pop("order_error", None)
    source["reconciliation"] = {
        "kind": "resolved",
        "resolved": True,
        "differences": [],
        "kept_existing": action == "keep_existing",
        "bulk_aggregate": any(
            p.get("execution_occurrence_id") for p in executions(source)
        ),
    }
    row.update(source=source, overrides=choice.overrides)
    if action == "manual" and order_key(source) and not source.get("order_executions"):
        source = effective_source(row)
        choice.keep_only_labels()
    c.execute(
        "UPDATE import_rows SET source_json=?,overrides_json=?,origins_json=?,target_id=?,target_snapshot=?,version=version+1 WHERE id=?",
        (
            encode(source),
            encode(choice.overrides),
            encode(choice.origins),
            target_id,
            digest(comparable_snapshot(transaction_snapshot(target_id)))
            if target
            else None,
            row["id"],
        ),
    )
    if choice.donor:
        c.execute(
            "UPDATE import_rows SET merged_into=?,version=version+1 WHERE id=?",
            (row["id"], choice.donor["id"]),
        )
    if action != "keep_existing":
        merge_orders(
            c, user_id, batch["portfolio_id"], [row["id"]], reviewed_row_id=row["id"]
        )
    service._record_review(user_id, batch["id"])
    return {
        "batch_id": batch["id"],
        "message": _MESSAGES.get(
            action,
            "Scelta salvata. Controlla la proposta aggiornata prima di registrare.",
        ),
    }


def _choice(c, user_id, row, batch, view, payload):
    """Collect the draft, the comparable rows and the chosen target."""
    decision = payload.decision
    fields = payload.fields.model_dump(mode="json", exclude_unset=True)
    if "tax" in fields and "tax_source" not in fields:
        fields["tax_source"] = "manual"
    all_rows = [
        db.decode(r)
        for r in c.execute(
            "SELECT r.* FROM import_rows r JOIN import_batches b ON b.id=r.batch_id WHERE b.user_id=? AND b.portfolio_id=? ORDER BY b.created_at,r.ordinal,r.id",
            (user_id, batch["portfolio_id"]),
        )
    ]
    choice = _Choice(
        row=row,
        review=view["review"],
        related=related_rows(row, all_rows),
        decision=decision,
        fields=fields,
        source=deepcopy(row["source"]),
        overrides={**row["overrides"], **fields},
        origins=list(row["origins"]),
        target_id=payload.target_id
        if "target_id" in payload.model_fields_set
        else row["target_id"],
    )
    if decision.comparison_row_id:
        _merge_donor(choice)
    choice.target = next(
        (t for t in choice.review["transactions"] if t["id"] == choice.target_id),
        None,
    )
    if choice.target_id not in (None, "new") and choice.target is None:
        raise ServiceError("L’operazione scelta non appartiene a questo confronto.")
    return choice


def _merge_donor(choice):
    """Absorb the comparable pending row chosen as a second source."""
    donor = next(
        (r for r in choice.related if r["id"] == choice.decision.comparison_row_id),
        None,
    )
    if (
        donor is None
        or donor["transaction_id"]
        or not same_identity(choice.source, donor["source"])
    ):
        raise ServiceError(
            "La riga scelta non è una fonte confrontabile di questa operazione."
        )
    choice.donor = donor
    choice.origins = combined_origins(choice.origins, donor["origins"])
    for field in ("card_id", "note"):
        if field in donor["overrides"]:
            choice.overrides.setdefault(field, donor["overrides"][field])
    if donor["target_id"] not in (None, "new"):
        if choice.target_id not in (None, donor["target_id"]):
            raise ServiceError(
                "Le fonti aggiornano operazioni diverse: scegli la destinazione corretta."
            )
        choice.target_id = donor["target_id"]


def _aggregate_parts(choice):
    decision, review = choice.decision, choice.review
    requested = {(d.document_id, d.locator) for d in decision.documents}
    proposal = next(
        (
            p
            for p in review["aggregations"]
            if requested == {(d["document_id"], d["locator"]) for d in p["documents"]}
        ),
        None,
    )
    if proposal is None or len(decision.documents) != 2 or len(requested) != 2:
        raise ServiceError(
            "Queste contabili non possono essere sommate come tranche distinte."
        )
    if proposal["comparison_row_id"] != decision.comparison_row_id:
        raise ServiceError("Scegli la riga associata alle due contabili da aggregare.")
    if proposal["target_id"] and choice.target_id != proposal["target_id"]:
        raise ServiceError(
            "Seleziona l’operazione registrata di questo ordine prima di aggiungere la tranche."
        )
    selected = [
        d["extracted"]
        for d in review["documents"]
        if (d["document_id"], d["locator"]) in requested
    ]
    sources = choice.merged_sources()
    if choice.target:
        baseline = choice.recorded_baseline()
        if baseline:
            sources.append(effective_source(baseline))
            choice.origins = combined_origins(choice.origins, baseline["origins"])
    try:
        choice.source = aggregate_as_parts(sources, selected)
    except ValueError as exc:
        raise ServiceError(str(exc)) from exc
    choice.keep_only_labels()


def _distinct(choice):
    if not choice.review["can_distinct"]:
        raise ServiceError(
            "I riferimenti identificano lo stesso eseguito o ordine: non è possibile creare un duplicato."
        )
    if choice.donor:
        raise ServiceError("Un’operazione distinta non può unire altre fonti.")
    choice.target_id, choice.target = "new", None


def _keep_existing(choice):
    target = choice.target
    if target is None or not target["can_keep"]:
        raise ServiceError(
            "Non puoi scartare nuovi eseguiti mantenendo un ordine incompleto."
        )
    if choice.donor:
        raise ServiceError("Conserva prima l’operazione, poi confronta le altre fonti.")
    baseline = choice.recorded_baseline()
    if baseline:
        choice.source = deepcopy(baseline["source"])
        choice.origins = combined_origins(choice.origins, baseline["origins"])
        for part in executions(choice.source):
            choose_execution(
                choice.source,
                part,
                [o["extracted"] for o in choice.origins if o.get("extracted")],
            )
    choice.overrides = {k: target.get(k) for k in _KEPT_FIELDS}
    # Keep original extracted documents untouched. The accepted proposal
    # describes the existing event and needs no financial mutation.
    choice.source["total"] = abs(target["amount_eur"])


def _use_document(choice):
    """Use one document as the source, also for a manual correction of it."""
    decision = choice.decision
    document = next(
        (
            d
            for d in choice.review["documents"]
            if d["document_id"] == decision.document_id
            and d["locator"] == decision.locator
        ),
        None,
    )
    if document is None or not document["can_use"]:
        raise ServiceError(
            "Il documento scelto non è una fonte valida per questo eseguito."
        )
    # An origin in another pending row must be consumed explicitly; otherwise
    # both rows would remain independently insertable.
    if (
        document["comparison_row_id"]
        and document["comparison_row_id"] != decision.comparison_row_id
    ):
        raise ServiceError("Scegli anche la riga da riconciliare con questo documento.")
    chosen = _chosen_execution(choice, document)
    if decision.action == "manual":
        _correct_manually(chosen, choice.fields)
    sources = choice.merged_sources()
    # A recorded aggregate contributes its other executions too: selecting
    # one constituent must never shrink the existing order.
    for other in choice.related:
        if (
            choice.target_id
            and other["transaction_id"] == choice.target_id
            and order_key(other["source"]) == order_key(chosen)
            and order_key(chosen)
        ):
            sources.append(effective_source(other))
            choice.origins = combined_origins(choice.origins, other["origins"])
    choice.origins = combined_origins(
        choice.origins,
        [
            {
                k: v
                for k, v in document.items()
                if k in ("document_id", "filename", "locator", "extracted")
            }
        ],
    )
    if order_key(chosen) and all(order_key(s) == order_key(chosen) for s in sources):
        alternatives = [p for s in sources for p in executions(s)]
        alternatives += [o["extracted"] for o in choice.origins if o.get("extracted")]
        # Store the decision on every in-memory input so it supersedes old
        # choices consistently, while only the canonical draft is written.
        try:
            for s in sources:
                s["execution_splits"] = split_maps(sources)
            for s in sources:
                choose_execution(s, chosen, alternatives)
            choice.source = aggregate_order(sources)
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc
    else:
        if any(s.get("order_executions") for s in sources):
            raise ServiceError(
                "La fonte indica un ordine diverso: non può sostituire gli altri eseguiti dell’ordine aggregato."
            )
        choice.source = chosen
    choice.keep_only_labels()


def _chosen_execution(choice, document):
    """The document's execution, keeping the identity it already has in drafts."""
    row = choice.row
    chosen = deepcopy(document["extracted"])
    for owner in [row, *choice.related]:
        for part in executions(owner["source"]):
            origin = part.get("occurrence_origin", {})
            if (
                origin.get("document_id") == document["document_id"]
                and origin.get("locator") == document["locator"]
            ):
                chosen["execution_occurrence_id"] = part["execution_occurrence_id"]
                chosen["occurrence_origin"] = deepcopy(origin)
    maps = split_maps([row["source"], *[r["source"] for r in choice.related]])
    part_id = maps.get(chosen.get("broker_id"), {}).get(execution_signature(chosen))
    if part_id:
        chosen["execution_part_id"] = part_id
    return chosen


def _correct_manually(chosen, fields):
    corrections = {k: v for k, v in fields.items() if k not in ("card_id", "note")}
    chosen["payload"].update(corrections)
    chosen["manual_fields"] = sorted(corrections)
    chosen["missing"] = [
        k for k in chosen.get("missing", []) if chosen["payload"].get(k) is None
    ]
    for field in ("type", "trade_date", "quantity"):
        if field in chosen["payload"]:
            chosen[field] = chosen["payload"][field]


_HANDLERS = {
    "aggregate_parts": _aggregate_parts,
    "distinct": _distinct,
    "keep_existing": _keep_existing,
    "use_document": _use_document,
}
