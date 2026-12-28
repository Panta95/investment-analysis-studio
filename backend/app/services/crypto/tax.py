"""Il fisco delle cripto: strati aperti, conti per anno, controllo del costo (giro C7).

Carica registro, strati di apertura e anagrafica, fa girare il motore puro
(`lots.run`) e prepara le viste. Niente si salva: ogni lettura ricalcola, cosi'
una correzione del registro o di un prezzo si vede subito (gli anni dichiarati
restano congelati in `crypto_tax_years` e si mostrano accanto).

I parametri per anno (aliquota, franchigia) sono quelli della norma al
10/11/2026 (docs/technical/cripto.md §4). L'imposta e' una stima: l'app prepara i
numeri, non compila la dichiarazione.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from app.db import crypto as crypto_db
from app.db import crypto_registry as registry_db
from app.services import fx
from app.services.crypto import lots as engine
from app.services.crypto import operations, value_tax
from app.services.crypto.valuation import price_of
from app.services.crypto.venues import format_quantity
from app.services.errors import ConflictError, NotFoundError, ServiceError

ZERO = Decimal(0)
#: Per quanti anni una minusvalenza eccedente si riporta (art. 68 c. 9-bis TUIR).
LOSS_CARRY_YEARS = 4
_MAX_WARNINGS = 200
#: Strati e registro «tornano» entro questo scarto: i decimali dell'Excel hanno
#: 15 cifre (lo stesso arrotondamento che il motore tollera nelle cessioni).
_MATCH_ABSOLUTE = Decimal("1e-9")
_MATCH_RELATIVE = Decimal("1e-10")


@dataclass(frozen=True)
class YearRule:
    rate: Decimal
    #: Plusvalenze e proventi imponibili solo se insieme superano la soglia.
    threshold: Decimal | None
    #: Aliquota dei token di moneta elettronica in euro, quando diversa.
    reduced_rate: Decimal | None = None


def year_rule(year: int) -> YearRule:
    """Aliquota e franchigia dell'anno (L. 197/2022, L. 207/2024, L. 199/2025)."""
    if year <= 2024:
        return YearRule(Decimal("0.26"), Decimal(2000))
    if year == 2025:
        return YearRule(Decimal("0.26"), None)
    return YearRule(Decimal("0.33"), None, Decimal("0.26"))


def _money(value: Decimal | None) -> float | None:
    return None if value is None else float(round(value, 2))


def _price_function():
    cache: dict[tuple[str, str], Decimal | None] = {}
    assets = {a["id"]: a for a in crypto_db.list_assets()}

    def price(asset_id: str, at: str) -> Decimal | None:
        day = operations.parse_instant(at, allow_future=True).date()
        key = (asset_id, day.isoformat())
        if key not in cache:
            asset = assets.get(asset_id)
            value = operations.eur_price_on(asset, day) if asset else None
            cache[key] = Decimal(str(value)) if value is not None else None
        return cache[key]

    return price


def compute(
    user_id: str,
    *,
    until: str | None = None,
    without: str | None = None,
    extra: dict[str, Any] | None = None,
) -> tuple[engine.Outcome, dict[str, Any]]:
    """Il motore sui dati dell'utente; restituisce anche il contesto per le viste.

    `until` ferma il calcolo a un istante (compreso), `without` toglie
    un'operazione: servono al modulo per mostrare il costo prima di una rettifica.
    `extra` aggiunge un'operazione non salvata: l'anteprima di «cosa cambia».
    """
    assets = {a["id"]: a for a in crypto_db.list_assets()}
    registry = registry_db.list_operations(user_id)
    if extra is not None:
        registry.append(extra)
    all_operations = [
        op
        for op in registry
        if (until is None or str(op["at"]) <= until) and op["id"] != without
    ]
    # A parita' d'istante vale l'ordine d'inserimento: created_at, poi la prima gamba.
    all_operations.sort(
        key=lambda op: (
            op["at"],
            op["created_at"],
            min((int(leg["id"]) for leg in op["legs"]), default=0),
        )
    )
    settings = registry_db.get_tax_settings(user_id) or {}
    start = settings.get("tax_start")
    opening_lots = registry_db.list_opening_lots(user_id)
    outcome = engine.run(
        assets=assets,
        operations=all_operations,
        opening_lots=opening_lots,
        start=start,
        price=_price_function(),
        relevant_on=lambda asset, at: (
            bool(asset) and operations.swap_relevant_on(asset, at)
        ),
    )
    context = {
        "assets": assets,
        "operations": {op["id"]: op for op in all_operations},
        "settings": settings,
        "opening_lots": len(opening_lots),
    }
    return outcome, context


