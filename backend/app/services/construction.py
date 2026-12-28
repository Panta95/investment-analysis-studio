"""Resolve user choices into a self-contained, immutable calculation snapshot."""

import numpy as np

from app.core.application_warnings import diagnostic_warning
from app.db import construction as db
from app.db.connection import read_snapshot, transaction
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import enabled_positions, get_portfolio
from app.db.timestamps import utc_now_iso
from app.schemas.construction import ConstructionConfig
from app.schemas.portfolio import PortfolioCreateRequest
from app.services.cma_import import digest
from app.services.construction_math import METHODOLOGY, lognormal_parameters
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.fx import get_rate
from app.services.portfolios import PortfolioService


def defaults(edition_id):
    return {
        "edition_id": edition_id,
        "capital": 10000,
        "years": 10,
        "rebalancing": "yearly",
        "seed": 20261019,
        "allocations": [
            {
                "id": "allocation-1",
                "name": "Allocazione A",
                "kind": "assets",
                "positions": [],
            }
        ],
        "scenarios": [
            {"id": "original", "name": "CMA originali", "original": True},
            {
                "id": "lower-equity",
                "name": "Rendimento azionario inferiore",
                "equity_delta_pp": -2,
            },
            {
                "id": "higher-correlation",
                "name": "Diversificazione più debole",
                "correlation_blend": 0.25,
            },
        ],
    }


def _card(card_id):
    card = get_instrument_card(card_id)
    if card is None:
        raise NotFoundError("Strumento non trovato.")
    return card


def validate_mapping(payload, source):
    card = _card(payload["card_id"])
    assets = {a["id"]: a for a in source["assets"]}
    if any(
        x["asset_id"] not in assets
        or assets[x["asset_id"]]["group"] in {"excluded", "inflation"}
        for x in payload["exposures"]
    ):
        raise ServiceError(
            "Scegli solo esposizioni CMA investibili di questa edizione."
        )
    gold = payload["gold_tracker"] and all(
        assets[x["asset_id"]]["group"] == "gold" for x in payload["exposures"]
    )
    if card["instrument_type"] not in {"etf", "fund"} and not (
        gold and card["instrument_type"] == "certificate"
    ):
        raise ServiceError(
            "Sono ammessi ETF, fondi e tracker oro senza leva dichiarati esplicitamente; esclusi titoli diretti e certificati strutturati."
        )
    if payload["gold_tracker"] and not gold:
        raise ServiceError(
            "Un tracker oro deve essere associato esclusivamente alla classe Gold."
        )
    if card.get("status") == "archived":
        raise ServiceError("Lo strumento è archiviato.")
    return card


def save_mapping(user_id, payload):
    values = payload.model_dump(mode="json")
    card = validate_mapping(values, db.edition(payload.edition_id))
    values["card_name"] = card.get("name") or card["id"]
    values["card_type"] = card["instrument_type"]
    return db.save_mapping(user_id, values)


def validate_project_references(user_id, configuration):
    source = db.edition(configuration.edition_id)
    assets = {
        a["id"] for a in source["assets"] if a["group"] not in {"excluded", "inflation"}
    }
    for allocation in configuration.allocations:
        for pos in allocation.positions:
            if allocation.kind == "assets":
                if pos.implementation_card_id:
                    _card(pos.implementation_card_id)
                if pos.card_id or pos.mapping_id or pos.asset_id not in assets:
                    raise ServiceError("Posizione per asset class non valida.")
            else:
                if pos.asset_id or not pos.card_id:
                    raise ServiceError("Posizione per strumenti non valida.")
                _card(pos.card_id)
                if pos.mapping_id:
                    mapping = db.mapping(user_id, pos.mapping_id)
                    if (
                        mapping["card_id"] != pos.card_id
                        or mapping["edition_id"] != source["id"]
                    ):
                        raise ServiceError(
                            "Associazione appartenente a un altro strumento o edizione."
                        )
    return source


def prepare(user_id, configuration):
    # Pin shared instrument metadata consistently across all compared allocations.
    with read_snapshot():
        return _prepare(user_id, configuration)


def _asset_row(pos, asset_lookup):
    """Una posizione su una classe CMA: espone solo se stessa."""
    return {
        "asset_id": pos.asset_id,
        "name": asset_lookup[pos.asset_id]["name"],
        "exposures": [{"asset_id": pos.asset_id, "weight_pct": 100}],
        "cost_pct": pos.annual_cost_pct,
        "weight_pct": pos.weight_pct,
        "cost_source": "project"
        if pos.annual_cost_pct is not None
        else "not_considered",
    }


def _card_cost(pos, mapping, card):
    """Il costo annuo e da dove viene: progetto, associazione o TER della scheda."""
    if pos.annual_cost_pct is not None:
        cost, origin = pos.annual_cost_pct, "project"
    elif mapping["annual_cost_pct"] is not None:
        cost, origin = mapping["annual_cost_pct"], "mapping"
    else:
        # InstrumentCard.expense_ratio is a fraction (0.002 = 0.2%).
        ratio = card.get("expense_ratio")
        cost = ratio * 100 if ratio is not None else None
        origin = "instrument_ter" if cost is not None else "not_considered"
    if cost is not None and not 0 <= cost < 100:
        raise ServiceError(
            "TER fuori intervallo: controlla la scheda o imposta una rettifica personale."
        )
    return cost, origin


