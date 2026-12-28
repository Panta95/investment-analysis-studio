"""Conservative matching of broker sources; no database writes."""

from decimal import Decimal


def close(a, b, tolerance="0.01"):
    if a is None or b is None:
        return False
    return abs(Decimal(str(a)) - Decimal(str(b))) <= Decimal(tolerance)


def execution_refs(source):
    parts = source.get("order_executions") or [source]
    return {p["broker_id"] for p in parts if p.get("broker_id")}


def same_instrument(a, b):
    """Lo stesso strumento: la denominazione del broker quando entrambe le fonti
    ne hanno una (Zurich non riporta l'ISIN), altrimenti l'ISIN."""
    if a.get("instrument_key") and b.get("instrument_key"):
        return (a.get("broker"), a["instrument_key"]) == (
            b.get("broker"),
            b["instrument_key"],
        )
    return bool(a.get("isin")) and a.get("isin") == b.get("isin")


def same_identity(a, b):
    if not a.get("type") or not same_instrument(a, b):
        return False
    if any(a.get(k) != b.get(k) for k in ("type", "trade_date")):
        return False
    a_refs, b_refs = execution_refs(a), execution_refs(b)
    if a_refs and b_refs:
        return bool(a_refs & b_refs)
    if not _same_settlement(a, b):
        return False
    # An Excel may describe only one constituent of an aggregated order.
    # Keep it in the comparison workflow instead of offering a second insert.
    if a.get("order_executions") and not b_refs:
        if any(same_identity(part, b) for part in a["order_executions"]):
            return True
    if b.get("order_executions") and not a_refs:
        if any(same_identity(a, part) for part in b["order_executions"]):
            return True
    if a.get("type") != "dividend" or (
        a.get("quantity") is not None and b.get("quantity") is not None
    ):
        return close(a.get("quantity"), b.get("quantity"), "0.00000001")
    return True


def _same_settlement(a, b):
    """Due documenti Zurich della stessa giornata: il controvalore regolato, al
    centesimo in entrambi, separa eseguiti con la stessa quantità."""
    if a.get("broker") == b.get("broker") == "zurich" and a.get("instrument_key"):
        if a.get("total") is not None and b.get("total") is not None:
            return close(a["total"], b["total"])
    return True


def differences(a, b):
    """Compare common economic values, never Excel's all-in unit price."""
    result = []
    for key in ("currency", "value_date", "execution_time"):
        if a.get(key) and b.get(key) and a[key] != b[key]:
            result.append({"field": key, "current": a[key], "incoming": b[key]})
    for key in ("total", "quantity"):
        if (
            a.get(key) is not None
            and b.get(key) is not None
            and not close(a[key], b[key], "0.00000001" if key == "quantity" else "0.01")
        ):
            result.append({"field": key, "current": a[key], "incoming": b[key]})
    # An absent XLSX tax/rateo is unknown, not zero. Unit prices only compare
    # across two PDFs, where they have the same (execution) semantics.
    keys = [
        "fees",
        "tax",
        "accrued_interest",
        "amount",
        "taxable_share",
        "generated_loss",
    ]
    if a.get("source_kind") == b.get("source_kind") == "pdf":
        keys.append("price")
    for key in keys:
        av, bv = a.get("payload", {}).get(key), b.get("payload", {}).get(key)
        if (
            av is not None
            and bv is not None
            and not close(av, bv, "0.00000001" if key == "price" else "0.01")
        ):
            result.append({"field": key, "current": av, "incoming": bv})
    return result


def transaction_differences(payload, transaction):
    result = []
    incoming = payload.get("settlement_currency") or "EUR"
    current = transaction.get("settlement_currency") or "EUR"
    if incoming != current:
        result.append(
            {"field": "settlement_currency", "current": current, "incoming": incoming}
        )
    if (
        payload.get("tax_source") in {"document", "manual"}
        and transaction.get("tax_source") not in {"document", "manual"}
        and payload.get("tax", 0) == 0
        and transaction.get("tax", 0) == 0
    ):
        result.append(
            {
                "field": "tax_source",
                "current": "Imposta non documentata",
                "incoming": "Imposta zero esplicita",
            }
        )
    for key in (
        "quantity",
        "price",
        "amount",
        "fees",
        "tax",
        "accrued_interest",
        "fx_rate",
    ):
        value = payload.get(key)
        previous = transaction.get(key)
        if value is not None and not close(
            value,
            previous,
            "0.00000001" if key in ("quantity", "price", "fx_rate") else "0.01",
        ):
            result.append({"field": key, "current": previous, "incoming": value})
    return result


def combined_origins(a, b):
    result, seen = [], set()
    for origin in a + b:
        key = (origin["document_id"], origin["locator"])
        if key not in seen:
            result.append(origin)
            seen.add(key)
    return result
