"""Recupero fedele dei movimenti manuali e atomico dei giroconti."""

import json

from pydantic import ValidationError

from app.db.accounts import get_account, require_account
from app.db.history import ActionDraft
from app.db.history_movements import (
    movement_snapshot,
    restore_movements,
    transfer_snapshot,
)
from app.schemas.accounts import MovementCreateRequest
from app.services.categories import TRANSFER_CATEGORY
from app.services.errors import ConflictError
from app.services.history import Direction, action_images
from app.services.transaction_history import comparable_snapshot


def account_dependencies(user_id: str, account_ids: list[str]) -> dict:
    result = {}
    for account_id in sorted(account_ids):
        account = require_account(account_id, user_id=user_id)
        result[account_id] = {
            key: account[key] for key in ("id", "user_id", "currency")
        }
    return result


def validate_movements(
    rows: list[dict], *, transfer: bool, same_currency: bool = True
) -> None:
    """Valida senza normalizzare di nuovo i valori da ripristinare.

    Un giroconto fra conti nella stessa valuta sposta lo stesso importo; fra
    valute diverse (un cambio) esce un importo ed entra il suo controvalore.
    """
    valid = bool(rows) and all(not row["transaction_id"] for row in rows)
    try:
        for row in rows:
            MovementCreateRequest.model_validate(row)
    except ValidationError:
        valid = False
    if transfer:
        valid = valid and (
            len(rows) == 2
            and rows[0]["id"] != rows[1]["id"]
            and rows[0]["account_id"] != rows[1]["account_id"]
            and bool(rows[0]["transfer_group"])
            and rows[0]["transfer_group"] == rows[1]["transfer_group"]
            and (
                rows[0]["amount"] == -rows[1]["amount"]
                if same_currency
                else rows[0]["amount"] * rows[1]["amount"] < 0
            )
            and rows[0]["movement_date"] == rows[1]["movement_date"]
            and all(
                row["tax"] == 0 and row["category"] == TRANSFER_CATEGORY for row in rows
            )
        )
    else:
        valid = valid and len(rows) == 1 and not rows[0]["transfer_group"]
    if not valid:
        raise ConflictError(
            "I movimenti conservati non sono compatibili.",
            code="history_state_conflict",
        )


def movement_action(
    user_id: str, kind: str, operation: str, before, after
) -> ActionDraft:
    rows = after or before
    account_ids = sorted({row["account_id"] for row in rows})
    deps = account_dependencies(user_id, account_ids)
    names = [
        get_account(account_id, user_id=user_id)["name"] for account_id in account_ids
    ]
    verb = {"insert": "Inserimento", "update": "Modifica", "delete": "Cancellazione"}[
        operation
    ]
    subject = "giroconto" if kind == "transfer" else "movimento"
    return ActionDraft(
        kind=kind,
        operation=operation,
        label=f"{verb} {subject} · {' / '.join(names)}",
        before=before,
        after=after,
        dependencies=deps,
        resources={"account_ids": account_ids},
    )


class MovementHistoryHandler:
    transfer = False

    images = staticmethod(action_images)

    def check(self, user_id: str, action: dict, direction: Direction) -> None:
        expected, target = self.images(action, direction)
        reference = expected or target
        stored = json.loads(action["dependencies_json"])
        deps = account_dependencies(user_id, list(stored))
        if deps != stored:
            raise ConflictError(
                "La valuta dei conti è cambiata.", code="history_dependency_conflict"
            )
        same_currency = len({row["currency"] for row in deps.values()}) == 1
        for rows in (expected, target):
            if rows is not None:
                validate_movements(
                    rows, transfer=self.transfer, same_currency=same_currency
                )
                if {row["account_id"] for row in rows} != set(stored):
                    raise ConflictError(
                        "I conti dei movimenti sono cambiati.",
                        code="history_state_conflict",
                    )
        current = (
            transfer_snapshot(reference[0]["transfer_group"])
            if self.transfer
            else movement_snapshot(reference[0]["id"])
        )
        if comparable_snapshot(current) != comparable_snapshot(expected):
            raise ConflictError(
                "Il movimento o la coppia di giroconto sono cambiati.",
                code="history_state_conflict",
            )
        expected_by_id = {row["id"]: row for row in expected or []}
        for row in target or []:
            # Un ID occupato fuori dalla coppia non deve essere sovrascritto.
            actual = movement_snapshot(row["id"])
            expected_row = expected_by_id.get(row["id"])
            if comparable_snapshot(actual) != comparable_snapshot(
                [expected_row] if expected_row else None
            ):
                raise ConflictError(
                    "L'identità del movimento non è disponibile.",
                    code="history_state_conflict",
                )
        if (
            expected
            and target
            and {
                (row["id"], row["account_id"], row["transfer_group"])
                for row in expected
            }
            != {(row["id"], row["account_id"], row["transfer_group"]) for row in target}
        ):
            raise ConflictError(
                "Le identità conservate non sono compatibili.",
                code="history_state_conflict",
            )

    def apply(self, user_id: str, action: dict, direction: Direction) -> None:
        expected, target = self.images(action, direction)
        restore_movements(expected, target)


class TransferHistoryHandler(MovementHistoryHandler):
    transfer = True
