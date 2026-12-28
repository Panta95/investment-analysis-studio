"""Gruppi di strumenti equivalenti: elenco, salvataggio e coerenza con i target.

Un gruppo e' dell'utente e vale ovunque: nei portafogli reali, nei target, nel
Piano. Per questo un salvataggio controlla anche i target esistenti, che non
devono trovarsi a contare due volte la stessa posizione.
"""

from __future__ import annotations

import json
from collections import Counter
from uuid import uuid4

from app.core.application_warnings import diagnostic_warning
from app.db import equivalents as db
from app.db.connection import get_connection, transaction
from app.db.instrument_cards import get_instrument_card
from app.db.timestamps import utc_now_iso
from app.schemas.equivalents import (
    GROUP_PREFIX,
    EquivalentGroup,
    EquivalentGroupUpdate,
    EquivalentGroupValues,
    EquivalentMember,
    EquivalentRef,
    LinkedTarget,
    MemberHolding,
    is_group_id,
)
from app.schemas.target_models import PLACEHOLDER_IDS
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.exposure import effective_allocation


def _members(connection, user_id) -> dict[str, list[EquivalentMember]]:
    members: dict[str, list[EquivalentMember]] = {}
    for row in db.member_rows(connection, user_id):
        members.setdefault(str(row["group_id"]), []).append(
            EquivalentMember(
                card_id=row["card_id"],
                name=row["name"],
                isin=row["isin"],
                instrument_type=row["instrument_type"],
                currency=row["currency"],
            )
        )
    return members


def load_refs(user_id: str) -> list[EquivalentRef]:
    """I gruppi dell'utente nella forma che serve ai calcoli."""
    with get_connection() as connection:
        members = _members(connection, user_id)
        return [
            EquivalentRef(
                id=row["id"],
                name=row["name"],
                card_ids=[m.card_id for m in members.get(row["id"], [])],
            )
            for row in db.group_rows(connection, user_id)
        ]


def member_map(refs: list[EquivalentRef]) -> dict[str, EquivalentRef]:
    """Da ogni scheda membro al suo gruppo."""
    return {card_id: ref for ref in refs for card_id in ref.card_ids}


def _holdings(user_id: str, card_ids: set[str]) -> dict[str, list[MemberHolding]]:
    """Per ogni scheda, i portafogli reali che la contengono oggi e quante quote.

    Le quantita' vengono dal replay delle operazioni, come nelle posizioni.
    """
    from app.db.portfolios import list_portfolios
    from app.db.transactions import list_transactions_for_card
    from app.services.position_replay import replay

    result: dict[str, list[MemberHolding]] = {}
    real = {str(p["id"]): str(p["name"]) for p in list_portfolios(user_id, "real")}
    for card_id in sorted(card_ids):
        by_portfolio: dict[str, list[dict]] = {}
        for row in list_transactions_for_card(card_id, user_id):
            if str(row.get("portfolio_id")) in real:
                by_portfolio.setdefault(str(row["portfolio_id"]), []).append(row)
        for portfolio_id, rows in by_portfolio.items():
            try:
                state = replay(rows).states.get(card_id)
            except ServiceError:
                # Un registro incoerente non nasconde i gruppi: lo dice la sua pagina.
                continue
            quantity = float((state or {}).get("quantity") or 0)
            if quantity > 1e-9:
                result.setdefault(card_id, []).append(
                    MemberHolding(
                        portfolio_id=portfolio_id,
                        portfolio_name=real[portfolio_id],
                        quantity=round(quantity, 6),
                    )
                )
    return result


def _target_items(row) -> list[str]:
    """Le voci di un target, ripetute quante volte compaiono."""
    items = []
    for category in json.loads(row["categories_json"]):
        items.extend(i["card_id"] for i in category.get("instruments", []))
    items.extend(i["card_id"] for i in json.loads(row["leveraged_json"]))
    return items


