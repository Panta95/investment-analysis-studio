"""Voci di un target che raccolgono piu' strumenti posseduti in una posizione sola.

Il confronto e i pesi obiettivo vedono la voce come una riga: quali strumenti la
riempiono non cambia quanto se ne deve tenere. Contabilita' e fisco restano per
strumento; il raggruppamento vale solo per misurare e pianificare.

Due voci di questo tipo, in quest'ordine: prima i gruppi di strumenti equivalenti
scelti dall'utente, poi i titoli di stato, che il target non elenca uno per uno.
Un gruppo di sole governative entra nei titoli di stato come uno strumento.
"""

from collections import defaultdict

from app.db.instrument_cards import get_instrument_card
from app.schemas.target_models import (
    GOVT_CATEGORY,
    GOVT_ID,
    GOVT_LABEL,
    PLACEHOLDER_IDS,
)
from app.services.equivalents import member_map


def government_bond(card_id: str) -> bool:
    """Un'obbligazione governativa o sovranazionale, come per l'aliquota agevolata."""
    if card_id in PLACEHOLDER_IDS:
        return False
    card = get_instrument_card(card_id) or {}
    return card.get("instrument_type") == "bond" and card.get("issuer_type") in {
        "government",
        "supranational",
    }


def canonical_model(model, refs):
    """Il target come lo leggono i calcoli: un membro di un gruppo vale il gruppo.

    Un target scritto prima del gruppo nomina uno dei membri: quella voce e' la
    posizione, che ora ha piu' strumenti. Il salvataggio di target e gruppi
    impedisce che un gruppo compaia due volte; se accadesse, i pesi si sommano.
    """
    owner = member_map(refs)
    if model is None or not refs:
        return model
    categories = []
    for category in model.categories:
        merged = {}
        for item in category.instruments:
            key = owner[item.card_id].id if item.card_id in owner else item.card_id
            if key in merged:
                merged[key] = merged[key].model_copy(
                    update={"weight_pct": merged[key].weight_pct + item.weight_pct}
                )
            else:
                merged[key] = item.model_copy(update={"card_id": key})
        categories.append(
            category.model_copy(update={"instruments": list(merged.values())})
        )
    names = dict(model.instrument_names) | {ref.id: ref.name for ref in refs}
    return model.model_copy(
        update={"categories": categories, "instrument_names": names}
    )


def canonical_weights(weights, refs):
    """I pesi di un modello a strumenti con i membri di un gruppo sommati nel gruppo."""
    owner = member_map(refs)
    merged = {}
    for card_id, weight in weights.items():
        key = owner[card_id].id if card_id in owner else card_id
        merged[key] = merged.get(key, 0.0) + weight
    return merged


def pool_equivalents(positions, organization):
    """I membri posseduti di ogni gruppo raccolti in una posizione con l'id del gruppo.

    Restituisce le posizioni e, per ogni gruppo posseduto, il valore di ciascun
    membro. Un valore ignoto rende ignoto quello del gruppo: un peso falsato e'
    peggio di nessun peso.
    """
    refs = organization.equivalents
    if not refs:
        return positions, {}
    owner = member_map(refs)
    members = defaultdict(list)
    rest = []
    for position in positions:
        ref = owner.get(position["card_id"])
        if ref is None:
            rest.append(position)
        else:
            members[ref.id].append(position)
    pooled = []
    for ref in refs:
        held = members.get(ref.id)
        if not held:
            continue
        values = [p["market_value"] for p in held]
        pooled.append(
            {
                "card_id": ref.id,
                "card_name": ref.name,
                "market_value": None if None in values else sum(values),
                "quantity": None,
            }
        )
    return [*rest, *pooled], {
        group_id: {p["card_id"]: p["market_value"] for p in held}
        for group_id, held in members.items()
    }


def pool_government_bonds(positions, organization, model):
    """Le obbligazioni che riempiono la voce Titoli di stato, raccolte in una riga.

    Sono le governative e sovranazionali possedute che il target non elenca, e che
    non stanno in una categoria diversa dall'Obbligazionario. Il target le vede come
    una voce sola: quali titoli comprare lo decide il mercato, non il modello.
    Restituisce posizioni, organizzazione e il valore di ciascun membro.
    """
    instruments = (
        [i for category in model.categories for i in category.instruments]
        if model
        else []
    )
    if not any(i.card_id == GOVT_ID for i in instruments):
        return positions, organization, {}
    listed = {i.card_id for i in instruments} | {i.card_id for i in model.leveraged}
    assignments = organization.assignments
    groups = {ref.id: ref for ref in organization.equivalents}

    def government(card_id):
        # Un gruppo di sole governative riempie la voce come uno strumento solo.
        if card_id in groups:
            return all(government_bond(c) for c in groups[card_id].card_ids)
        return government_bond(card_id)

    members = {
        p["card_id"]: p
        for p in positions
        if p["card_id"] not in listed
        and assignments.get(p["card_id"], GOVT_CATEGORY) == GOVT_CATEGORY
        and government(p["card_id"])
    }
    organization = organization.model_copy(
        update={"assignments": {**assignments, GOVT_ID: GOVT_CATEGORY}}
    )
    if not members:
        return positions, organization, {}
    values = [p["market_value"] for p in members.values()]
    pooled = {
        "card_id": GOVT_ID,
        "card_name": GOVT_LABEL,
        "market_value": None if None in values else sum(values),
        "quantity": None,
    }
    rest = [p for p in positions if p["card_id"] not in members]
    return (
        [*rest, pooled],
        organization,
        {card_id: p["market_value"] for card_id, p in members.items()},
    )
