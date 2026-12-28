"""Pure aggregation of PDF executions, retaining their original economic values."""

import hashlib
import json
from copy import deepcopy
from decimal import Decimal

from app.services.imports.matching import differences


def order_key(source):
    if source.get("source_kind") != "pdf" or source.get("type") not in ("buy", "sell"):
        return None
    fields = ("broker_order", "isin", "type", "currency", "trade_date")
    key = tuple(source.get(field) for field in fields)
    if not str(source.get("broker_order") or "").strip(" -—"):
        return None
    return key if all(key) else None


def executions(source):
    return source.get("order_executions") or [source]


def execution_signature(part):
    fields = (
        "broker_order",
        "broker_id",
        "isin",
        "type",
        "currency",
        "trade_date",
        "execution_time",
        "value_date",
        "quantity",
        "total",
        "payload",
        "errors",
        "missing",
        "excluded",
    )
    data = {k: part.get(k) for k in fields}
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def split_maps(sources):
    result = {}
    for source in sources:
        for ref, variants in source.get("execution_splits", {}).items():
            target = result.setdefault(ref, {})
            for signature, identifier in variants.items():
                if signature in target and target[signature] != identifier:
                    raise ValueError(
                        "Le decisioni sulle tranche non concordano: confronta nuovamente i PDF."
                    )
                target[signature] = identifier
    return result


def part_key(part, splits):
    if part.get("execution_occurrence_id"):
        return "occurrence:" + part["execution_occurrence_id"]
    ref = part.get("broker_id")
    if ref not in splits:
        return ref
    identifier = splits[ref].get(execution_signature(part))
    if not identifier:
        raise ValueError(
            "Questo riferimento comprende più tranche: confronta la nuova contabile e conferma se va sommata."
        )
    return f"{ref}:{identifier}"


def aggregate_as_parts(sources, selected):
    """Explicitly authorize two distinct PDF variants as additive fills."""
    a, b = selected
    key = order_key(a)
    if (
        not key
        or key != order_key(b)
        or not a.get("broker_id")
        or a["broker_id"] != b.get("broker_id")
        or execution_signature(a) == execution_signature(b)
    ):
        raise ValueError(
            "Scegli due contabili diverse dello stesso ordine e riferimento eseguito."
        )
    if any(p.get("errors") or p.get("excluded") or p.get("missing") for p in selected):
        raise ValueError("Completa i dati delle contabili prima di sommare le tranche.")
    if any(order_key(s) != key for s in sources):
        raise ValueError(
            "Le contabili devono riferirsi allo stesso titolo, operazione, valuta e giornata."
        )
    splits = split_maps(sources)
    variants = splits.setdefault(a["broker_id"], {})
    if all(execution_signature(p) in variants for p in selected):
        raise ValueError("Queste tranche sono già comprese nell’ordine.")
    for part in selected:
        signature = execution_signature(part)
        variants.setdefault(signature, signature)
    inputs = deepcopy([*sources, *selected])
    for source in inputs:
        source["execution_splits"] = deepcopy(splits)
        # A choice between copies is replaced by explicit acceptance of both.
        source.get("execution_choices", {}).pop(a["broker_id"], None)
    return aggregate_order(inputs)


def effective_source(row):
    source = deepcopy(row["source"])
    # A reviewed single execution can carry corrections into its order. An
    # aggregate correction cannot be attributed to an individual fill silently.
    if source.get("reconciliation", {}).get("resolved") and not source.get(
        "order_executions"
    ):
        original = deepcopy(source)
        source["payload"].update(
            {k: v for k, v in row["overrides"].items() if k not in ("card_id", "note")}
        )
        source["missing"] = [
            k for k in source.get("missing", []) if source["payload"].get(k) is None
        ]
        for key in ("quantity", "type", "trade_date"):
            if key in source["payload"]:
                source[key] = source["payload"][key]
        ref = source.get("broker_id")
        if ref and execution_signature(original) != execution_signature(source):
            source["manual_fields"] = sorted(
                set(source.get("manual_fields", []))
                | (set(row["overrides"]) - {"card_id", "note"})
            )
            choose_execution(source, source, [original])
    return source