def _placement(row, ids: set[str]):
    """La prima voce del target che nomina il gruppo o un suo membro."""
    for category in json.loads(row["categories_json"]):
        for item in category.get("instruments", []):
            if item["card_id"] in ids:
                return category["category_id"], item.get("weight_pct"), item["card_id"]
    for item in json.loads(row["leveraged_json"]):
        if item["card_id"] in ids:
            return "leveraged", item.get("weight_pct"), item["card_id"]
    return None


def _linked_targets(connection, user_id, ref: EquivalentRef) -> list[LinkedTarget]:
    ids = {ref.id, *ref.card_ids}
    linked = []
    for row in db.target_rows(connection, user_id):
        placement = _placement(row, ids)
        if placement is None:
            continue
        category, weight, card_id = placement
        linked.append(
            LinkedTarget(
                id=row["id"],
                name=row["name"],
                category_id=category,
                weight_pct=weight,
                via_card_id=None if card_id == ref.id else card_id,
            )
        )
    return linked


def _group(connection, user_id, row, members) -> EquivalentGroup:
    group_members = members.get(row["id"], [])
    ref = EquivalentRef(
        id=row["id"], name=row["name"], card_ids=[m.card_id for m in group_members]
    )
    return EquivalentGroup(
        id=row["id"],
        name=row["name"],
        revision=row["revision"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        members=group_members,
        targets=_linked_targets(connection, user_id, ref),
    )


def _members_with_holdings(connection, user_id):
    members = _members(connection, user_id)
    held = _holdings(user_id, {m.card_id for group in members.values() for m in group})
    for group in members.values():
        for member in group:
            member.holdings = held.get(member.card_id, [])
    return members


def list_groups(user_id: str) -> list[EquivalentGroup]:
    with get_connection() as connection:
        members = _members_with_holdings(connection, user_id)
        return [
            _group(connection, user_id, row, members)
            for row in db.group_rows(connection, user_id)
        ]


def get_group(user_id: str, group_id: str) -> EquivalentGroup:
    with get_connection() as connection:
        row = db.group_row(connection, user_id, group_id)
        if row is None:
            raise NotFoundError("Gruppo di strumenti equivalenti non trovato.")
        return _group(
            connection, user_id, row, _members_with_holdings(connection, user_id)
        )


def _check_members(card_ids: list[str]) -> None:
    for card_id in card_ids:
        if not is_card_reference(card_id):
            raise ServiceError("Un gruppo contiene solo strumenti del catalogo.")
        card = get_instrument_card(card_id)
        if card is None or card.get("instrument_type") == "index":
            raise ServiceError(
                "Scegli strumenti presenti nel catalogo, esclusi gli indici."
            )
        allocation = effective_allocation(card_id)
        if allocation is not None and allocation.leveraged:
            raise ServiceError(
                f"{card.get('name') or card_id} è a leva: la leva cambia "
                "l'esposizione, quindi non è equivalente a un altro strumento."
            )


def duplicates(items: list[str], refs: list[EquivalentRef]) -> list[EquivalentRef]:
    """I gruppi che una lista di voci di un target conterebbe piu' di una volta."""
    groups = {ref.id: ref for ref in refs}
    owner = member_map(refs)
    counts = Counter(
        owner[item].id if item in owner else item
        for item in items
        if item in owner or item in groups
    )
    return [groups[group_id] for group_id, n in counts.items() if n > 1]


def check_target(items: list[str], refs: list[EquivalentRef]) -> None:
    """Un target nomina ogni gruppo una volta sola: il gruppo, o uno dei membri."""
    known = {ref.id for ref in refs}
    for item in items:
        if is_group_id(item) and item not in known:
            raise ServiceError("Gruppo di strumenti equivalenti non trovato.")
    for ref in duplicates(items, refs):
        named = [i for i in items if i == ref.id or i in ref.card_ids]
        raise ServiceError(
            f"Il target nomina {len(named)} volte il gruppo «{ref.name}»: gli "
            "strumenti equivalenti contano come una posizione sola. Tienine una voce, "
            "oppure usa il gruppo."
        )


def save_group(
    user_id: str,
    payload: EquivalentGroupValues,
    group_id: str | None = None,
) -> EquivalentGroup:
    with transaction() as connection:
        current = None
        if group_id is not None:
            current = db.group_row(connection, user_id, group_id)
            if current is None:
                raise NotFoundError("Gruppo di strumenti equivalenti non trovato.")
            if (
                not isinstance(payload, EquivalentGroupUpdate)
                or payload.expected_revision != current["revision"]
            ):
                raise ConflictError(
                    "Il gruppo è cambiato in un’altra scheda. Ricarica i valori salvati.",
                    code="equivalent_revision",
                )
        if db.name_taken(connection, user_id, payload.name, group_id):
            raise ServiceError(f"Esiste già un gruppo chiamato «{payload.name}».")
        _check_members(payload.card_ids)

        refs = load_refs(user_id)
        before = next((r for r in refs if r.id == group_id), None)
        owner = member_map([r for r in refs if r.id != group_id])
        for card_id in payload.card_ids:
            if card_id in owner:
                name = get_instrument_card(card_id).get("name") or card_id
                raise ServiceError(
                    f"{name} è già nel gruppo «{owner[card_id].name}»: uno strumento "
                    "sta in un gruppo solo."
                )

        new_id = group_id or f"{GROUP_PREFIX}{uuid4()}"
        proposed = [r for r in refs if r.id != group_id] + [
            EquivalentRef(id=new_id, name=payload.name, card_ids=payload.card_ids)
        ]
        targets = db.target_rows(connection, user_id)
        conflicts = [
            row["name"] for row in targets if duplicates(_target_items(row), proposed)
        ]
        if conflicts:
            raise ConflictError(
                "Con questi membri il gruppo comparirebbe due volte nei target: "
                + ", ".join(conflicts)
                + ". Togli prima dal target le voci in più.",
                code="equivalent_target_conflict",
                context={"targets": conflicts},
            )

        now = utc_now_iso()
        if current is None:
            db.insert_group(connection, new_id, user_id, payload.name, now)
        else:
            db.update_group(connection, new_id, payload.name, now)
        db.replace_members(connection, new_id, user_id, payload.card_ids)

        warnings = []
        removed = set(before.card_ids if before else []) - set(payload.card_ids)
        for row in targets:
            cited = removed & set(_target_items(row))
            for card_id in sorted(cited):
                name = (get_instrument_card(card_id) or {}).get("name") or card_id
                warnings.append(
                    diagnostic_warning(
                        "equivalents.membro_tolto_nominato_da_target",
                        f"{name} non è più nel gruppo: nel target «{row['name']}» "
                        "ora conta da solo.",
                    )
                )
        row = db.group_row(connection, user_id, new_id)
        group = _group(connection, user_id, row, _members(connection, user_id))
        return group.model_copy(update={"warnings": warnings})


def delete_group(user_id: str, group_id: str, expected_revision: int) -> None:
    with transaction() as connection:
        row = db.group_row(connection, user_id, group_id)
        if row is None:
            raise NotFoundError("Gruppo di strumenti equivalenti non trovato.")
        if row["revision"] != expected_revision:
            raise ConflictError(
                "Il gruppo è cambiato. Ricarica prima di eliminarlo.",
                code="equivalent_revision",
            )
        citing = db.targets_citing_group(connection, group_id)
        if citing:
            names = [r["name"] for r in citing]
            raise ConflictError(
                "Il gruppo è usato dai target: "
                + ", ".join(names)
                + ". Sostituiscilo lì con uno strumento prima di eliminarlo.",
                code="equivalent_in_target",
                context={"targets": names},
            )
        db.delete_group(connection, group_id)


def is_card_reference(value: str) -> bool:
    """Una voce che e' una scheda del catalogo: ne' segnaposto ne' gruppo."""
    return value not in PLACEHOLDER_IDS and not is_group_id(value)
