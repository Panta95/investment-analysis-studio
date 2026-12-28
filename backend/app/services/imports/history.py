"""Ripristino di un intero lotto senza ricalcolare prezzi o rileggere documenti."""

import json

from app.db.broker_imports import get_row
from app.db.connection import get_connection
from app.db.history_transactions import (
    TRANSACTION_DEFAULTS,
    movement_identity_available,
    restore_transaction,
    transaction_snapshot,
)
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import get_portfolio
from app.db.transactions import list_transactions
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.history import action_images
from app.services.position_replay import card_metadata, replay
from app.services.real_portfolios import RealPortfolioService
from app.services.settlement import expected_movement
from app.services.transaction_history import comparable_snapshot, dependencies


class ImportHistoryHandler:
    images = staticmethod(action_images)

    def check(self, user_id, action, direction):
        expected, target = self.images(action, direction)
        stored = json.loads(action["dependencies_json"])
        portfolio_id = stored["portfolio"]["id"]
        if dependencies(user_id, portfolio_id, sorted(stored["cards"])) != stored:
            raise ConflictError(
                "Conto, portafoglio o strumenti dell'importazione sono cambiati.",
                code="history_dependency_conflict",
            )
        for row_id, transaction_id in expected["links"].items():
            try:
                row = get_row(user_id, row_id)
            except NotFoundError:
                # Clearing import workspaces removes their rows, not the financial
                # snapshots. Undo/redo still checks and restores those below.
                continue
            if row["transaction_id"] != transaction_id:
                raise ConflictError(
                    "I collegamenti dell'importazione sono cambiati.",
                    code="history_state_conflict",
                )
        for transaction_id, snapshot in expected["transactions"].items():
            if comparable_snapshot(
                transaction_snapshot(transaction_id)
            ) != comparable_snapshot(snapshot):
                raise ConflictError(
                    "Un'operazione del lotto è stata modificata.",
                    code="history_state_conflict",
                )
        for transaction_id, snapshot in target["transactions"].items():
            if not snapshot:
                continue
            tx = snapshot["transaction"]
            if (
                tx["id"] != transaction_id
                or tx["portfolio_id"] != portfolio_id
                or tx["card_id"] not in stored["cards"]
                or len(snapshot["movements"])
                != int(bool(stored["portfolio"]["account_id"]))
            ):
                raise ConflictError(
                    "Identità dell'importazione non compatibili.",
                    code="history_state_conflict",
                )
            expected_target = expected_movement(
                stored["portfolio"]["account_id"], {**TRANSACTION_DEFAULTS, **tx}
            )
            for movement in snapshot["movements"]:
                if (
                    movement["transaction_id"] != transaction_id
                    or (movement["account_id"], movement["amount"]) != expected_target
                    or movement["movement_date"] != tx["trade_date"]
                    or not movement_identity_available(movement["id"], transaction_id)
                ):
                    raise ConflictError(
                        "Movimento del lotto non compatibile.",
                        code="history_state_conflict",
                    )
        candidate = [
            r
            for r in list_transactions(portfolio_id)
            if r["id"] not in target["transactions"]
        ]
        for snapshot in target["transactions"].values():
            if snapshot:
                tx = snapshot["transaction"]
                candidate.append(
                    {**tx, **card_metadata(get_instrument_card(tx["card_id"]))}
                )
        candidate.sort(key=lambda r: (r["trade_date"], r["created_at"], r["id"]))
        try:
            replay(candidate)
        except ServiceError as exc:
            raise ConflictError(str(exc), code="history_state_conflict") from exc

    def apply(self, user_id, action, direction):
        _, target = self.images(action, direction)
        with get_connection() as c:
            for transaction_id, snapshot in target["transactions"].items():
                restore_transaction(transaction_id, snapshot)
            for row_id, transaction_id in target["links"].items():
                c.execute(
                    "UPDATE import_rows SET transaction_id=?,version=version+1 WHERE id=?",
                    (transaction_id, row_id),
                )
        portfolio_id = json.loads(action["dependencies_json"])["portfolio"]["id"]
        RealPortfolioService().rebuild_positions(
            user_id, get_portfolio(portfolio_id, user_id=user_id)
        )
