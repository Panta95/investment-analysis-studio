"""Explicit addition of selected PDF occurrences, including identical fills."""

import hashlib
from copy import deepcopy

from app.db import broker_imports as db
from app.db.connection import transaction
from app.db.history import encode
from app.db.history_transactions import transaction_snapshot
from app.services.errors import ConflictError, ServiceError
from app.services.imports.fingerprint import digest
from app.services.imports.matching import combined_origins, transaction_differences
from app.services.imports.orders import (
    aggregate_order,
    effective_source,
    execution_signature,
    executions,
    order_key,
    part_key,
)
from app.services.transaction_history import comparable_snapshot


def occurrence_id(origin):
    return hashlib.sha256(
        encode([origin["document_id"], origin["locator"]]).encode()
    ).hexdigest()


def row_parts(row):
    """Recover legacy deduplicated origins; accepted aggregates retain their parts."""
    source = effective_source(row)
    if not order_key(source):
        raise ValueError(
            "Seleziona contabili PDF di acquisto o vendita con riferimento d’ordine."
        )
    economic_overrides = set(row["overrides"]) - {"card_id", "note"}
    if economic_overrides and (
        source.get("order_executions")
        or not source.get("reconciliation", {}).get("resolved")
    ):
        raise ValueError(
            "Conferma le correzioni delle singole contabili prima di aggregare."
        )
    origins = [
        o
        for o in combined_origins([], row["origins"])
        if order_key(o.get("extracted", {})) == order_key(source)
    ]
    if source.get("order_executions"):
        parts = deepcopy(executions(source))
    else:
        if len(origins) > 1 and (
            economic_overrides
            or source.get("manual_fields")
            or source.get("execution_choices")
        ):
            raise ValueError(
                "Le vecchie fonti accorpate contengono correzioni: verifica le singole contabili prima di sommarle."
            )
        parts = []
        for origin in origins:
            part = deepcopy(source if len(origins) == 1 else origin["extracted"])
            part["occurrence_origin"] = {
                k: origin[k] for k in ("document_id", "locator", "filename")
            }
            part["execution_occurrence_id"] = occurrence_id(origin)
            parts.append(part)
    for part in parts:
        if not part.get("execution_occurrence_id"):
            matches = [
                o
                for o in origins
                if execution_signature(o["extracted"]) == execution_signature(part)
            ]
            # Corrections retain the legacy tranche identity if the extracted
            # signature is an accepted variant of that execution.
            if not matches:
                variants = source.get("execution_splits", {}).get(
                    part.get("broker_id"), {}
                )
                matches = [
                    o
                    for o in origins
                    if o["extracted"].get("broker_id") == part.get("broker_id")
                    and (
                        not part.get("execution_part_id")
                        or variants.get(execution_signature(o["extracted"]))
                        == part["execution_part_id"]
                    )
                ]
            if not matches:
                raise ValueError(
                    "Origine della tranche non disponibile: verifica i documenti dell’ordine."
                )
            origin = sorted(matches, key=lambda o: (o["document_id"], o["locator"]))[0]
            part["execution_occurrence_id"] = occurrence_id(origin)
            part["occurrence_origin"] = {
                k: origin[k] for k in ("document_id", "locator", "filename")
            }
        for key in (
            "execution_splits",
            "execution_choices",
            "reconciliation",
            "order_error",
            "explicit_new_part",
        ):
            part.pop(key, None)
    if not parts:
        raise ValueError("Nessuna contabile valida da aggregare.")
    # Validate the economic fields using the same calculation as the final order.
    aggregate_order(parts)
    return parts


def aggregation_summary(row):
    if (
        row["transaction_id"]
        or row["merged_into"]
        or row["source"].get("reconciliation", {}).get("kept_existing")
    ):
        return None
    try:
        parts = row_parts(row)
        source = aggregate_order(parts)
    except (ValueError, KeyError, TypeError):
        return None
    return {
        "parts": len(parts),
        "quantity": source["payload"]["quantity"],
        "price": source["payload"]["price"],
        "total": source["total"],
    }