def _card_row(user_id, allocation, pos, source, warnings):
    """Una posizione su uno strumento: espone le classi della sua associazione CMA."""
    if not pos.mapping_id:
        raise ServiceError(
            f"{allocation.name}: manca l’associazione CMA per {_card(pos.card_id).get('name') or pos.card_id}."
        )
    mapping = db.mapping(user_id, pos.mapping_id)
    card = validate_mapping(mapping, source)
    cost, origin = _card_cost(pos, mapping, card)
    row = {
        "card_id": pos.card_id,
        "name": card.get("name") or pos.card_id,
        "mapping": mapping,
        "exposures": mapping["exposures"],
        "cost_pct": cost,
        "cost_source": origin,
        "weight_pct": pos.weight_pct,
    }
    if len(row["exposures"]) > 1:
        warnings.append(
            diagnostic_warning(
                "construction.esposizioni_interne_riportate_ai_pesi.b65fc3",
                f"{row['name']}: esposizioni interne riportate ai pesi indicati ogni mese.",
            )
        )
    return row


def _allocation(user_id, allocation, source, asset_lookup, warnings):
    """Le righe di un'allocazione, senza le posizioni a peso zero."""
    if abs(sum(p.weight_pct for p in allocation.positions) - 100) > 1e-6:
        raise ServiceError(f"{allocation.name}: i pesi devono sommare al 100%.")
    rows = []
    keys = []
    for pos in allocation.positions:
        if pos.weight_pct == 0:
            continue
        if allocation.kind == "assets":
            keys.append(pos.asset_id)
            row = _asset_row(pos, asset_lookup)
        else:
            keys.append(pos.card_id)
            row = _card_row(user_id, allocation, pos, source, warnings)
        if row["cost_pct"] is None:
            warnings.append(
                diagnostic_warning(
                    "construction.costo_non_considerato.9e1e37",
                    f"{allocation.name} · {row['name']}: costo non considerato.",
                )
            )
        rows.append(row)
    if len(keys) != len(set(keys)):
        raise ServiceError(f"{allocation.name}: posizioni duplicate.")
    return {
        "id": allocation.id,
        "name": allocation.name,
        "kind": allocation.kind,
        "positions": rows,
    }


def _attach_matrices(allocation, assets):
    """Pesi, costi ed esposizioni di ogni posizione sulle classi usate."""
    positions_by_id = {a["id"]: i for i, a in enumerate(assets)}
    allocation["weights"] = [p["weight_pct"] / 100 for p in allocation["positions"]]
    allocation["costs"] = [(p["cost_pct"] or 0) / 100 for p in allocation["positions"]]
    matrix = np.zeros((len(allocation["positions"]), len(assets)))
    for i, position in enumerate(allocation["positions"]):
        for exposure in position["exposures"]:
            matrix[i, positions_by_id[exposure["asset_id"]]] = (
                exposure["weight_pct"] / 100
            )
    allocation["exposure_matrix"] = matrix.tolist()


def _scenario(scenario, assets, asset_lookup, correlation, inflation):
    """I parametri lognormali di uno scenario, e la correzione della correlazione se serve."""
    if (set(scenario.return_overrides) | set(scenario.volatility_overrides)) - set(
        asset_lookup
    ):
        raise ServiceError("Lo scenario contiene classi di un’altra edizione.")
    mu = np.array(
        [
            scenario.return_overrides.get(
                a["id"],
                a["arithmetic_pct"]
                + (scenario.equity_delta_pp if a["group"] == "equity" else 0),
            )
            / 100
            for a in assets
        ]
    )
    sigma = np.array(
        [
            scenario.volatility_overrides.get(a["id"], a["volatility_pct"]) / 100
            for a in assets
        ]
    )
    corr = (
        1 - scenario.correlation_blend
    ) * correlation + scenario.correlation_blend * np.ones_like(correlation)
    params = lognormal_parameters(mu, sigma, corr)
    result = {
        **scenario.model_dump(mode="json"),
        **params,
        "inflation_pct": scenario.inflation_pct
        if scenario.inflation_pct is not None
        else inflation,
    }
    correction = None
    if max(params["correction"].values()) > 1e-10:
        correction = {
            "scenario_id": scenario.id,
            "scenario_name": scenario.name,
            **params["correction"],
            "original_correlation": corr.tolist(),
            "effective_correlation": params["correlation"],
        }
    return result, correction


