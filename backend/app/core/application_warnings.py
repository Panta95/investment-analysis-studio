"""Emit controlled causes while preserving the existing warning string contract."""

from app.core.warning_catalog import WARNING_CATALOG

_MATCHERS = [
    (code, entry["template"].split("{value}"))
    for code, entry in WARNING_CATALOG.items()
    if len(entry["template"].replace("{value}", "")) >= 20
]


def matches_template(message, parts):
    # Linear substring searches, without regex backtracking on provider text.
    if len(parts) == 1:
        return message == parts[0]
    if not message.startswith(parts[0]) or not message.endswith(parts[-1]):
        return False
    cursor = len(parts[0])
    end = len(message) - len(parts[-1])
    for part in parts[1:-1]:
        found = message.find(part, cursor, end)
        if found < 0:
            return False
        cursor = found + len(part)
    return cursor <= end


def warning_entity(value):
    get = (
        value.get if isinstance(value, dict) else lambda key: getattr(value, key, None)
    )
    card_id = get("card_id") or get("id")
    return (
        {"entity_type": "card", "entity_id": card_id, "card_id": card_id}
        if card_id
        else {}
    )


def diagnostic_warning(code: str, message: str, **fields) -> str:
    # Lazy import: schemas and provider validation also use this helper.
    from app.core.diagnostics import (
        collection,
        diagnostic_context,
        diagnostics,
        operation_id,
        provider_context,
        request_id,
    )

    entry = WARNING_CATALOG[code]
    context = diagnostic_context.get() or {}
    fields.setdefault("activity", context.get("activity") or entry["source"])
    state = collection.get()
    if state is not None:
        state.setdefault("warning_codes", set()).add(code)
        state.setdefault("warning_entities", set()).add(
            (code, fields.get("entity_id") or context.get("entity_id"))
        )
        # Same inputs as the journal's own deduplication, checked before the
        # record is built: a warning repeated for every row costs a set lookup.
        key = (
            code,
            request_id.get(),
            operation_id.get(),
            provider_context.get(),
            tuple(
                sorted(
                    (k, repr(v))
                    for k, v in {**context, **fields}.items()
                    if k != "_http_scope"
                )
            ),
        )
        seen = state.setdefault("warning_keys", set())
        if key in seen:
            return message
        if len(seen) < 10000:
            seen.add(key)
    diagnostics.emit(
        "application.warning",
        level=entry["level"],
        category=entry["category"],
        issue_code=code,
        **fields,
    )
    return message


def replay_warnings(messages, **fields):
    """Reclassify cached strings using static templates; never export their text."""
    from app.core.diagnostics import collection, diagnostics

    state = collection.get()
    if state is None:
        return
    for message in messages[:10000]:
        if not isinstance(message, str):
            continue
        code = next(
            (
                code
                for code, pattern in _MATCHERS
                if matches_template(message[:4096], pattern)
            ),
            None,
        )
        if code:
            # Source emission already contains the more precise entity context.
            if (
                (code, fields["entity_id"]) not in state.get("warning_entities", set())
                if fields.get("entity_id")
                else code not in state.get("warning_codes", set())
            ):
                diagnostic_warning(code, message, **fields)
        else:
            diagnostics.emit(
                "application.warning",
                level="WARNING",
                category="data",
                issue_code="unclassified_warning",
                **fields,
            )