class TooFewParts(ServiceError):
    """Una sola contabile: non c'e' niente da sommare."""


#: Righe che non si possono piu' sommare: gia' registrate, unite o escluse.
CLOSED = (
    "merged",
    "imported",
    "already_recorded",
    "missing_transaction",
    "excluded",
    "ignored",
)


def _portfolio_rows(c, user_id, portfolio_id):
    return [
        db.decode(r)
        for r in c.execute(
            "SELECT r.* FROM import_rows r JOIN import_batches b ON b.id=r.batch_id WHERE b.user_id=? AND b.portfolio_id=?",
            (user_id, portfolio_id),
        )
    ]


def _linked_transaction(selected, recorded, portfolio_id):
    """La transazione a cui l'ordine e' gia' legato, se c'e', con la sua fotografia."""
    targets = {r["transaction_id"] for r in recorded} | {
        r["target_id"] for r in selected if r["target_id"] not in (None, "new")
    }
    if len(targets) > 1:
        raise ServiceError(
            "Le contabili sono collegate a più transazioni: verifica il registro prima di aggregare."
        )
    target_id = next(iter(targets), None)
    snapshot = transaction_snapshot(target_id) if target_id else None
    if target_id and (
        not snapshot or snapshot["transaction"]["portfolio_id"] != portfolio_id
    ):
        raise ServiceError("L’operazione collegata non è disponibile nel portafoglio.")
    if snapshot and any(
        r["target_id"] == target_id
        and r["target_snapshot"] != digest(comparable_snapshot(snapshot))
        for r in selected
    ):
        raise ConflictError(
            "L’operazione collegata è cambiata: aggiorna il confronto prima di aggregare.",
            code="import_changed",
        )
    return target_id, snapshot


def _aggregation_sources(selected, recorded, target_id, snapshot):
    """Le righe da sommare: quelle scelte, precedute dalla tranche gia' registrata."""
    sources = list(selected)
    if recorded:
        baseline = max(
            recorded, key=lambda r: (len(executions(r["source"])), r["version"])
        )
        if transaction_differences(
            {**baseline["source"]["payload"], **baseline["overrides"]},
            snapshot["transaction"],
        ):
            raise ServiceError(
                "L’operazione registrata è stata modificata: confrontala prima di aggiungere tranche."
            )
        sources.insert(0, baseline)
    elif target_id:
        raise ServiceError(
            "Manca la provenienza dell’operazione collegata: verifica il confronto prima di aggregare."
        )
    return sources


def _kept_choice(row, part):
    """La scelta gia' accettata per una tranche, quando si estende un aggregato
    corretto. Le decisioni piu' vecchie usano il riferimento del broker, le nuove
    l'occorrenza."""
    old_choices = row["source"].get("execution_choices", {})
    choice = old_choices.get(part_key(part, {}))
    if choice:
        return choice
    return next(
        (
            v
            for v in old_choices.values()
            if execution_signature(v["source"]) == execution_signature(part)
        ),
        None,
    )


def _summed_sources(sources, ids):
    """Scelte di scheda e nota, provenienze, tranche e scelte delle righe da sommare."""
    overrides, origins, parts, choices = {}, [], {}, {}
    for row in sources:
        for field, value in row["overrides"].items():
            if row["id"] in ids and field in ("card_id", "note"):
                if field in overrides and overrides[field] != value:
                    raise ValueError(
                        "Le schede o le note scelte non concordano: completa il confronto prima di aggregare."
                    )
                overrides[field] = value
        origins = combined_origins(origins, row["origins"])
        for part in row_parts(row):
            identity = part["execution_occurrence_id"]
            if identity in parts and execution_signature(
                parts[identity]
            ) != execution_signature(part):
                raise ValueError("La stessa tranche contiene correzioni discordanti.")
            parts[identity] = part
            choice = _kept_choice(row, part)
            if choice:
                choices[part_key(part, {})] = {
                    **deepcopy(choice),
                    "source": deepcopy(part),
                }
    return overrides, origins, parts, choices