def _prepare(user_id, configuration):
    source = validate_project_references(user_id, configuration)
    asset_lookup = {a["id"]: a for a in source["assets"]}
    warnings = []
    allocations = [
        _allocation(user_id, allocation, source, asset_lookup, warnings)
        for allocation in configuration.allocations
    ]
    used = {
        exposure["asset_id"]
        for allocation in allocations
        for row in allocation["positions"]
        for exposure in row["exposures"]
    }
    if not 1 <= len(used) <= 20:
        raise ServiceError(
            "Il confronto richiede da una a venti esposizioni CMA distinte."
        )
    indices = [i for i, a in enumerate(source["assets"]) if a["id"] in used]
    assets = [source["assets"][i] for i in indices]
    for allocation in allocations:
        _attach_matrices(allocation, assets)
    inflation = next(
        (a["compound_pct"] for a in source["assets"] if a["group"] == "inflation"), None
    )
    if inflation is None:
        raise ServiceError("Nell’edizione manca Euro Inflation.")
    correlation = np.array(source["correlation"])[np.ix_(indices, indices)]
    scenarios = []
    corrections = []
    for scenario in configuration.scenarios:
        result, correction = _scenario(
            scenario, assets, asset_lookup, correlation, inflation
        )
        scenarios.append(result)
        if correction:
            corrections.append(correction)
    snapshot = {
        "methodology": METHODOLOGY,
        "numpy_version": np.__version__,
        "configuration": configuration.model_dump(mode="json"),
        "edition": source,
        "assets": assets,
        "allocations": allocations,
        "scenarios": scenarios,
        "corrections": corrections,
        "warnings": list(dict.fromkeys(warnings)),
    }
    return {"preview_token": digest(snapshot), "snapshot": snapshot}


def import_model(user_id, identifier):
    model = get_portfolio(identifier, user_id=user_id)
    if not model or model["kind"] == "real":
        raise NotFoundError("Modello personale non trovato.")
    active = enabled_positions(model)
    composition = PortfolioService().composition(user_id, identifier)
    weights = {}
    if model["allocation_mode"] == "shares":
        positive = {p["card_id"] for p in active if (p.get("shares") or 0) > 0}
        rows = [p for p in composition.positions if p.card_id in positive]
        if not rows or any(p.market_value is None or p.market_value <= 0 for p in rows):
            raise ServiceError(
                "Valorizzazione incompleta: aggiorna prezzi e cambi prima di importare il modello."
            )
        total = sum(p.market_value for p in rows)
        weights = {p.card_id: p.market_value / total * 100 for p in rows}
    else:
        total = sum(p.get("weight_pct") or 0 for p in active)
        if total <= 0:
            raise ServiceError("Il modello non ha pesi attivi positivi.")
        weights = {
            p["card_id"]: p["weight_pct"] / total * 100
            for p in active
            if p.get("weight_pct")
        }
    return {
        "id": "model-" + identifier,
        "name": model["name"],
        "kind": "instruments",
        "positions": [
            {"card_id": key, "weight_pct": value} for key, value in weights.items()
        ],
        "source_snapshot": {
            "model_id": identifier,
            "model_updated_at": model["updated_at"],
            "imported_at": utc_now_iso(),
            "input_total": total,
            "allocation_mode": model["allocation_mode"],
            "normalization": "Pesi attivi riportati a 100%",
            "valuation": composition.model_dump(mode="json"),
            "fx_rates": [
                get_rate(currency)
                for currency in sorted(
                    {p.currency for p in composition.positions if p.currency}
                )
            ],
        },
    }


def create_model(user_id, payload):
    fingerprint = digest(payload.model_dump(mode="json"))
    with transaction() as c:
        receipt = c.execute(
            "SELECT * FROM construction_model_receipts WHERE user_id=? AND request_id=?",
            (user_id, payload.request_id),
        ).fetchone()
        if receipt:
            if receipt["fingerprint"] != fingerprint:
                raise ConflictError(
                    "Richiesta già utilizzata per un altro modello.",
                    code="construction_request_changed",
                )
            import json

            return json.loads(receipt["result_json"])
        source = validate_project_references(user_id, payload.configuration)
        allocation = next(
            (
                a
                for a in payload.configuration.allocations
                if a.id == payload.allocation_id
            ),
            None,
        )
        if not allocation or allocation.kind != "instruments":
            raise ServiceError(
                "Assegna tutti i pesi a strumenti prima di creare un modello."
            )
        # Validate coverage/costs for the selected allocation, not incomplete peers.
        single = ConstructionConfig(
            **{
                **payload.configuration.model_dump(),
                "allocations": [allocation.model_dump()],
            }
        )
        prepare(user_id, single)
        result = (
            PortfolioService()
            .create(
                user_id,
                PortfolioCreateRequest(
                    name=payload.name,
                    description=f"Creato nel Laboratorio CMA · {source['name']}",
                    allocation_mode="weight",
                    rebalancing=payload.configuration.rebalancing,
                    positions=[
                        {"card_id": p.card_id, "weight_pct": p.weight_pct}
                        for p in allocation.positions
                        if p.weight_pct > 0
                    ],
                ),
            )
            .model_dump(mode="json")
        )
        c.execute(
            "INSERT INTO construction_model_receipts VALUES (?,?,?,?)",
            (user_id, payload.request_id, fingerprint, db.encode(result)),
        )
        return result