# ------------------------------------------------------------------ conti per anno


def _years(outcome: engine.Outcome, declared: dict[int, dict[str, Any]]) -> list[dict]:
    by_year: dict[int, list[engine.Effect]] = defaultdict(list)
    for effect in outcome.effects:
        by_year[effect.year].append(effect)
    years = sorted(set(by_year) | set(declared))
    if years:
        # Un anno per riga dal primo del calcolo a oggi, anche senza operazioni:
        # i saldi fermi hanno comunque il loro prospetto (e l'anno si chiude).
        years = list(range(years[0], max(years[-1], local_today().year) + 1))
    carried: list[list[Any]] = []  # [anno di origine, residuo]
    rows = []
    for year in years:
        effects = by_year.get(year, [])
        rule = year_rule(year)
        realized = [e for e in effects if e.result is not None and not e.excluded]
        gains = sum((e.result for e in realized if e.result > 0), ZERO)
        losses = -sum((e.result for e in realized if e.result < 0), ZERO)
        reduced = (
            sum((e.result for e in realized if e.reduced_rate), ZERO)
            if rule.reduced_rate is not None
            else ZERO
        )
        income_effects = [e for e in effects if e.income is not None]
        income = sum((e.income for e in income_effects), ZERO)
        missing = sum(
            1
            for e in effects
            if any(w.startswith("crypto.value_missing") for w in e.warnings)
        )
        excluded = [e for e in effects if e.excluded]
        excluded_result = sum(
            (
                e.proceeds - e.cost_basis
                for e in excluded
                if e.proceeds is not None and e.kind in ("sell", "swap")
            ),
            ZERO,
        )
        exited = sum((e.cost_exited for e in effects), ZERO)
        net = gains - losses
        threshold_passed = rule.threshold is None or net + income > rule.threshold
        # Le minusvalenze riportate scadono dopo quattro periodi.
        carried = [item for item in carried if item[0] >= year - LOSS_CARRY_YEARS]
        used = ZERO
        base_gains = ZERO
        if net > 0 and threshold_passed:
            base_gains = net
            for item in carried:
                take = min(item[1], base_gains)
                item[1] -= take
                base_gains -= take
                used += take
            carried = [item for item in carried if item[1] > 0]
        elif net < 0:
            carried.append([year, -net])
        base_income = income if threshold_passed else ZERO
        if rule.reduced_rate is not None and net > 0 and base_gains:
            share = min(max(reduced, ZERO), base_gains)
            tax = share * rule.reduced_rate + (base_gains - share) * rule.rate
        else:
            tax = base_gains * rule.rate
        tax += base_income * rule.rate
        frozen = declared.get(year)
        rows.append(
            {
                "year": year,
                "rate": float(rule.rate),
                "reduced_rate": float(rule.reduced_rate) if rule.reduced_rate else None,
                "threshold": _money(rule.threshold),
                "disposals": len(realized),
                "gains_eur": _money(gains),
                "losses_eur": _money(losses),
                "net_eur": _money(net),
                "income_eur": _money(income),
                "income_count": len(income_effects),
                "unvalued": missing,
                "threshold_passed": threshold_passed,
                "carried_used_eur": _money(used),
                "carried_left": [
                    {
                        "from_year": item[0],
                        "until_year": item[0] + LOSS_CARRY_YEARS,
                        "eur": _money(item[1]),
                    }
                    for item in carried
                ],
                "taxable_gains_eur": _money(base_gains),
                "taxable_income_eur": _money(base_income),
                "tax_estimate_eur": _money(tax),
                "excluded": len(excluded),
                "excluded_result_eur": _money(excluded_result),
                "cost_exited_eur": _money(exited),
                "declared": _declared_view(frozen),
            }
        )
    return rows


def _declared_view(year: dict[str, Any] | None) -> dict[str, Any] | None:
    if not year:
        return None
    data = year.get("data") or {}
    return {
        "status": year["status"],
        "origin": year["origin"],
        "income_eur": data.get("income_eur"),
        # Solo gli anni chiusi nell'app congelano anche questi.
        "net_eur": data.get("net_eur"),
        "tax_estimate_eur": data.get("tax_estimate_eur"),
        "closed_at": data.get("closed_at"),
    }