def plan_aggregation(selected, all_rows, portfolio_id):
    """L'operazione che nasce sommando le contabili scelte, senza scrivere nulla.

    ``selected`` sono le righe della bozza (dal database), ``all_rows`` tutte le
    righe d'importazione del portafoglio: le tranche gia' registrate dello stesso
    ordine entrano nella somma e la transazione registrata diventa il bersaglio.
    """
    ids = [r["id"] for r in selected]
    key = order_key(selected[0]["source"])
    if not key or any(order_key(r["source"]) != key for r in selected):
        raise ServiceError(
            "Seleziona contabili dello stesso ordine, titolo, operazione, valuta e giornata."
        )
    recorded = [
        r for r in all_rows if r["transaction_id"] and order_key(r["source"]) == key
    ]
    target_id, snapshot = _linked_transaction(selected, recorded, portfolio_id)
    sources = _aggregation_sources(selected, recorded, target_id, snapshot)
    try:
        overrides, origins, parts, choices = _summed_sources(sources, ids)
        if len(parts) < 2:
            raise TooFewParts("Seleziona almeno due contabili da aggregare.")
        source = aggregate_order(list(parts.values()))
        if choices:
            source["execution_choices"] = choices
    except (ValueError, KeyError, TypeError) as exc:
        raise ServiceError(
            str(exc)
            if isinstance(exc, ValueError)
            else "Completa i dati economici delle contabili prima di aggregare."
        ) from exc
    if snapshot:
        overrides.setdefault("card_id", snapshot["transaction"]["card_id"])
        overrides.setdefault("note", snapshot["transaction"].get("note"))
    source["reconciliation"] = {
        "kind": "resolved",
        "resolved": True,
        "differences": [],
        "bulk_aggregate": True,
    }
    summary = {
        "parts": len(parts),
        **source["payload"],
        "total": source["total"],
        "target_id": target_id,
    }
    return {
        "source": source,
        "origins": origins,
        "overrides": overrides,
        "target_id": target_id,
        "snapshot": snapshot,
        "summary": summary,
    }


def order_groups(rows, views, all_rows, portfolio_id):
    """Gli ordini della bozza con piu' contabili da sommare, senza selezione.

    Si raccolgono le righe ancora aperte con la stessa chiave d'ordine (ordine,
    titolo, operazione, valuta, giorno). Un gruppo c'e' se le contabili sono
    almeno due, contando le tranche gia' registrate dello stesso ordine: la
    pagina lo mostra con la somma e un solo "Aggrega". Se la somma non si puo'
    fare, il gruppo dice perche'.
    """
    stored = {r["id"]: r for r in rows}
    members = {}
    for view in views:
        if view["aggregation"] is None or view["status"] in CLOSED:
            continue
        key = order_key(view["source"])
        if key:
            members.setdefault(key, []).append(view)
    groups = []
    for key, group in members.items():
        # Un solo ordine gia' sommato non ha altro da aggiungere.
        if len(group) == 1 and group[0]["source"].get("order_executions"):
            continue
        entry = {
            "broker_order": key[0],
            "row_ids": [view["id"] for view in group],
            "summary": None,
            "error": None,
        }
        try:
            plan = plan_aggregation(
                [stored[view["id"]] for view in group], all_rows, portfolio_id
            )
            summary = plan["summary"]
            entry["summary"] = {
                "parts": summary["parts"],
                "quantity": summary.get("quantity"),
                "price": summary.get("price"),
                "fees": summary.get("fees"),
                "total": summary["total"],
                "target_id": summary["target_id"],
            }
        except TooFewParts:
            continue
        except ServiceError as exc:
            entry["error"] = str(exc)
        groups.append(entry)
    return groups


