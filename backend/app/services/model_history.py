"""Un salvataggio di modello o benchmark, una sola azione recuperabile."""

import json

from pydantic import ValidationError

from app.db.history import ActionDraft
from app.db.history_models import (
    model_snapshot,
    normalize_model_snapshot,
    position_identity_available,
    restore_model,
)
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import get_portfolio
from app.schemas.portfolio import PortfolioCreateRequest
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.history import Direction, action_images
from app.services.transaction_history import comparable_snapshot


def model_dependencies(user_id: str, portfolio_id: str, card_ids: list[str]) -> dict:
    model = get_portfolio(portfolio_id, user_id=user_id)
    if model is None:
        raise NotFoundError("Modello non trovato.")
    if model["kind"] not in {"portfolio", "benchmark"}:
        raise ConflictError(
            "Il portafoglio non è più un modello.", code="history_dependency_conflict"
        )
    for card_id in card_ids:
        if get_instrument_card(card_id) is None:
            raise ConflictError(
                "Uno strumento del modello non esiste più.",
                code="history_dependency_conflict",
            )
    return {
        "model": {key: model[key] for key in ("id", "user_id", "kind", "created_at")},
        "card_ids": sorted(card_ids),
    }


def model_action(
    user_id: str, portfolio_id: str, before: dict, after: dict
) -> ActionDraft:
    card_ids = sorted(
        {row["card_id"] for image in (before, after) for row in image["positions"]}
    )
    deps = model_dependencies(user_id, portfolio_id, card_ids)
    subject = "benchmark" if deps["model"]["kind"] == "benchmark" else "modello"
    return ActionDraft(
        kind="model",
        operation="update",
        label=f"Modifica {subject} · {after['model']['name']}",
        before=before,
        after=after,
        dependencies=deps,
        resources={"portfolio_ids": [portfolio_id], "card_ids": card_ids},
    )


class ModelHistoryHandler:
    @staticmethod
    def images(action: dict, direction: Direction):
        expected, target = action_images(action, direction)
        return normalize_model_snapshot(expected), normalize_model_snapshot(target)

    def check(self, user_id: str, action: dict, direction: Direction) -> None:
        from app.services.portfolios import PortfolioService

        expected, target = self.images(action, direction)
        stored = json.loads(action["dependencies_json"])
        portfolio_id = stored["model"]["id"]
        deps = model_dependencies(user_id, portfolio_id, stored["card_ids"])
        if deps != stored:
            raise ConflictError(
                "Il modello destinatario è cambiato.",
                code="history_dependency_conflict",
            )
        if comparable_snapshot(model_snapshot(portfolio_id)) != comparable_snapshot(
            expected
        ):
            raise ConflictError(
                "Il modello o le sue posizioni sono cambiati.",
                code="history_state_conflict",
            )
        if (
            target["model"]["id"] != portfolio_id
            or target["model"]["created_at"] != stored["model"]["created_at"]
            or any(
                row["portfolio_id"] != portfolio_id
                or row["card_id"] not in stored["card_ids"]
                for row in target["positions"]
            )
            or len({row["id"] for row in target["positions"]})
            != len(target["positions"])
            or any(
                not position_identity_available(row["id"], portfolio_id)
                for row in target["positions"]
            )
        ):
            raise ConflictError(
                "Le identità delle posizioni non sono compatibili.",
                code="history_state_conflict",
            )
        try:
            payload = PortfolioCreateRequest.model_validate(
                {
                    **target["model"],
                    "categories": json.loads(target["model"]["categories_json"]),
                    "kind": stored["model"]["kind"],
                    "positions": target["positions"],
                }
            )
            if not payload.name or (
                payload.kind == "benchmark" and payload.allocation_mode != "weight"
            ):
                raise ServiceError("Il modello conservato non è valido.")
            PortfolioService()._validate_positions(payload.positions)
            from app.services.model_allocation import validate_structure

            validate_structure(payload.model_dump())
        except (ValidationError, ServiceError) as error:
            raise ConflictError(
                "Le posizioni o i campi del modello non sono validi.",
                code="history_state_conflict",
            ) from error

    def apply(self, user_id: str, action: dict, direction: Direction) -> None:
        _, target = self.images(action, direction)
        restore_model(target["model"]["id"], target)