# ------------------------------------------------------------------ viste


def _asset_view(asset: dict[str, Any] | None, asset_id: str) -> dict[str, Any]:
    return operations._asset_summary(asset, asset_id)


def _match(lots_quantity: Decimal, registry: Decimal, short: Decimal) -> str:
    """Strati contro registro: tornano, cessione scoperta, saldo senza strato.

    Un registro sotto zero (esce piu' di quanto entra, spesso prima dell'inizio
    del calcolo) e' un difetto del registro, non degli strati.
    """
    scale = max(abs(lots_quantity), abs(registry))
    tolerance = max(_MATCH_ABSOLUTE, scale * _MATCH_RELATIVE)
    if abs(lots_quantity - registry) <= tolerance:
        return "ok"
    if registry < -tolerance:
        return "negative"
    if lots_quantity < registry:
        return "unbacked"
    return "short" if short > 0 else "differs"


def _pool_shares(context: dict[str, Any]) -> set[str]:
    """Le quote di pool: gli asset che entrano in un deposito in pool.

    Servono solo a riprendere le monete versate: portano il costo da un
    deposito al prelievo, ma non hanno un valore proprio.
    """
    shares: set[str] = set()
    for operation in context["operations"].values():
        if operation.get("subtype") == "pool_deposit":
            shares |= {
                str(leg["asset_id"])
                for leg in operation["legs"]
                if leg.get("role") == "in"
            }
    return shares


