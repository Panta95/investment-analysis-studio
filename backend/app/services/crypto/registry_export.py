"""Esportazione del registro nel formato di scambio, e il rapporto di controllo.

Il file ``crypto-registry/1`` e' quello che lo script di conversione
dell'Excel scrive e che l'import legge: venue e asset per nome e id
CoinGecko, operazioni con origine e riferimento, strati di apertura e anni
dichiarati. Si reimporta qui o in un'altra installazione, ed e' la strada
dalla sandbox all'app di casa. Non porta chiavi API, xpub, indirizzi ne'
fotografie dei saldi.

Andata e ritorno: esportare, importare in un registro vuoto ed esportare di
nuovo da' lo stesso file. Per questo il file non porta l'istante
dell'esportazione (sta nel nome), e un'operazione registrata a mano viaggia
con il riferimento «app#id», che la riconosce al ritorno.

I prezzi dell'Excel (l'archivio degli asset usati) viaggiano in euro, riportati
con il cambio del giorno e arrotondati a 12 cifre significative: rileggerli
ridà le stesse cifre.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any

from app.db import crypto as crypto_db
from app.db import crypto_registry as registry_db
from app.db.timestamps import utc_now_iso
from app.services.crypto import operations
from app.services.crypto.prices import archive_points_eur
from app.services.crypto.registry_import import FORMAT
from app.services.crypto.venues import format_quantity
from app.version import APP_VERSION


def _unique_names(items: list[tuple[str, str]]) -> dict[str, str]:
    """id -> nome unico nel file: due venue o due asset omonimi si distinguono."""
    seen: Counter[str] = Counter(name for _, name in items)
    used: Counter[str] = Counter()
    names = {}
    for item_id, name in items:
        if seen[name] > 1:
            used[name] += 1
            names[item_id] = f"{name} ({used[name]})"
        else:
            names[item_id] = name
    return names


def export_registry(
    user_id: str, *, year: int | None = None, notes: bool = True
) -> dict[str, Any]:
    all_operations = registry_db.list_operations(user_id)
    chosen = [
        op
        for op in all_operations
        if year is None or op["at"].startswith(f"{year:04d}-")
    ]
    lots = registry_db.list_opening_lots(user_id) if year is None else []
    settings = registry_db.get_tax_settings(user_id) if year is None else None
    years = [
        y
        for y in registry_db.list_tax_years(user_id)
        if year is None or y["year"] == year
    ]
    venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
    assets = {a["id"]: a for a in crypto_db.list_assets()}

    used_venues = sorted(
        {leg["venue_id"] for op in chosen for leg in op["legs"]},
        key=lambda vid: (venues[vid]["name"].casefold(), vid),
    )
    used_assets = sorted(
        {leg["asset_id"] for op in chosen for leg in op["legs"]}
        | {lot["asset_id"] for lot in lots},
        key=lambda aid: (assets[aid]["symbol"].casefold(), aid),
    )
    venue_names = _unique_names([(vid, venues[vid]["name"]) for vid in used_venues])
    asset_keys = _unique_names([(aid, assets[aid]["symbol"]) for aid in used_assets])

    def asset_entry(asset_id: str) -> dict[str, Any]:
        asset = assets[asset_id]
        entry: dict[str, Any] = {
            "symbol": asset["symbol"],
            "name": asset["name"],
            "kind": asset["kind"],
            "coingecko_id": asset.get("coingecko_id"),
            "manual": not asset.get("coingecko_id") and asset["kind"] != "fiat",
            "swap_relevant_from": asset.get("swap_relevant_from"),
            "note": None,
        }
        if asset_keys[asset_id] != asset["symbol"]:
            entry["key"] = asset_keys[asset_id]
        return entry

    payload: dict[str, Any] = {
        "format": FORMAT,
        "generator": f"app {APP_VERSION}",
        "source": {"kind": "app", "period": year or "all"},
        "venues": [
            {
                "name": venue_names[vid],
                "kind": venues[vid]["kind"],
                "custody": venues[vid]["custody"],
                "tax_container": venues[vid].get("tax_container"),
                "stamp_duty_withheld": bool(venues[vid].get("stamp_duty_paid")),
                "archived": bool(venues[vid]["archived"]),
                "note": venues[vid].get("note") if notes else None,
            }
            for vid in used_venues
        ],
        "assets": [asset_entry(aid) for aid in used_assets],
        "operations": [
            _operation_entry(op, venue_names, asset_keys, notes=notes) for op in chosen
        ],
    }
    if settings or lots:
        payload["tax_opening"] = {
            "start": settings.get("tax_start") if settings else None,
            "start_local": settings.get("tax_start_local") if settings else None,
            "lots": [
                {
                    "asset": asset_keys[lot["asset_id"]],
                    "quantity": lot["quantity"],
                    "cost_eur": lot["cost_eur"],
                    "acquired_at": lot["acquired_at"],
                    "source_ref": lot.get("source_ref"),
                    "note": lot.get("note") if notes else None,
                }
                for lot in lots
            ],
        }
    if year is None:
        prices = [
            {
                "asset": asset_keys[aid],
                "currency": "EUR",
                "source": "excel",
                "points": [[day, value] for day, value in points],
            }
            for aid in used_assets
            if (points := archive_points_eur(assets[aid]))
        ]
    else:
        prices = []
    if years:
        payload["tax_years"] = [
            {
                "year": y["year"],
                "status": y["status"],
                "origin": y["origin"],
                **y["data"],
            }
            for y in years
        ]
    if prices:
        payload["prices"] = prices
    return payload


def _operation_entry(
    op: dict[str, Any],
    venue_names: dict[str, str],
    asset_keys: dict[str, str],
    *,
    notes: bool,
) -> dict[str, Any]:
    legs = []
    for leg in op["legs"]:
        entry: dict[str, Any] = {
            "venue": venue_names[leg["venue_id"]],
            "network": leg.get("network"),
            "asset": asset_keys[leg["asset_id"]],
            "quantity": format_quantity(Decimal(str(leg["quantity"]))),
            "role": leg["role"],
        }
        if leg.get("cost_eur") not in (None, ""):
            entry["cost_eur"] = leg["cost_eur"]
        legs.append(entry)
    valued = op.get("eur_value_source") in operations.VALUATIONS
    row: dict[str, Any] = {
        "kind": op["kind"],
        "subtype": op.get("subtype"),
        "at": op["at"],
        "legs": legs,
        # Un valore calcolato dall'app non viaggia: viaggia il metodo, e chi
        # importa lo ricalcola con le sue serie.
        "eur_value": None if valued else op.get("eur_value"),
    }
    if op["kind"] == "reward" and op.get("declared") is not None:
        row["declared"] = bool(op["declared"])
    if op.get("confirmed_by"):
        row["confirmed_by"] = op["confirmed_by"]
    if (op.get("relevance") or "auto") != "auto" or op.get("relevance_note"):
        row["relevance"] = op.get("relevance") or "auto"
        row["relevance_note"] = op.get("relevance_note") if notes else None
    if op.get("valuation"):
        row["valuation"] = op["valuation"]
    if op.get("adjustment_cost"):
        row["adjustment_cost"] = op["adjustment_cost"]
    if op.get("as_loss") is not None:
        row["as_loss"] = bool(op["as_loss"])
    if op.get("tax_exclusion"):
        row["tax_exclusion"] = op["tax_exclusion"]
    row["reason"] = op.get("reason") if notes else None
    row["note"] = op.get("note") if notes else None
    row["source"] = op.get("source") or "manual"
    row["source_ref"] = op.get("source_ref") or f"app#{op['id']}"
    row["source_local_time"] = op.get("source_local_time")
    return row


def control_report(user_id: str) -> dict[str, Any]:
    """Il rapporto di controllo: numeri e differenze, senza il registro intero."""
    from app.services.crypto import reconcile

    venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
    assets = {a["id"]: a for a in crypto_db.list_assets()}
    all_operations = registry_db.list_operations(user_id)
    balances = operations.registry_balances(user_id)
    comparison = reconcile.compare(user_id)
    kinds = Counter(op["kind"] for op in all_operations)
    attention = []
    for op in all_operations:
        notes = operations.attention_of(op, assets)
        if notes:
            attention.append(
                {
                    "at": op["at"],
                    "kind": op["kind"],
                    "source": op.get("source"),
                    "source_ref": op.get("source_ref"),
                    "notes": notes,
                }
            )
    return {
        "format": "crypto-control/1",
        "generator": f"app {APP_VERSION}",
        "generated_at": utc_now_iso(),
        "operations": {
            "count": len(all_operations),
            "by_kind": dict(kinds),
            "first_at": all_operations[0]["at"] if all_operations else None,
            "last_at": all_operations[-1]["at"] if all_operations else None,
        },
        "registry_balances": [
            {
                "venue": venues.get(venue_id, {}).get("name", venue_id),
                "network": network,
                "asset": assets.get(asset_id, {}).get("symbol", asset_id),
                "quantity": format_quantity(quantity),
            }
            for (venue_id, network, asset_id), quantity in sorted(
                balances.items(),
                key=lambda item: (
                    venues.get(item[0][0], {}).get("name", ""),
                    item[0][1] or "",
                    assets.get(item[0][2], {}).get("symbol", ""),
                ),
            )
            if quantity != 0
        ],
        "comparison": {
            "summary": comparison["summary"],
            "rows": [
                {
                    "venue": row["venue_name"],
                    "network": row["network"],
                    "asset": row["asset"]["symbol"],
                    "read": row["read"],
                    "expected": row["expected"],
                    "difference": row["difference"],
                    "status": row["status"],
                    "explanation": row.get("explanation"),
                }
                for row in comparison["rows"]
            ],
        },
        "attention": attention,
        "opening_lots": len(registry_db.list_opening_lots(user_id)),
        "tax_years": [y["year"] for y in registry_db.list_tax_years(user_id)],
    }