def choose_execution(source, chosen, alternatives):
    """Persist the exact copies reviewed, never blindly trust a future revision."""
    ref = chosen.get("broker_id")
    if not ref:
        return
    splits = source.get("execution_splits", {})
    if chosen.get("execution_occurrence_id"):
        choice_key = part_key(chosen, {})
        alternatives = [
            p
            for p in alternatives
            if not p.get("execution_occurrence_id")
            or p["execution_occurrence_id"] == chosen["execution_occurrence_id"]
        ]
    elif ref in splits:
        # Corrections of an existing tranche retain its identity. An unknown
        # copy cannot silently replace every tranche sharing the broker ref.
        identifier = chosen.get("execution_part_id") or splits[ref].get(
            execution_signature(chosen)
        )
        if not identifier:
            raise ValueError(
                "Seleziona la tranche da correggere oppure conferma che la nuova contabile va sommata."
            )
        if splits[ref].get(execution_signature(chosen), identifier) != identifier:
            raise ValueError(
                "La correzione renderebbe indistinguibili due tranche: verifica le contabili."
            )
        alternatives = [
            p
            for p in alternatives
            if splits[ref].get(execution_signature(p)) == identifier
        ]
        splits[ref][execution_signature(chosen)] = identifier
        chosen = {**chosen, "execution_part_id": identifier}
        choice_key = f"{ref}:{identifier}"
    else:
        choice_key = ref
    clean = deepcopy(chosen)
    for field in (
        "execution_choices",
        "reconciliation",
        "order_error",
        "diagnostic_reference",
        "execution_splits",
    ):
        clean.pop(field, None)
    choices = source.setdefault("execution_choices", {})
    previous = choices.get(choice_key, {})
    signatures = set(previous.get("alternatives", []))
    signatures.update(
        execution_signature(p)
        for p in [*alternatives, clean]
        if p.get("broker_id") == ref
    )
    choices[choice_key] = {"source": clean, "alternatives": sorted(signatures)}


def _merged_choices(sources):
    """Le scelte fra copie discordanti dello stesso eseguito, unite fra le fonti.

    Una decisione successiva comprende ogni copia gia' esaminata; due decisioni che
    non si contengono l'una nell'altra non concordano.
    """
    choices = {}
    for source in sources:
        for ref, choice in source.get("execution_choices", {}).items():
            if ref in choices and execution_signature(
                choices[ref]["source"]
            ) != execution_signature(choice["source"]):
                if not set(choices[ref]["alternatives"]) <= set(choice["alternatives"]):
                    if set(choice["alternatives"]) <= set(choices[ref]["alternatives"]):
                        continue
                    raise ValueError(
                        "Le decisioni sullo stesso eseguito non concordano: confronta nuovamente i documenti."
                    )
            choices[ref] = deepcopy(choice)
    return choices


def _is_confirmed_copy(part, source, occurrences, choices):
    """Una tranche senza occorrenza di un eseguito gia' confermato: si salta se e' una
    copia nota, altrimenti l'ordine va riaggregato esplicitamente."""
    ref = part.get("broker_id")
    if part.get("execution_occurrence_id") or not any(
        p.get("broker_id") == ref for p in occurrences
    ):
        return False
    known = {execution_signature(p) for p in occurrences if p.get("broker_id") == ref}
    for p in occurrences:
        if p.get("broker_id") == ref:
            known.update(choices.get(part_key(p, {}), {}).get("alternatives", []))
    if not source.get("explicit_new_part") and execution_signature(part) in known:
        return True
    raise ValueError(
        "Questo ordine contiene tranche confermate: seleziona le nuove contabili e premi Aggrega selezionate."
    )