def aggregate_selected(service, user_id, batch_id, payload):
    with transaction() as c:
        batch, _ = service._batch(user_id, batch_id)
        preview = service.preview(user_id, batch_id)
        if payload.preview_token != preview["preview_token"]:
            raise ConflictError(
                "L’anteprima è cambiata: aggiornala prima di aggregare.",
                code="import_changed",
            )
        ids = [r.id for r in payload.rows]
        if len(set(ids)) != len(ids):
            raise ServiceError("La selezione contiene righe ripetute.")
        views = {r["id"]: r for r in preview["rows"]}
        selected = []
        for item in payload.rows:
            view = views.get(item.id)
            if not view or view["version"] != item.version or view["status"] in CLOSED:
                raise ConflictError(
                    "La selezione contiene righe non disponibili o modificate.",
                    code="import_changed",
                )
            selected.append(db.get_row(user_id, item.id))
        all_rows = _portfolio_rows(c, user_id, batch["portfolio_id"])
        plan = plan_aggregation(selected, all_rows, batch["portfolio_id"])
        winner = _write_plan(c, plan, selected)
        # Solo la riga nata dalla somma: le altre sono unite in lei, e
        # rivalutare tutta la bozza raddoppiava il tempo di ogni «Aggrega».
        service._record_review(user_id, batch_id, [winner])
        return {
            "batch_id": batch_id,
            "row_id": winner,
            "summary": plan["summary"],
        }


def _write_plan(c, plan, selected):
    """Scrive la somma sulla prima riga e unisce in lei le altre. Ne da' l'id."""
    snapshot = plan["snapshot"]
    winner = selected[0]
    c.execute(
        "UPDATE import_rows SET source_json=?,origins_json=?,overrides_json=?,target_id=?,target_snapshot=?,version=version+1 WHERE id=?",
        (
            encode(plan["source"]),
            encode(plan["origins"]),
            encode(plan["overrides"]),
            plan["target_id"],
            digest(comparable_snapshot(snapshot)) if snapshot else None,
            winner["id"],
        ),
    )
    for donor in selected[1:]:
        c.execute(
            "UPDATE import_rows SET merged_into=?,version=version+1 WHERE id=?",
            (winner["id"], donor["id"]),
        )
    return winner["id"]


def aggregate_orders(service, user_id, batch_id, payload):
    """Tutti gli ordini sommabili della bozza in un colpo, ognuno con le sue contabili.

    Sono gli stessi gruppi che la pagina mostra con «Aggrega in un'operazione»:
    l'anteprima si calcola una volta sola invece che una per ordine, e la
    scrittura e' una. Un ordine che non si puo' sommare resta com'e', con il suo
    motivo nella risposta; gli altri si aggregano lo stesso.
    """
    with transaction() as c:
        batch, _ = service._batch(user_id, batch_id)
        preview = service.preview(user_id, batch_id)
        if payload.preview_token != preview["preview_token"]:
            raise ConflictError(
                "L’anteprima è cambiata: aggiornala prima di aggregare.",
                code="import_changed",
            )
        all_rows = _portfolio_rows(c, user_id, batch["portfolio_id"])
        aggregated, skipped = [], []
        for group in preview["orders"]:
            if group["summary"] is None:
                skipped.append(
                    {"broker_order": group["broker_order"], "reason": group["error"]}
                )
                continue
            selected = [db.get_row(user_id, row_id) for row_id in group["row_ids"]]
            try:
                plan = plan_aggregation(selected, all_rows, batch["portfolio_id"])
            except ServiceError as exc:
                skipped.append(
                    {"broker_order": group["broker_order"], "reason": str(exc)}
                )
                continue
            aggregated.append(
                {
                    "broker_order": group["broker_order"],
                    "row_id": _write_plan(c, plan, selected),
                    "summary": plan["summary"],
                }
            )
        if aggregated:
            service._record_review(
                user_id, batch_id, [item["row_id"] for item in aggregated]
            )
        return {"batch_id": batch_id, "aggregated": aggregated, "skipped": skipped}
