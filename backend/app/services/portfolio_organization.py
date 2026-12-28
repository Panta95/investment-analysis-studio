import json

from app.db import equivalents as equivalents_db
from app.db.connection import get_connection, transaction
from app.schemas.portfolio_organization import (
    OrganizationUpdate,
    OrganizationValues,
    PortfolioOrganization,
)
from app.services.equivalents import load_refs
from app.services.errors import ConflictError, NotFoundError, ServiceError

#: Gli strumenti di un portafoglio: posizioni, operazioni e quelli gia' classificati.
_PORTFOLIO_CARDS = (
    "SELECT card_id FROM portfolio_positions WHERE portfolio_id = :id "
    "UNION SELECT card_id FROM portfolio_transactions WHERE portfolio_id = :id "
    "UNION SELECT card_id FROM portfolio_categories WHERE portfolio_id = :id"
)


def get_organization(user_id: str, portfolio_id: str) -> PortfolioOrganization:
    with get_connection() as connection:
        if not connection.in_transaction:
            connection.execute("BEGIN")
        portfolio = connection.execute(
            "SELECT id, kind FROM portfolios WHERE id = ? AND user_id = ?",
            (portfolio_id, user_id),
        ).fetchone()
        if portfolio is None:
            raise NotFoundError("Portafoglio non trovato.")
        row = connection.execute(
            "SELECT * FROM portfolio_organization WHERE portfolio_id = ?",
            (portfolio_id,),
        ).fetchone()
        assignments = connection.execute(
            "SELECT card_id, category_id FROM portfolio_categories WHERE portfolio_id = ?",
            (portfolio_id,),
        ).fetchall()
        defaults = connection.execute(
            f"SELECT id, default_category FROM instrument_cards WHERE id IN ({_PORTFOLIO_CARDS}) "
            "AND default_category IS NOT NULL",
            {"id": portfolio_id},
        ).fetchall()
        chosen = {item["card_id"]: item["category_id"] for item in assignments}
        values = json.loads(row["preferences_json"]) if row else {}
        # I gruppi di equivalenti servono a pianificare cio' che si possiede: un
        # portafoglio modello resta per strumento.
        refs = load_refs(user_id) if portfolio["kind"] == "real" else []
        explicit = equivalents_db.portfolio_categories(connection, portfolio_id)
        members = [card_id for ref in refs for card_id in ref.card_ids]
        member_defaults = {
            item["id"]: item["default_category"]
            for item in connection.execute(
                "SELECT id, default_category FROM instrument_cards WHERE id IN "
                f"({','.join('?' for _ in members)}) AND default_category IS NOT NULL",
                members,
            )
        }
        resolved, conflicts = resolve_group_categories(
            refs, explicit, {**member_defaults, **chosen}
        )
        return PortfolioOrganization(
            portfolio_id=portfolio_id,
            revision=row["revision"] if row else 0,
            assignments=chosen,
            group_assignments=explicit,
            default_assignments={
                item["id"]: item["default_category"]
                for item in defaults
                if item["id"] not in chosen
            },
            equivalents=refs,
            group_categories=resolved,
            group_conflicts=conflicts,
            **values,
        )


def resolve_group_categories(refs, explicit, categories):
    """La categoria di ogni gruppo: la scelta, se no quella comune dei membri.

    'categories' e' la categoria di ogni scheda: quella del portafoglio, se no la
    predefinita. I membri senza categoria non contano; due categorie diverse senza
    una scelta lasciano il gruppo da classificare, e il conflitto si dichiara.
    """
    resolved, conflicts = {}, {}
    for ref in refs:
        if ref.id in explicit:
            resolved[ref.id] = explicit[ref.id]
            continue
        found = sorted({categories[c] for c in ref.card_ids if c in categories})
        resolved[ref.id] = found[0] if len(found) == 1 else None
        if len(found) > 1:
            conflicts[ref.id] = found
    return resolved, conflicts


def update_organization(
    user_id: str, portfolio_id: str, payload: OrganizationUpdate
) -> PortfolioOrganization:
    with transaction() as connection:
        current = get_organization(user_id, portfolio_id)
        if current.revision != payload.expected_revision:
            raise ConflictError(
                "Le categorie sono cambiate in un'altra scheda. Ricarica i dati salvati prima di riprovare.",
                code="organization_revision",
            )
        allowed = {
            row[0] for row in connection.execute(_PORTFOLIO_CARDS, {"id": portfolio_id})
        }
        if not set(payload.assignments) <= allowed:
            raise ServiceError(
                "Puoi classificare soltanto strumenti già salvati nel portafoglio."
            )
        if not set(payload.group_assignments) <= {r.id for r in current.equivalents}:
            raise ServiceError("Gruppo di strumenti equivalenti non trovato.")
        values = OrganizationValues(
            **{
                **OrganizationValues(**current.model_dump()).model_dump(),
                **payload.model_dump(exclude_unset=True, exclude={"expected_revision"}),
            }
        ).model_dump()
        if values == OrganizationValues(**current.model_dump()).model_dump():
            return current
        assignments = values.pop("assignments")
        equivalents_db.replace_portfolio_categories(
            connection, portfolio_id, values.pop("group_assignments")
        )
        connection.execute(
            "INSERT INTO portfolio_organization (portfolio_id, revision, preferences_json) "
            "VALUES (?, ?, ?) ON CONFLICT(portfolio_id) DO UPDATE SET "
            "revision = excluded.revision, preferences_json = excluded.preferences_json",
            (portfolio_id, current.revision + 1, json.dumps(values)),
        )
        connection.execute(
            "DELETE FROM portfolio_categories WHERE portfolio_id = ?", (portfolio_id,)
        )
        connection.executemany(
            "INSERT INTO portfolio_categories (portfolio_id, card_id, category_id) VALUES (?, ?, ?)",
            [
                (portfolio_id, card_id, category)
                for card_id, category in assignments.items()
            ],
        )
        return get_organization(user_id, portfolio_id)
