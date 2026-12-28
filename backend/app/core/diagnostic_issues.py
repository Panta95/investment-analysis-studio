"""Bounded issue projections over the retained journal, including legacy events."""

import hashlib
import json
from datetime import UTC, datetime

from app.core.diagnostic_codes import describe

MAX_GROUPS = 5000
MAX_ATTEMPTS = 50000
HOURS = 24


def hour_slot(stamp, now):
    """Which of the last 24 hours (0 = the oldest, 23 = the current one) holds `stamp`."""
    try:
        moment = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    age = (now - moment).total_seconds()
    if age < 0:
        age = 0
    hours = int(age // 3600)
    return HOURS - 1 - hours if hours < HOURS else None


def severity(event):
    return "ERROR" if event.get("status") == "error" else event.get("level", "INFO")


def issue_code(event):
    return (
        event.get("issue_code")
        or event.get("error_code")
        or (
            "legacy_warning"
            if event.get("event") == "client.warning"
            else event.get("event", "operation_error")
        )
    )


def activity(event):
    return (
        event.get("activity")
        or event.get("target")
        or event.get("operation")
        or event.get("route")
    )


def entity(event):
    return (
        event.get("entity_id")
        or event.get("card_id")
        or event.get("symbol")
        or event.get("identifier")
    )


def identity(event):
    browser = event.get("category") == "browser"
    return [
        issue_code(event),
        activity(event),
        event.get("provider"),
        event.get("entity_type"),
        entity(event),
        *(
            [event.get(k) for k in ("error_type", "identifier", "line", "column")]
            if browser
            else []
        ),
    ]


def group_id(event):
    return hashlib.sha256(
        json.dumps(identity(event), ensure_ascii=True).encode()
    ).hexdigest()[:32]


def attempt_id(event):
    return (
        event.get("operation_id")
        or event.get("related_request_id")
        or event.get("request_id")
        or event["id"]
    )


def matches(
    event,
    *,
    since=None,
    until=None,
    level=None,
    provider=None,
    category=None,
    reference=None,
    **_,
):
    stamp = event.get("timestamp", "")
    return not (
        (since and stamp < since)
        or (until and stamp > until)
        or (level and severity(event) != level)
        or (provider and event.get("provider") != provider)
        or (
            category
            and event.get(
                "category", "providers" if event.get("provider") else "backend"
            )
            != category
        )
        or (
            reference
            and reference
            not in [
                event.get(k)
                for k in ("request_id", "operation_id", "related_request_id")
            ]
        )
    )


def summarize(events, *, before=None, limit=100, group=None, now=None, **filters):
    now = now or datetime.now(UTC)
    groups, successes = {}, {}
    attempt_count = 0
    truncated = False
    for event in events:
        # Successful terminal events are evidence even when filtering for errors.
        if not matches(event, **{**filters, "level": None}):
            continue
        scope = (
            activity(event),
            event.get("entity_type"),
            entity(event),
            event.get("provider"),
        )
        if (
            event.get("status") in {"updated", "unchanged", "ok"}
            and severity(event) != "ERROR"
            and not event.get("errors")
            and scope[0]
            and scope[2]
        ):
            if scope in successes or len(successes) < MAX_GROUPS:
                successes[scope] = max(successes.get(scope, ""), event["timestamp"])
            else:
                truncated = True
        if severity(event) not in {"ERROR", "WARNING"} or not matches(event, **filters):
            continue
        key = group_id(event)
        if group and key != group:
            continue
        if key not in groups:
            if len(groups) >= MAX_GROUPS:
                truncated = True
                continue
            groups[key] = {
                "id": key,
                "code": issue_code(event),
                **describe(issue_code(event)),
                "level": severity(event),
                "category": event.get("category", "backend"),
                "activity": activity(event),
                "provider": event.get("provider"),
                "entity_type": event.get("entity_type"),
                "entity_id": entity(event),
                "card_id": event.get("card_id"),
                "first_seen": event["timestamp"],
                "last_seen": event["timestamp"],
                "event_count": 0,
                "attempts": set(),
                "hours": [0] * HOURS,
                "last_success_at": None,
            }
        item = groups[key]
        item["first_seen"] = min(item["first_seen"], event["timestamp"])
        item["last_seen"] = max(item["last_seen"], event["timestamp"])
        item["event_count"] += 1
        if severity(event) == "ERROR":
            item["level"] = "ERROR"
        attempt = attempt_id(event)
        if attempt not in item["attempts"]:
            if attempt_count < MAX_ATTEMPTS:
                item["attempts"].add(attempt)
                attempt_count += 1
                slot = hour_slot(event["timestamp"], now)
                if slot is not None:
                    item["hours"][slot] += 1
            else:
                truncated = True
    for item in groups.values():
        item["attempt_count"] = len(item.pop("attempts"))
        success = successes.get(
            (item["activity"], item["entity_type"], item["entity_id"], item["provider"])
        )
        if success and success > item["last_seen"]:
            item["last_success_at"] = success
    ordered = sorted(
        groups.values(), key=lambda e: e["last_seen"] + "/" + e["id"], reverse=True
    )
    total = len(ordered)
    overview = overview_of(ordered)
    if before:
        ordered = [e for e in ordered if e["last_seen"] + "/" + e["id"] < before]
    page = ordered[:limit]
    return {
        "issues": page,
        "total": total,
        "summary": overview,
        "truncated": truncated,
        "max_groups": MAX_GROUPS,
        "max_attempts": MAX_ATTEMPTS,
        "next_cursor": page[-1]["last_seen"] + "/" + page[-1]["id"]
        if len(ordered) > limit
        else None,
    }


def overview_of(issues):
    """The band above the problems: counts over every group, not just the page."""
    by_provider = {}
    result = {
        "errors": 0,
        "errors_resolved": 0,
        "warnings": 0,
        "warnings_resolved": 0,
        "attempts": 0,
        "events": 0,
        "top_provider": None,
    }
    for issue in issues:
        kind = "errors" if issue["level"] == "ERROR" else "warnings"
        result[kind] += 1
        if issue["last_success_at"]:
            result[kind + "_resolved"] += 1
        result["attempts"] += issue["attempt_count"]
        result["events"] += issue["event_count"]
        if issue["provider"]:
            by_provider[issue["provider"]] = (
                by_provider.get(issue["provider"], 0) + issue["attempt_count"]
            )
    if by_provider:
        provider = max(sorted(by_provider), key=lambda name: by_provider[name])
        result["top_provider"] = {
            "provider": provider,
            "attempts": by_provider[provider],
        }
    return result
