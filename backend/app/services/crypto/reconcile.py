"""Letto e atteso: i saldi letti (o dichiarati) contro il saldo del registro.

E' la «verifica sullo stato effettivo» del piano (S4): ne' la chain ne' il
registro si correggono in silenzio. Per ogni venue con una lettura, rete e
asset:

- **letto** e' l'ultima fotografia, sommata su indirizzi e comparti;
- **atteso** e' il saldo del registro all'istante di quella lettura: un'operazione
  registrata dopo la lettura non conta finche' non si rilegge;
- la riga **torna** se le due quantita' coincidono; altrimenti e' **da
  spiegare** con un'operazione, una rettifica, o una nota («spiegata senza
  operazione») quando ha ragione il registro. La nota vale per la differenza
  che spiega: se la differenza cambia, la riga torna da spiegare.

Rete: un wallet EVM si confronta rete per rete; se il registro ha gambe senza
rete per quell'asset, il confronto si fa sulla venue intera. Exchange e venue
manuali non hanno rete.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.db import crypto as crypto_db
from app.db import crypto_registry as registry_db
from app.services import fx, identifier_masking
from app.services.crypto import operations
from app.services.crypto.valuation import price_of
from app.services.crypto.venues import format_quantity
from app.services.errors import ServiceError

_Key = tuple[str, str | None, str]
_TIMELINE = 6


def _instant(value: Any) -> datetime:
    return operations.parse_instant(str(value), allow_future=True)


class _Registry:
    """Il saldo del registro per chiave, a qualunque istante (cumulato)."""

    def __init__(self, user_id: str, key_of) -> None:
        self.times: dict[_Key, list[str]] = defaultdict(list)
        self.totals: dict[_Key, list[Decimal]] = defaultdict(list)
        running: dict[_Key, Decimal] = defaultdict(Decimal)
        for leg in registry_db.registry_legs(user_id):
            key = key_of(leg)
            if key is None:
                continue
            running[key] += Decimal(str(leg["quantity"]))
            self.times[key].append(str(leg["at"]))
            self.totals[key].append(running[key])

    def keys(self) -> set[_Key]:
        return set(self.times)

    def at(self, key: _Key, moment: datetime | None) -> Decimal:
        times = self.times.get(key)
        if not times:
            return Decimal(0)
        if moment is None:
            return self.totals[key][-1]
        index = bisect_right(times, operations.format_instant(moment))
        return self.totals[key][index - 1] if index else Decimal(0)


def _key_function(
    venues: dict[str, dict[str, Any]],
    read_networks: dict[str, set[str]],
    collapsed: set[tuple[str, str]],
):
    def key_of(row: dict[str, Any]) -> _Key | None:
        venue_id = str(row["venue_id"])
        venue = venues.get(venue_id)
        asset_id = row.get("asset_id")
        if venue is None or not asset_id:
            return None
        if venue["kind"] != "wallet":
            return (venue_id, None, str(asset_id))
        network = row.get("network") or None
        if network is None and len(read_networks.get(venue_id, ())) == 1:
            network = next(iter(read_networks[venue_id]))
        if (venue_id, str(asset_id)) in collapsed:
            network = None
        return (venue_id, network, str(asset_id))

    return key_of


def compare(user_id: str, *, timeline: bool = False) -> dict[str, Any]:
    venues = {v["id"]: v for v in crypto_db.list_venues(user_id) if not v["archived"]}
    assets = {a["id"]: a for a in crypto_db.list_assets()}
    latest = [
        row
        for row in crypto_db.latest_balances(user_id)
        if row.get("asset_id") and row["venue_id"] in venues
    ]
    read_networks: dict[str, set[str]] = defaultdict(set)
    for row in latest:
        if row.get("network"):
            read_networks[str(row["venue_id"])].add(str(row["network"]))
    # Le gambe senza rete di un wallet con piu' reti: quell'asset si confronta
    # sulla venue intera.
    collapsed: set[tuple[str, str]] = set()
    for leg in registry_db.registry_legs(user_id):
        venue = venues.get(str(leg["venue_id"]))
        if (
            venue
            and venue["kind"] == "wallet"
            and not leg.get("network")
            and len(read_networks.get(venue["id"], ())) != 1
        ):
            collapsed.add((venue["id"], str(leg["asset_id"])))
    key_of = _key_function(venues, read_networks, collapsed)
    registry = _Registry(user_id, key_of)

    read: dict[_Key, Decimal] = defaultdict(Decimal)
    observed: dict[_Key, datetime] = {}
    venue_observed: dict[str, datetime] = {}
    sources: dict[str, str] = {}
    for row in latest:
        key = key_of(row)
        if key is None:
            continue
        read[key] += Decimal(str(row["quantity"]))
        moment = _instant(row["observed_at"])
        observed[key] = max(observed.get(key, moment), moment)
        venue_observed[key[0]] = max(venue_observed.get(key[0], moment), moment)
        sources[key[0]] = str(row["source"])

    explanations = {
        (str(e["venue_id"]), e.get("network") or None, str(e["asset_id"])): e
        for e in registry_db.list_explanations(user_id)
    }
    rate = fx.get_rate("USD")
    usd_rate = float(rate["rate"]) if rate else None
    prices: dict[str, float | None] = {}

    keys = set(read) | {key for key in registry.keys() if key[0] in venue_observed}
    rows = []
    for key in keys:
        venue_id, network, asset_id = key
        venue = venues[venue_id]
        asset = assets.get(asset_id)
        if asset is None:
            continue
        readable = (
            venue["kind"] != "wallet"
            or network is None
            or network in read_networks.get(venue_id, set())
        )
        moment = observed.get(key) or venue_observed.get(venue_id)
        expected = registry.at(key, moment)
        current = read.get(key, Decimal(0))
        if current == 0 and expected == 0:
            continue
        difference = current - expected
        explanation = explanations.get(key)
        if not readable:
            status = "not_read"
        elif operations.same_quantity(current, expected):
            status = "ok"
        elif explanation and operations.same_quantity(
            Decimal(str(explanation["difference"])), difference
        ):
            status = "explained"
        else:
            status = "mismatch"
        if asset_id not in prices:
            prices[asset_id] = price_of(asset, usd_rate)["price_eur"]
        price = prices[asset_id]
        row: dict[str, Any] = {
            "venue_id": venue_id,
            "venue_name": venue["name"],
            "venue_kind": venue["kind"],
            "source": sources.get(venue_id),
            "network": network,
            "asset": operations._asset_summary(asset, asset_id),
            "read": format_quantity(current),
            "expected": format_quantity(expected),
            "difference": format_quantity(difference),
            "difference_eur": round(float(difference) * price, 2)
            if price is not None
            else None,
            "observed_at": moment.isoformat() if moment else None,
            "status": status,
            "explanation": (
                {
                    "note": explanation["note"],
                    "difference": explanation["difference"],
                    "created_at": explanation["created_at"],
                    "stale": status != "explained",
                }
                if explanation
                else None
            ),
            "since": None,
            "previous_ok": None,
            "first_mismatch_at": None,
            "timeline": [],
            "suggested_kind": None,
        }
        rows.append(row)

    if timeline:
        _add_timelines(user_id, rows, key_of, registry)
    for row in rows:
        if row["status"] in ("mismatch", "explained"):
            row["suggested_kind"] = (
                "reward" if Decimal(row["difference"]) > 0 else "fee"
            )
    rows.sort(
        key=lambda r: (
            {"mismatch": 0, "explained": 1, "not_read": 2, "ok": 3}[r["status"]],
            r["venue_name"].casefold(),
            r["network"] or "",
            r["asset"]["symbol"].casefold(),
        )
    )
    counts = defaultdict(int)
    for row in rows:
        counts[row["status"]] += 1
    compared = counts["ok"] + counts["mismatch"] + counts["explained"]
    return {
        "rows": rows,
        "summary": {
            "compared": compared,
            "ok": counts["ok"],
            "mismatch": counts["mismatch"],
            "explained": counts["explained"],
            "not_read": counts["not_read"],
            "registry_operations": registry_db.operation_count(user_id),
        },
    }


def _add_timelines(user_id: str, rows: list[dict[str, Any]], key_of, registry) -> None:
    """Da quando una differenza c'e': le fotografie giorno per giorno.

    Ogni giorno vale l'ultima fotografia di ogni saldo (indirizzo, comparto),
    come nell'andamento; l'atteso e' il registro all'ora dell'ultima lettura
    di quel giorno.
    """
    wanted = {(r["venue_id"], r["network"], r["asset"]["id"]): r for r in rows}
    if not wanted:
        return
    days: dict[_Key, dict[str, dict[tuple, tuple[Decimal, datetime]]]] = defaultdict(
        dict
    )
    for item in crypto_db.balance_history(user_id):
        key = key_of(item)
        if key not in wanted:
            continue
        sub = (
            item.get("address_id") or "",
            item.get("network") or "",
            item["compartment"],
        )
        days[key].setdefault(str(item["snapshot_day"]), {})[sub] = (
            Decimal(str(item["quantity"])),
            _instant(item["observed_at"]),
        )
    for key, row in wanted.items():
        state: dict[tuple, Decimal] = {}
        points = []
        for day in sorted(days.get(key, {})):
            moment = None
            for sub, (quantity, at) in days[key][day].items():
                state[sub] = quantity
                moment = max(moment, at) if moment else at
            total = sum(state.values(), Decimal(0))
            expected = registry.at(key, moment)
            points.append(
                {
                    "day": day,
                    "observed_at": moment.isoformat() if moment else None,
                    "read": format_quantity(total),
                    "expected": format_quantity(expected),
                    "difference": format_quantity(total - expected),
                    "ok": operations.same_quantity(total, expected),
                }
            )
        if not points:
            continue
        trailing = []
        for point in reversed(points):
            if point["ok"]:
                break
            trailing.append(point)
        if trailing and row["status"] != "ok":
            first = trailing[-1]
            row["since"] = first["day"]
            row["first_mismatch_at"] = first["observed_at"]
            before = (
                points[len(points) - len(trailing) - 1]
                if len(points) > len(trailing)
                else None
            )
            row["previous_ok"] = before["day"] if before else None
        compact = []
        for point in points:
            if compact and (compact[-1]["read"], compact[-1]["expected"]) == (
                point["read"],
                point["expected"],
            ):
                continue
            compact.append(point)
        if compact[-1]["day"] != points[-1]["day"]:
            compact.append(points[-1])
        row["timeline"] = compact[-_TIMELINE:]


def _find(user_id: str, venue_id: str, network: str | None, asset_id: str) -> dict:
    for row in compare(user_id, timeline=True)["rows"]:
        if (
            row["venue_id"] == venue_id
            and (row["network"] or None) == (network or None)
            and row["asset"]["id"] == asset_id
        ):
            return row
    raise ServiceError("Questa riga non c'è più fra letto e atteso: rileggi la pagina.")


def explain(
    user_id: str, venue_id: str, network: str | None, asset_id: str, note: str
) -> dict[str, Any]:
    """«Spiegata senza operazione»: la nota vale per la differenza di adesso."""
    text = str(note or "").strip()
    if not text:
        raise ServiceError("Scrivi perché la differenza non chiede un'operazione.")
    row = _find(user_id, venue_id, network, asset_id)
    if row["status"] == "ok":
        raise ServiceError("Questa riga torna già: non c'è niente da spiegare.")
    previous = (row.get("explanation") or {}).get("note")
    text = identifier_masking.restore(text, previous)
    registry_db.save_explanation(
        user_id,
        venue_id=venue_id,
        network=network or None,
        asset_id=asset_id,
        difference=row["difference"],
        note=text[:500],
    )
    return compare(user_id, timeline=True)


def reopen(
    user_id: str, venue_id: str, network: str | None, asset_id: str
) -> dict[str, Any]:
    registry_db.delete_explanation(
        user_id, venue_id=venue_id, network=network or None, asset_id=asset_id
    )
    return compare(user_id, timeline=True)


def compound(
    user_id: str,
    venue_id: str,
    keys: list[dict[str, Any]],
    at: Any,
    reason: str,
) -> dict[str, Any]:
    """La rettifica composta: piu' differenze della stessa venue in uno scambio.

    Cio' che e' sparito (letto meno dell'atteso) esce, cio' che e' comparso
    entra: uno scambio non rilevante a piu' gambe, in cui il costo delle monete
    sparite passa a quelle comparse. Il valore e' quello del giorno.
    """
    if len(keys) < 2:
        raise ServiceError("Scegli almeno due righe della stessa venue.")
    if not str(reason or "").strip():
        raise ServiceError("Scrivi il motivo: resta nel registro.")
    rows = {
        (r["network"] or None, r["asset"]["id"]): r
        for r in compare(user_id)["rows"]
        if r["venue_id"] == venue_id
    }
    legs = []
    for key in keys:
        row = rows.get((key.get("network") or None, str(key.get("asset_id") or "")))
        if row is None or row["status"] not in ("mismatch", "explained"):
            raise ServiceError(
                "Le righe scelte sono differenze da spiegare della stessa venue."
            )
        difference = Decimal(row["difference"])
        legs.append(
            {
                "venue_id": venue_id,
                "network": row["network"],
                "asset_id": row["asset"]["id"],
                "quantity": format_quantity(difference),
                "role": "in" if difference > 0 else "out",
            }
        )
    if not any(leg["role"] == "in" for leg in legs) or not any(
        leg["role"] == "out" for leg in legs
    ):
        raise ServiceError(
            "Una rettifica composta ha qualcosa che sparisce e qualcosa che compare: "
            "per differenze dello stesso verso usa la rettifica libera."
        )
    moment = operations.parse_instant(at)
    assets = {a["id"]: a for a in crypto_db.list_assets()}
    value = 0.0
    for leg in legs:
        if leg["role"] != "in":
            continue
        price = operations.eur_price_on(assets[leg["asset_id"]], moment.date())
        if price is None:
            value = None
            break
        value += float(Decimal(leg["quantity"])) * price
    return operations.create(
        user_id,
        {
            "kind": "swap",
            "subtype": "compound_adjustment",
            "at": operations.format_instant(moment),
            "legs": legs,
            "eur_value": round(value, 2) if value is not None else None,
            "relevance": "no",
            "relevance_note": "rettifica composta: ciò che è sparito cede il suo "
            "costo a ciò che è comparso",
            "reason": str(reason).strip(),
        },
    )
