"""Allocation of custom model categories, independent of market data."""

from app.schemas.portfolio_organization import CATEGORIES
from app.services.errors import ServiceError

CATEGORY_LABELS = {category.id: category.label for category in CATEGORIES}


def validate_structure(model: dict) -> None:
    categories = model.get("categories") or []
    positions = model.get("positions") or []
    if model.get("construction_mode", "instruments") != "categories":
        if categories or any(p.get("category_id") for p in positions):
            raise ServiceError(
                "Le categorie sono disponibili nei modelli per categorie."
            )
        if any(p.get("absolute_weight_pct") is not None for p in positions):
            raise ServiceError(
                "Il peso assoluto in categoria e' dei modelli per categorie."
            )
        return
    if model.get("kind") == "real" or model.get("allocation_mode") != "weight":
        raise ServiceError("Il modello per categorie richiede pesi percentuali.")
    nodes = {c["id"]: c for c in categories}
    if len(nodes) != len(categories):
        raise ServiceError("Identificativi delle categorie duplicati.")
    # Le categorie sono quelle del catalogo, a un solo livello: niente nomi
    # liberi, cosi' un modello parla la stessa lingua dei target e dei
    # portafogli reali.
    for node in categories:
        if node["id"] not in CATEGORY_LABELS or node.get("parent_id") is not None:
            raise ServiceError("Scegli le categorie fra quelle previste.")
    for position in positions:
        if position.get("category_id") not in nodes:
            raise ServiceError("Assegna ogni strumento a una categoria.")
        if (
            position.get("relative_weight_pct") is not None
            and position.get("absolute_weight_pct") is not None
        ):
            raise ServiceError(
                "Uno strumento ha un peso relativo oppure assoluto, non entrambi."
            )


def catalog_categories(categories: list[dict]) -> list[dict]:
    """Le categorie con il nome del catalogo: il nome non si sceglie, si eredita."""
    return [
        {**node, "name": CATEGORY_LABELS.get(node["id"], node["name"])}
        for node in categories
    ]


def resolve_allocation(model: dict) -> dict:
    """Return effective weights and actionable issues, never renormalize holes.

    A ogni livello i pesi si riportano a 100. Un peso assoluto (quota del
    portafoglio intero) diventa prima relativo alla categoria, dividendo per il
    suo peso effettivo, e da li' segue la stessa normalizzazione dei relativi.
    Le somme come inserite restano in 'input_total' e 'category_input_totals'.
    Una categoria spenta pesa zero, con tutto cio' che contiene: le altre dello
    stesso livello si riportano a 100 da sole.
    """
    categories = model.get("categories") or []
    positions = model.get("positions") or []
    weights = {p["card_id"]: 0.0 for p in positions}
    local = dict(weights)
    category_weights = {}
    category_input_totals = {}
    issues = []

    def member_weight(position, category_weight):
        absolute = position.get("absolute_weight_pct")
        if absolute is None:
            return position.get("relative_weight_pct") or 0
        return absolute / category_weight * 100 if category_weight else 0.0

    def visit(nodes, parent_weight):
        nodes = [c for c in nodes if c.get("enabled", True)]
        total = sum(c["weight_pct"] for c in nodes)
        for node in nodes:
            weight = parent_weight * node["weight_pct"] / total if total else 0.0
            category_weights[node["id"]] = weight
            children = [c for c in categories if c.get("parent_id") == node["id"]]
            if children:
                if weight > 0 and not sum(c["weight_pct"] for c in children):
                    issues.append(
                        f"{node['name']}: inserisci pesi positivi nelle sottocategorie."
                    )
                visit(children, weight)
            else:
                members = [
                    p
                    for p in positions
                    if p.get("category_id") == node["id"] and p.get("enabled", True)
                ]
                if not weight and any(
                    (p.get("absolute_weight_pct") or 0) > 0 for p in members
                ):
                    issues.append(
                        f"{node['name']}: un peso assoluto richiede una categoria con peso positivo."
                    )
                inputs = {p["card_id"]: member_weight(p, weight) for p in members}
                subtotal = sum(inputs.values())
                category_input_totals[node["id"]] = subtotal
                if weight > 0 and subtotal <= 0:
                    issues.append(
                        f"{node['name']}: aggiungi almeno uno strumento o indice attivo con peso positivo."
                    )
                for position in members:
                    relative = (
                        inputs[position["card_id"]] / subtotal * 100
                        if subtotal
                        else 0.0
                    )
                    local[position["card_id"]] = relative
                    weights[position["card_id"]] = weight * relative / 100

    roots = [c for c in categories if c.get("parent_id") is None]
    input_total = sum(c["weight_pct"] for c in roots if c.get("enabled", True))
    if not input_total:
        issues.append("Inserisci almeno una categoria con peso positivo.")
    visit(roots, 100.0)
    return {
        "complete": not issues,
        "issues": issues,
        "weights": weights,
        "relative_weights": local,
        "category_weights": category_weights,
        "input_total": input_total,
        "category_input_totals": category_input_totals,
    }


def require_complete(model: dict) -> None:
    if model.get("construction_mode") == "categories":
        allocation = resolve_allocation(model)
        if not allocation["complete"]:
            raise ServiceError("Modello incompleto. " + " ".join(allocation["issues"]))


def decorate_model(model: dict) -> dict:
    if model.get("construction_mode") == "categories":
        allocation = resolve_allocation(model)
        model["allocation_complete"] = allocation["complete"]
        model["allocation_issues"] = allocation["issues"]
        model["allocation_input_total"] = allocation["input_total"]
        model["category_input_totals"] = allocation["category_input_totals"]
        for position in model["positions"]:
            position["weight_pct"] = allocation["weights"][position["card_id"]]
    return model
