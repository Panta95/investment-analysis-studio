"""Gestore dedicato delle operazioni: nessuna ricreazione tramite API ordinarie."""

import json

from app.db.accounts import require_account
from app.db.history import ActionDraft
from app.db.history_transactions import (
    TRANSACTION_DEFAULTS,
    movement_identity_available,
    restore_transaction,
    transaction_snapshot,
)
from app.db.instrument_cards import (
    economic_identity,
    get_instrument_card,
    require_instrument_card,
)
from app.db.portfolios import get_portfolio, require_portfolio
from app.db.transactions import list_transactions
from app.services.errors import ConflictError, ServiceError
from app.services.history import Direction, action_images
from app.services.settlement import expected_movement


def comparable_snapshot(snapshot):
    """Esclude solo updated_at, conservando ID, ordine e valori economici."""
    if isinstance(snapshot, dict):
        if (
            "portfolio_id" in snapshot
            and "trade_date" in snapshot
            and "tax" in snapshot
        ):
            snapshot = {**TRANSACTION_DEFAULTS, **snapshot}
        return {
            key: comparable_snapshot(value)
            for key, value in snapshot.items()
            if key != "updated_at"
        }
    if isinstance(snapshot, list):
        return [comparable_snapshot(value) for value in snapshot]
    return snapshot


def dependencies(user_id: str, portfolio_id: str, card_ids: list[str]) -> dict:
    portfolio = require_portfolio(portfolio_id, user_id=user_id)
    account = None
    if portfolio["account_id"]:
        row = require_account(portfolio["account_id"], user_id=user_id)
        account = {key: row[key] for key in ("id", "user_id", "currency")}
    cards = {}
    for card_id in card_ids:
        card = require_instrument_card(card_id)
        cards[card_id] = economic_identity(card)
    return {
        "portfolio": {
            key: portfolio[key] for key in ("id", "user_id", "kind", "account_id")
        },
        "account": account,
        "cards": cards,
    }


def transaction_action(
    user_id: str, portfolio: dict, operation: str, before, after
) -> ActionDraft:
    images = [image for image in (before, after) if image is not None]
    card_ids = sorted({image["transaction"]["card_id"] for image in images})
    deps = dependencies(user_id, portfolio["id"], card_ids)
    label = {"insert": "Inserimento", "update": "Modifica", "delete": "Cancellazione"}[
        operation
    ]
    kind = (after or before)["transaction"]["type"]
    description = {
        "buy": "acquisto",
        "sell": "vendita",
        "redemption": "rimborso",
        "dividend": "dividendo/cedola",
        "split": "split",
        "transfer_in": "trasferimento in ingresso",
    }[kind]
    return ActionDraft(
        kind="transaction",
        operation=operation,
        label=f"{label} {description} · {portfolio['name']}",
        before=before,
        after=after,
        dependencies=deps,
        resources={
            "portfolio_ids": [portfolio["id"]],
            "card_ids": card_ids,
            "account_ids": [deps["account"]["id"]] if deps["account"] else [],
        },
    )


class TransactionHistoryHandler:
    images = staticmethod(action_images)

    def check(self, user_id: str, action: dict, direction: Direction) -> None:
        from app.services.position_replay import card_metadata, replay

        expected, target = self.images(action, direction)
        reference = (expected or target)["transaction"]
        stored = json.loads(action["dependencies_json"])
        current_dependencies = dependencies(
            user_id, reference["portfolio_id"], list(stored["cards"])
        )
        if current_dependencies != stored:
            raise ConflictError(
                "Conto, valuta o identità economica dello strumento sono cambiati.",
                code="history_dependency_conflict",
            )
        if current_dependencies["portfolio"]["kind"] != "real":
            raise ConflictError(
                "Il portafoglio non è più reale.", code="history_dependency_conflict"
            )
        if comparable_snapshot(
            transaction_snapshot(reference["id"])
        ) != comparable_snapshot(expected):
            raise ConflictError(
                "L'operazione o il movimento collegato sono cambiati.",
                code="history_state_conflict",
            )
        if target:
            restored = target["transaction"]
            has_movement = bool(stored["portfolio"]["account_id"]) and restored[
                "type"
            ] in {
                "buy",
                "sell",
                "redemption",
                "dividend",
            }
            if (
                restored["id"] != reference["id"]
                or restored["portfolio_id"] != reference["portfolio_id"]
                or restored["card_id"] not in stored["cards"]
                or len(target["movements"]) != int(has_movement)
            ):
                raise ConflictError(
                    "Le identità conservate non sono compatibili.",
                    code="history_state_conflict",
                )
            expected_target = expected_movement(
                stored["portfolio"]["account_id"], {**TRANSACTION_DEFAULTS, **restored}
            )
            for movement in target["movements"]:
                if (
                    movement["transaction_id"] != reference["id"]
                    or (movement["account_id"], movement["amount"]) != expected_target
                    or movement["movement_date"] != restored["trade_date"]
                    or movement["transfer_group"] is not None
                    or not movement_identity_available(movement["id"], reference["id"])
                ):
                    raise ConflictError(
                        "Il collegamento del movimento non è compatibile.",
                        code="history_state_conflict",
                    )
        candidate = [
            row
            for row in list_transactions(reference["portfolio_id"])
            if row["id"] != reference["id"]
        ]
        if target:
            row = target["transaction"]
            candidate.append(
                {**row, **card_metadata(get_instrument_card(row["card_id"]))}
            )
        # Anche a parita' di timestamp deve valere lo stesso ordine della SELECT.
        candidate.sort(
            key=lambda row: (row["trade_date"], row["created_at"], row["id"])
        )
        try:
            replay(candidate)
        except ServiceError as error:
            raise ConflictError(str(error), code="history_state_conflict") from error

    def apply(self, user_id: str, action: dict, direction: Direction) -> None:
        from app.services.real_portfolios import RealPortfolioService

        expected, target = self.images(action, direction)
        reference = (expected or target)["transaction"]
        restore_transaction(reference["id"], target)
        portfolio = get_portfolio(reference["portfolio_id"], user_id=user_id)
        RealPortfolioService().rebuild_positions(user_id, portfolio)
        # Non chiamare _sync_movement: descrizioni, importi e ID sono quelli salvati.