def _checked_part(part, key, ref):
    """L'eseguito, se appartiene all'ordine ed e' completo."""
    if not key or order_key(part) != key or not str(ref or "").strip(" -—"):
        raise ValueError("Riferimento d’ordine o eseguito assente o incompatibile.")
    if part.get("errors") or part.get("excluded") or part.get("missing"):
        reason = (
            "; ".join(part.get("errors", []))
            or part.get("excluded")
            or "Completa: " + ", ".join(part.get("missing", []))
        )
        raise ValueError(f"Eseguito {ref}: {reason}")


def _order_parts(sources, key, splits, choices):
    """Gli eseguiti dell'ordine, ciascuno una volta, nell'ordine di esecuzione."""
    occurrences = [
        p for s in sources for p in executions(s) if p.get("execution_occurrence_id")
    ]
    parts = {}
    for source in sources:
        for part in executions(source):
            if _is_confirmed_copy(part, source, occurrences, choices):
                continue
            ref = part.get("broker_id")
            identifier = part_key(part, splits)
            choice = choices.get(identifier)
            if choice and execution_signature(part) in choice["alternatives"]:
                part = choice["source"]
            _checked_part(part, key, ref)
            if identifier in parts and differences(parts[identifier], part):
                raise ValueError(
                    "Lo stesso riferimento eseguito compare con valori diversi: verifica i PDF prima di aggregare l’ordine."
                )
            part = deepcopy(part)
            if part.get("execution_occurrence_id"):
                part["execution_part_id"] = part["execution_occurrence_id"]
            elif ref in splits:
                part["execution_part_id"] = splits[ref][execution_signature(part)]
            part.pop("execution_splits", None)
            parts[identifier] = part
    ordered = sorted(
        parts.values(), key=lambda p: (p.get("execution_time") or "", p["broker_id"])
    )
    if any(Decimal(str(p["payload"].get("quantity") or 0)) <= 0 for p in ordered):
        raise ValueError("Le quantità degli eseguiti devono essere positive.")
    return ordered


def _summed(result, ordered):
    """Quantita', prezzo medio ponderato, costi e totali dell'ordine di piu' eseguiti."""

    def total(field, *, payload=True):
        return sum(
            (Decimal(str((p["payload"] if payload else p)[field])) for p in ordered),
            Decimal(0),
        )

    quantity = total("quantity")
    price = (
        sum(
            (
                Decimal(str(p["payload"]["quantity"]))
                * Decimal(str(p["payload"]["price"]))
                for p in ordered
            ),
            Decimal(0),
        )
        / quantity
    )
    result["payload"].update(quantity=float(quantity), price=float(price))
    for field in ("fees", "tax", "accrued_interest"):
        result["payload"][field] = float(total(field))
    result.update(
        quantity=float(quantity),
        total=float(total("total", payload=False)),
        broker_id=None,
    )
    result["order_executions"] = deepcopy(ordered)
    result["manual_fields"] = sorted(
        {field for part in ordered for field in part.get("manual_fields", [])}
    )
    # The per-document values (including differing settlement dates) remain in
    # the constituents; do not label one execution's details as aggregate data.
    result["details"] = {}
    if len({p.get("value_date") for p in ordered}) > 1:
        result["value_date"] = None
    return result


def aggregate_order(sources):
    """Count each execution once; contradictory copies cannot be added together."""
    key = order_key(sources[0])
    splits = split_maps(sources)
    choices = _merged_choices(sources)
    ordered = _order_parts(sources, key, splits, choices)
    result = deepcopy(ordered[0])
    for field in (
        "reconciliation",
        "order_error",
        "execution_part_id",
        "execution_occurrence_id",
        "occurrence_origin",
        "explicit_new_part",
    ):
        result.pop(field, None)
    if splits:
        result["execution_splits"] = splits
    if choices:
        result["execution_choices"] = choices
    if len(ordered) == 1:
        return result
    return _summed(result, ordered)