def _warning_view(warning: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Un avviso del motore con il codice separato e l'operazione che lo porta."""
    code, _sep, text = str(warning["message"]).partition(": ")
    if not code.startswith("crypto."):
        code, text = "crypto.tax", str(warning["message"])
    operation = context["operations"].get(warning.get("operation_id"), {})
    return {
        "operation_id": warning.get("operation_id"),
        "at": warning.get("at"),
        "year": engine.year_of(warning["at"]) if warning.get("at") else None,
        "code": code,
        "message": text,
        "kind": operation.get("kind"),
        "source": operation.get("source"),
        "source_ref": operation.get("source_ref"),
    }


def overview(user_id: str) -> dict[str, Any]:
    """Strati aperti per asset, conti per anno, controllo del costo, avvisi.

    Per asset anche il valore di oggi e il latente (valore - costo degli
    strati), al prezzo della Panoramica: una stima, non un realizzo.
    """
    outcome, context = compute(user_id)
    assets = context["assets"]
    balances: dict[str, Decimal] = defaultdict(Decimal)
    for (_venue, _network, asset_id), quantity in operations.registry_balances(
        user_id
    ).items():
        balances[asset_id] += quantity
    rate = fx.get_rate("USD")
    usd_rate = float(rate["rate"]) if rate else None
    asset_ids = set(outcome.lots) | set(outcome.orphan_cost) | set(outcome.short)
    # Un saldo del registro senza strati e' un asset da mostrare: non torna.
    asset_ids |= {
        asset_id
        for asset_id, quantity in balances.items()
        if quantity and (assets.get(asset_id) or {}).get("kind") != "fiat"
    }
    pools = _pool_shares(context)
    asset_rows = []
    for asset_id in asset_ids:
        asset = assets.get(asset_id)
        pool = asset_id in pools
        stack = outcome.lots.get(asset_id, [])
        quantity = sum((lot.quantity for lot in stack), ZERO)
        cost = sum((lot.cost for lot in stack), ZERO)
        registry = balances.get(asset_id, ZERO)
        short = outcome.short.get(asset_id, ZERO)
        price = price_of(asset, usd_rate) if asset and not pool else {}
        price_eur = price.get("price_eur")
        value = (
            None
            if pool
            else Decimal(str(price_eur)) * quantity
            if price_eur is not None and quantity
            else (ZERO if not quantity else None)
        )
        asset_rows.append(
            {
                "asset": _asset_view(asset, asset_id),
                "lots": len(stack),
                "quantity": format_quantity(quantity),
                "cost_eur": _money(cost),
                "average_eur": _money(cost / quantity) if quantity else None,
                "oldest": stack[0].acquired_at if stack else None,
                "newest": stack[-1].acquired_at if stack else None,
                "registry_quantity": format_quantity(registry),
                "difference": format_quantity(quantity - registry),
                "match": _match(quantity, registry, short),
                "pool_share": pool,
                "short": format_quantity(short),
                "orphan_cost_eur": _money(outcome.orphan_cost.get(asset_id)),
                "price_eur": price_eur,
                "price_source": price.get("source"),
                "price_at": price.get("at"),
                "price_stale": bool(price.get("stale")),
                "value_eur": _money(value),
                "latent_eur": _money(value - cost) if value is not None else None,
            }
        )
    asset_rows.sort(key=lambda row: (-(row["cost_eur"] or 0), row["asset"]["symbol"]))
    declared = {y["year"]: y for y in registry_db.list_tax_years(user_id)}
    open_cost = sum(
        (lot.cost for stack in outcome.lots.values() for lot in stack), ZERO
    )
    realized_cost = sum(
        (
            e.cost_basis
            for e in outcome.effects
            if e.result is not None and not e.excluded
        ),
        ZERO,
    )
    exited = sum((e.cost_exited for e in outcome.effects), ZERO)
    orphan = sum(outcome.orphan_cost.values(), ZERO)
    priced = [row for row in asset_rows if row["value_eur"] is not None]
    settings = context["settings"]
    return {
        "computed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "start": settings.get("tax_start"),
        "start_local": settings.get("tax_start_local"),
        "opening_lots": context["opening_lots"],
        "operations": len(outcome.effects),
        "assets": asset_rows,
        "totals": {
            "lots": sum(len(stack) for stack in outcome.lots.values()),
            "assets_with_lots": sum(1 for stack in outcome.lots.values() if stack),
            "cost_eur": _money(open_cost),
            "value_eur": _money(
                sum((Decimal(str(row["value_eur"])) for row in priced), ZERO)
            ),
            "latent_eur": _money(
                sum((Decimal(str(row["latent_eur"])) for row in priced), ZERO)
            ),
            "unpriced": sum(
                1
                for row in asset_rows
                if row["value_eur"] is None and not row["pool_share"]
            ),
            "assets_matching": sum(1 for row in asset_rows if row["match"] == "ok"),
            "assets_compared": len(asset_rows),
        },
        "years": _years(outcome, declared),
        "value_tax": value_tax_summary(
            _value_tax(user_id, context, declared), declared
        ),
        "check": {
            "cost_entered_eur": _money(outcome.cost_entered),
            "open_cost_eur": _money(open_cost),
            "realized_cost_eur": _money(realized_cost),
            "exited_cost_eur": _money(exited),
            "orphan_cost_eur": _money(orphan),
            "difference_eur": _money(
                outcome.cost_entered - open_cost - realized_cost - exited - orphan
            ),
        },
        "warnings": [
            _warning_view(w, context) for w in outcome.warnings[:_MAX_WARNINGS]
        ],
        "warning_count": len(outcome.warnings),
    }


def _lot_view(lot: engine.Lot, context: dict[str, Any]) -> dict[str, Any]:
    origin = context["operations"].get(lot.origin)
    return {
        "id": lot.id,
        "acquired_at": lot.acquired_at,
        "quantity": format_quantity(lot.quantity),
        "cost_eur": _money(lot.cost),
        "price_eur": _money(lot.cost / lot.quantity) if lot.quantity else None,
        "initial_quantity": format_quantity(lot.initial_quantity),
        "initial_cost_eur": _money(lot.initial_cost),
        "origin": {
            "kind": lot.origin_kind,
            "operation_id": origin["id"] if origin else None,
            "source": origin.get("source") if origin else "opening",
            "source_ref": origin.get("source_ref")
            if origin
            else lot.origin.removeprefix("opening:") or None,
        },
        "adjusted_by": [
            {
                "operation_id": item["operation_id"],
                "at": context["operations"].get(item["operation_id"], {}).get("at"),
                "cost_eur": _money(item["cost"]),
            }
            for item in lot.adjusted_by
        ],
        "consumed_by": [
            {
                "operation_id": item["operation_id"],
                "kind": context["operations"].get(item["operation_id"], {}).get("kind"),
                "at": context["operations"].get(item["operation_id"], {}).get("at"),
                "quantity": format_quantity(item["quantity"]),
                "cost_eur": _money(item["cost"]),
                "role": item.get("role"),
            }
            for item in lot.consumed_by
        ],
    }


def asset_lots(user_id: str, asset_id: str) -> dict[str, Any]:
    """Gli strati aperti di un asset, dal piu' recente: il foglio UTXO dell'Excel."""
    outcome, context = compute(user_id)
    asset = context["assets"].get(asset_id)
    if asset is None:
        raise NotFoundError("Asset non trovato nell'anagrafica.")
    stack = outcome.lots.get(asset_id, [])
    return {
        "asset": _asset_view(asset, asset_id),
        "lots": [_lot_view(lot, context) for lot in reversed(stack)],
        "short": format_quantity(outcome.short.get(asset_id, ZERO)),
        "orphan_cost_eur": _money(outcome.orphan_cost.get(asset_id)),
    }


def _effect_view(effect: engine.Effect, context: dict[str, Any]) -> dict[str, Any]:
    operation = context["operations"].get(effect.operation_id, {})
    assets = context["assets"]
    return {
        "operation_id": effect.operation_id,
        "at": effect.at,
        "kind": effect.kind,
        "subtype": operation.get("subtype"),
        "source": operation.get("source"),
        "source_ref": operation.get("source_ref"),
        "relevant": effect.relevant,
        "excluded": effect.excluded,
        "exclusion": operation.get("tax_exclusion"),
        "proceeds_eur": _money(effect.proceeds),
        "cost_basis_eur": _money(effect.cost_basis),
        "result_eur": _money(effect.result),
        "income_eur": _money(effect.income),
        "cost_exited_eur": _money(effect.cost_exited),
        "consumed": [
            {
                "asset": assets.get(item["asset_id"], {}).get(
                    "symbol", item["asset_id"]
                ),
                "lot_id": item["lot_id"],
                "acquired_at": item["acquired_at"],
                "quantity": format_quantity(item["quantity"]),
                "cost_eur": _money(item["cost"]),
                "role": item["role"],
            }
            for item in effect.consumed
        ],
        "created": [
            {
                "asset": assets.get(item["asset_id"], {}).get(
                    "symbol", item["asset_id"]
                ),
                "lot_id": item["lot_id"],
                "quantity": format_quantity(item["quantity"]),
                "cost_eur": _money(item["cost"]),
            }
            for item in effect.created
        ],
        "cost_shift": [
            {
                "asset": assets.get(item["asset_id"], {}).get(
                    "symbol", item["asset_id"]
                ),
                "cost_eur": _money(item["eur"]),
            }
            for item in effect.cost_shift
        ],
        "warnings": effect.warnings,
    }


def asset_cost(
    user_id: str, asset_id: str, at: str, without: str | None = None
) -> dict[str, Any]:
    """Quantita' e costo degli strati di un asset a un istante, senza un'operazione.

    Il modulo della rettifica di costo lo mostra accanto al costo nuovo e ne
    ricava la differenza da salvare.
    """
    instant = operations.format_instant(operations.parse_instant(at, allow_future=True))
    outcome, context = compute(user_id, until=instant, without=without)
    asset = context["assets"].get(asset_id)
    if asset is None:
        raise NotFoundError("Asset non trovato nell'anagrafica.")
    stack = [lot for lot in outcome.lots.get(asset_id, []) if lot.quantity > 0]
    quantity = sum((lot.quantity for lot in stack), ZERO)
    cost = sum((lot.cost for lot in stack), ZERO)
    return {
        "asset": _asset_view(asset, asset_id),
        "at": instant,
        "lots": len(stack),
        "quantity": format_quantity(quantity),
        "cost_eur": _money(cost),
        # Il costo esatto, per una differenza al centesimo senza arrotondamenti doppi.
        "cost_exact": format_quantity(cost),
    }


def year_detail(user_id: str, year: int) -> dict[str, Any]:
    """Le cessioni, i proventi, le esclusioni e le uscite di un anno, una per una."""
    outcome, context = compute(user_id)
    effects = [e for e in outcome.effects if e.year == year]
    declared = {y["year"]: y for y in registry_db.list_tax_years(user_id)}
    years = _years(outcome, declared)
    summary = next((row for row in years if row["year"] == year), None)
    prospectus = _value_tax(user_id, context, declared).get(year)
    return {
        "year": year,
        "years": [row["year"] for row in years],
        "state": _year_state(year, declared, local_today()),
        "summary": summary,
        "prospectus": prospectus,
        "disposals": [
            _effect_view(e, context)
            for e in effects
            if e.result is not None or (e.excluded and e.kind in ("sell", "swap"))
        ],
        "income": [_effect_view(e, context) for e in effects if e.kind == "reward"],
        "exits": [
            _effect_view(e, context)
            for e in effects
            if e.cost_exited and e.result is None and not e.cost_shift
        ],
        "cost_adjustments": [_effect_view(e, context) for e in effects if e.cost_shift],
        "warnings": [
            _warning_view(w, context)
            for w in outcome.warnings
            if w.get("at") and engine.year_of(w["at"]) == year
        ],
    }


# ------------------------------------------------------------------ imposta sul valore (C8)

_ROME = ZoneInfo("Europe/Rome")
#: Il CSV si apre con Excel: BOM per l'UTF-8, e le celle che sembrano formule
#: (note scritte dall'utente) si proteggono con un apostrofo.
_BOM = "﻿"
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def local_today() -> date:
    return datetime.now(_ROME).date()


def _tax_years(context: dict[str, Any], today: date) -> list[int]:
    """Gli anni del calcolo: dall'inizio del calcolo fiscale a oggi."""
    start = context["settings"].get("tax_start")
    if start:
        first = engine.year_of(str(start))
    else:
        moments = [str(op["at"]) for op in context["operations"].values()]
        first = engine.year_of(min(moments)) if moments else today.year
    return list(range(first, today.year + 1))


def _value_tax(
    user_id: str, context: dict[str, Any], declared: dict[int, dict[str, Any]]
) -> dict[int, dict[str, Any]]:
    """Il prospetto per contenitore di ogni anno del calcolo."""
    today = local_today()
    venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
    rate = fx.get_rate("USD")
    usd_rate = float(rate["rate"]) if rate else None

    def price_on(asset: dict[str, Any], day: date) -> Decimal | None:
        value = operations.eur_price_on(asset, day)
        return Decimal(str(value)) if value is not None else None

    def price_now(asset: dict[str, Any]) -> Decimal | None:
        value = price_of(asset, usd_rate).get("price_eur")
        return Decimal(str(value)) if value is not None else None

    result = value_tax.compute(
        operations=list(context["operations"].values()),
        venues=venues,
        assets=context["assets"],
        years=_tax_years(context, today),
        declared=declared,
        today=today,
        price_on=price_on,
        price_now=price_now,
    )
    for prospectus in result.values():
        for row in prospectus["rows"]:
            # Prima le venue che portano il nome del contenitore («Ledger · EVM»).
            row["venues"] = sorted(
                (venues[vid]["name"] for vid in row["venue_ids"] if vid in venues),
                key=lambda name, c=row["container"]: (
                    not name.lower().startswith(c.lower()),
                    name.lower(),
                ),
            )
    return result


def _year_state(
    year: int, declared: dict[int, dict[str, Any]], today: date
) -> dict[str, Any]:
    """Aperto o chiuso, e cosa si puo' fare: chiudere dal 1° gennaio dopo."""
    frozen = declared.get(year)
    status = frozen["status"] if frozen else "open"
    origin = frozen["origin"] if frozen else None
    return {
        "status": status,
        "origin": origin,
        "closed_at": ((frozen or {}).get("data") or {}).get("closed_at"),
        "closable": status == "open" and year < today.year,
        "reopenable": status == "closed" and origin == "app",
    }


def value_tax_summary(
    prospectus: dict[int, dict[str, Any]], declared: dict[int, dict[str, Any]]
) -> list[dict[str, Any]]:
    today = local_today()
    rows = []
    for year in sorted(prospectus, reverse=True):
        item = prospectus[year]
        rows.append(
            {
                "year": year,
                **_year_state(year, declared, today),
                "estimate": item["estimate"],
                "containers": len(item["rows"]),
                "totals": item["totals"],
                "declared_totals": item["declared_totals"],
                "warnings": len(item["warnings"]),
            }
        )
    return rows


def _year_summary_frozen(
    summary: dict[str, Any], prospectus: dict[str, Any]
) -> dict[str, Any]:
    """I numeri che si congelano alla chiusura di un anno nell'app (E7)."""
    return {
        "closed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "income_eur": summary["income_eur"],
        "gains_eur": summary["gains_eur"],
        "losses_eur": summary["losses_eur"],
        "net_eur": summary["net_eur"],
        "taxable_gains_eur": summary["taxable_gains_eur"],
        "taxable_income_eur": summary["taxable_income_eur"],
        "tax_estimate_eur": summary["tax_estimate_eur"],
        "carried_left": summary["carried_left"],
        "containers": [
            {
                "container": row["container"],
                "venues": row["venues"],
                "start_day": row["start_day"],
                "days": row["days"],
                "previous_final_value": row["previous_final_eur"],
                "invested": row["invested_eur"],
                "initial_value": row["initial_eur"],
                "final_value": row["final_exact_eur"],
                "final_value_rounded": row["final_eur"],
                "stamp_duty": row["tax_eur"],
                "stamp_duty_withheld": row["withheld"],
            }
            for row in prospectus["rows"]
        ],
    }


def close_year(user_id: str, year: int) -> dict[str, Any]:
    """Congela i numeri di un anno finito: diventano il suo «dichiarato»."""
    today = local_today()
    if year >= today.year:
        raise ServiceError(
            f"Il {year} si chiude dal 1° gennaio {year + 1}, con i prezzi del 31/12."
        )
    declared = {y["year"]: y for y in registry_db.list_tax_years(user_id)}
    if year in declared:
        raise ConflictError(f"Il {year} è già chiuso.", code="crypto_tax_year_closed")
    outcome, context = compute(user_id)
    summary = next(
        (row for row in _years(outcome, declared) if row["year"] == year), None
    )
    prospectus = _value_tax(user_id, context, declared).get(year)
    if summary is None or prospectus is None:
        raise ServiceError(f"Nel {year} non c'è niente da chiudere.")
    with registry_db.transaction() as connection:
        registry_db.save_tax_year(
            connection,
            user_id,
            year,
            status="closed",
            origin="app",
            data=_year_summary_frozen(summary, prospectus),
            import_batch_id=None,
        )
    return year_detail(user_id, year)


def reopen_year(user_id: str, year: int) -> dict[str, Any]:
    """Toglie i numeri congelati di un anno chiuso nell'app: torna al ricalcolo."""
    frozen = {y["year"]: y for y in registry_db.list_tax_years(user_id)}.get(year)
    if frozen is None:
        raise NotFoundError(f"Il {year} non è chiuso.")
    if frozen["origin"] != "app":
        raise ConflictError(
            "Gli anni venuti dall'Excel restano quelli dichiarati: non si riaprono.",
            code="crypto_tax_year_declared",
        )
    with registry_db.transaction() as connection:
        registry_db.delete_tax_year(connection, user_id, year)
    return year_detail(user_id, year)


def _draft_operation(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Un'operazione del modulo, controllata e valutata, ma non salvata."""
    fields, legs = operations.normalize(user_id, payload)
    operations._value_reward(fields, legs)
    return {
        **fields,
        "id": "draft",
        "source": "manual",
        "source_ref": None,
        "created_at": datetime.now(UTC).isoformat(),
        "legs": [
            {**leg, "id": 10**12 + index, "operation_id": "draft"}
            for index, leg in enumerate(legs)
        ],
    }


def impact(
    user_id: str,
    payload: dict[str, Any] | None,
    *,
    operation_id: str | None = None,
) -> dict[str, Any]:
    """Cosa cambia negli anni chiusi o dichiarati se si salva (o si toglie) un'operazione.

    `payload` e' il modulo (None per una cancellazione); `operation_id` l'operazione
    che si modifica o si toglie. Solo gli anni toccati che sono gia' chiusi: per
    quelli aperti il ricalcolo e' gia' la cosa vera.
    """
    declared = {y["year"]: y for y in registry_db.list_tax_years(user_id)}
    draft = _draft_operation(user_id, payload) if payload is not None else None
    touched: set[int] = set()
    if draft is not None:
        touched.add(engine.year_of(str(draft["at"])))
    if operation_id is not None:
        current = operations.require(user_id, operation_id)
        touched.add(engine.year_of(str(current["at"])))
    closed = sorted(year for year in touched if year in declared)
    if not closed:
        return {"years": []}
    before_outcome, before_context = compute(user_id)
    after_outcome, after_context = compute(user_id, without=operation_id, extra=draft)
    before_years = {row["year"]: row for row in _years(before_outcome, declared)}
    after_years = {row["year"]: row for row in _years(after_outcome, declared)}
    before_value = _value_tax(user_id, before_context, declared)
    after_value = _value_tax(user_id, after_context, declared)
    out = []
    for year in closed:
        lines = []
        for key, label in (
            ("income_eur", "Proventi"),
            ("net_eur", "Plusvalenze nette"),
            ("tax_estimate_eur", "Imposta stimata"),
        ):
            old = (before_years.get(year) or {}).get(key)
            new = (after_years.get(year) or {}).get(key)
            if old != new:
                lines.append({"label": label, "before": old, "after": new})
        old_rows = {
            r["container"]: r for r in (before_value.get(year) or {"rows": []})["rows"]
        }
        new_rows = {
            r["container"]: r for r in (after_value.get(year) or {"rows": []})["rows"]
        }
        for name in sorted(set(old_rows) | set(new_rows)):
            for key, label in (
                ("final_eur", f"Valore al 31/12 · {name}"),
                ("tax_eur", f"Imposta sul valore · {name}"),
            ):
                old = (old_rows.get(name) or {}).get(key)
                new = (new_rows.get(name) or {}).get(key)
                if old != new:
                    lines.append({"label": label, "before": old, "after": new})
        old_income = len(
            [e for e in before_outcome.effects if e.year == year and e.kind == "reward"]
        )
        new_income = len(
            [e for e in after_outcome.effects if e.year == year and e.kind == "reward"]
        )
        out.append(
            {
                "year": year,
                "origin": declared[year]["origin"],
                "changes": lines,
                "income_count": {"before": old_income, "after": new_income},
            }
        )
    return {"years": out}


def _csv_cell(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def export_year_csv(user_id: str, year: int) -> tuple[str, str]:
    """L'anno per il commercialista: cessioni, proventi e prospetto in un foglio."""
    detail = year_detail(user_id, year)
    headers = [
        "sezione",
        "data",
        "operazione",
        "dettaglio",
        "corrispettivo_eur",
        "costo_eur",
        "risultato_eur",
        "provento_eur",
        "contenitore",
        "giorni",
        "valore_iniziale_eur",
        "valore_finale_eur",
        "imposta_eur",
        "trattenuta_eur",
        "da_versare_eur",
        "riferimento",
    ]
    rows: list[list[Any]] = []

    def legs_text(item: dict[str, Any]) -> str:
        consumed = ", ".join(
            f"{c['asset']} {c['quantity']}"
            for c in item["consumed"]
            if c["role"] != "fee"
        )
        created = ", ".join(f"{c['asset']} {c['quantity']}" for c in item["created"])
        return " → ".join(part for part in (consumed, created) if part)

    for item in detail["disposals"]:
        rows.append(
            [
                "cessione",
                operations.local_day(item["at"]).isoformat(),
                item["kind"],
                legs_text(item)
                + (" · esclusa: " + str((item.get("exclusion") or {}).get("reason")))
                if item["excluded"]
                else legs_text(item),
                item["proceeds_eur"],
                item["cost_basis_eur"],
                item["result_eur"],
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                item["source_ref"] or item["operation_id"],
            ]
        )
    for item in detail["income"]:
        rows.append(
            [
                "provento",
                operations.local_day(item["at"]).isoformat(),
                item["subtype"] or item["kind"],
                ", ".join(f"{c['asset']} {c['quantity']}" for c in item["created"]),
                None,
                None,
                None,
                item["income_eur"],
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                item["source_ref"] or item["operation_id"],
            ]
        )
    for row in (detail.get("prospectus") or {}).get("rows", []):
        rows.append(
            [
                "imposta sul valore",
                row["start_day"],
                "contenitore",
                ", ".join(row["venues"]),
                None,
                None,
                None,
                None,
                row["container"],
                row["days"],
                row["initial_eur"],
                row["final_eur"],
                row["tax_eur"],
                row["withheld_eur"],
                row["due_eur"],
                None,
            ]
        )
    summary = detail.get("summary") or {}
    rows.append(
        [
            "totale",
            None,
            "anno",
            f"aliquota {round((summary.get('rate') or 0) * 100)}%",
            None,
            None,
            summary.get("net_eur"),
            summary.get("income_eur"),
            None,
            None,
            None,
            None,
            ((detail.get("prospectus") or {}).get("totals") or {}).get("tax_eur"),
            ((detail.get("prospectus") or {}).get("totals") or {}).get("withheld_eur"),
            ((detail.get("prospectus") or {}).get("totals") or {}).get("due_eur"),
            None,
        ]
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(headers)
    writer.writerows([_csv_cell(value) for value in row] for row in rows)
    return f"cripto-fisco-{year}.csv", _BOM + buffer.getvalue()
