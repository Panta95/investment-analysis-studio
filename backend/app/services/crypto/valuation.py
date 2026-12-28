"""Il valore attuale: quantita' x prezzo in dollari x cambio, asset per asset.

- La quantita' e' l'ultima fotografia di ogni venue: letta dalla chain o
  dall'exchange, o dichiarata a mano.
- Il prezzo e' quello corrente di CoinGecko, se e' piu' recente dell'ultima
  chiusura della serie in uso; altrimenti quella chiusura. Un asset con serie
  da CSV usa il CSV.
- La variazione «da ieri» confronta quel prezzo con la chiusura di ieri della
  serie in uso, cioe' il prezzo alle 00:00 UTC di oggi: il mercato non chiude
  mai, e «ieri» e' il giorno UTC precedente.
- Una posizione senza prezzo o senza cambio resta fuori dal totale con un
  avviso, mai stimata: e' la regola dei portafogli.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.db import crypto as crypto_db
from app.db.cache import get_current_quote, get_latest_price
from app.services import fx
from app.services.crypto import balances, checks, exchanges, networks, wallets
from app.services.crypto.prices import in_use, utc_today
from app.services.crypto.venues import format_quantity

#: Un prezzo corrente piu' vecchio di cosi' non e' piu' «di adesso».
_QUOTE_MAX_AGE = timedelta(hours=26)


def _parse_instant(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def price_of(asset: dict[str, Any], usd_rate: float | None) -> dict[str, Any]:
    """Il prezzo di un asset in dollari ed euro, con fonte, istante e base di ieri."""
    yesterday = (utc_today() - timedelta(days=1)).isoformat()
    if asset["kind"] == "fiat":
        currency = asset.get("fiat_currency")
        eur = 1.0 if currency == "EUR" else usd_rate
        return {
            "price_usd": (1 / usd_rate if currency == "EUR" and usd_rate else 1.0),
            "price_eur": eur,
            "source": "fiat",
            "at": None,
            "stale": False,
            "baseline_usd": None,
        }
    series = in_use(asset)
    close = get_latest_price(series.provider, series.symbol) if series else None
    previous = (
        get_latest_price(
            series.provider, series.symbol, until=utc_today() - timedelta(days=1)
        )
        if series
        else None
    )
    baseline = (
        float(previous["price"])
        if previous and str(previous["trade_date"]) == yesterday
        else None
    )
    price, source, at, stale = None, None, None, False
    if close:
        price = float(close["price"])
        source = series.provider if series else None
        at = f"{close['trade_date']}T23:59:59+00:00"
        stale = str(close["trade_date"]) < yesterday
    quote = (
        get_current_quote("coingecko", str(asset["coingecko_id"]))
        if asset.get("coingecko_id") and series and series.provider != "manual"
        else None
    )
    quoted_at = _parse_instant(quote.get("quoted_at")) if quote else None
    if quote and quoted_at and (at is None or quoted_at > _parse_instant(at)):
        price, source, at = (
            float(quote["price"]),
            "coingecko_current",
            quoted_at.isoformat(),
        )
        stale = datetime.now(UTC) - quoted_at > _QUOTE_MAX_AGE
    return {
        "price_usd": price,
        "price_eur": price * usd_rate if price is not None and usd_rate else None,
        "source": source,
        "at": at,
        "stale": stale,
        "baseline_usd": baseline,
    }


def _alert(
    code: str, message: str, level: str = "warning", **refs: Any
) -> dict[str, Any]:
    return {"code": code, "level": level, "message": message, **refs}


def compute(user_id: str) -> dict[str, Any]:
    """Venue, asset e totale dell'utente, con gli avvisi di cio' che manca."""
    rate = fx.get_rate("USD")
    usd_rate = float(rate["rate"]) if rate else None
    venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
    registry = {a["id"]: a for a in crypto_db.list_assets()}
    quantities: dict[str, Decimal] = defaultdict(Decimal)
    holdings: dict[str, list[dict[str, Any]]] = defaultdict(list)
    venue_day: dict[str, str] = {}
    for row in crypto_db.latest_balances(user_id):
        venue = venues.get(row["venue_id"])
        asset_id = row.get("asset_id")
        if venue is None or venue["archived"] or not asset_id:
            continue
        quantity = Decimal(str(row["quantity"]))
        day = str(row["snapshot_day"])
        venue_day[venue["id"]] = max(venue_day.get(venue["id"], day), day)
        if quantity == 0:
            continue
        quantities[asset_id] += quantity
        holdings[venue["id"]].append(
            {
                "asset_id": asset_id,
                "compartment": row["compartment"],
                "quantity": quantity,
                "source": row["source"],
                "observed_at": row["observed_at"],
                "address_id": row.get("address_id"),
                "network": row.get("network"),
            }
        )
    prices = {
        asset_id: price_of(registry[asset_id], usd_rate) for asset_id in quantities
    }

    def value(asset_id: str, quantity: Decimal) -> float | None:
        price = prices[asset_id]["price_eur"]
        return float(quantity) * price if price is not None else None

    total = sum(v for a, q in quantities.items() if (v := value(a, q)) is not None)
    asset_rows = []
    total_before = 0.0
    total_now_with_baseline = 0.0
    for asset_id, quantity in quantities.items():
        asset, price = registry[asset_id], prices[asset_id]
        current = value(asset_id, quantity)
        change = None
        if price["baseline_usd"] and price["price_usd"] and asset["kind"] != "fiat":
            change = price["price_usd"] / price["baseline_usd"] - 1
            if current is not None and usd_rate:
                total_before += float(quantity) * price["baseline_usd"] * usd_rate
                total_now_with_baseline += current
        asset_rows.append(
            {
                "asset": _asset_summary(asset),
                "quantity": format_quantity(quantity),
                "price_usd": price["price_usd"],
                "price_eur": price["price_eur"],
                "price_source": price["source"],
                "price_at": price["at"],
                "price_stale": price["stale"],
                "change_pct": change,
                "value_eur": current,
                "weight": current / total if current is not None and total else None,
                "venues": [
                    {
                        "venue_id": venue_id,
                        "venue_name": venues[venue_id]["name"],
                        "compartment": item["compartment"],
                        "quantity": format_quantity(item["quantity"]),
                        "value_eur": value(asset_id, item["quantity"]),
                        "source": item["source"],
                        "observed_at": item["observed_at"],
                        "network": item["network"],
                    }
                    for venue_id, items in holdings.items()
                    for item in items
                    if item["asset_id"] == asset_id
                ],
            }
        )
    asset_rows.sort(
        key=lambda row: (row["value_eur"] is None, -(row["value_eur"] or 0))
    )
    groups = _groups(asset_rows, registry, total, usd_rate)

    venue_rows = []
    custody = {"self": 0.0, "platform": 0.0}
    addresses: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for address in crypto_db.list_addresses(user_id):
        addresses[address["venue_id"]].append(wallets.describe(address))
    reads = defaultdict(list)
    for read in crypto_db.list_reads(user_id):
        reads[read["address_id"]].append(read)
    credentials = {c["venue_id"]: c for c in crypto_db.list_credentials(user_id)}
    # Il contratto (o mint, o denominazione) di un asset letto su una rete: la
    # moneta della rete non ne ha.
    contracts: dict[tuple[str, str], str] = {}
    for row in crypto_db.list_contracts():
        if (row["network"], row["contract"]) in networks.NATIVE_DENOMS:
            continue  # «uosmo» e' la moneta della catena, non un token
        contracts.setdefault(
            (str(row["asset_id"]), str(row["network"])), row["contract"]
        )
    for venue in venues.values():
        items = holdings.get(venue["id"], [])
        values = [value(item["asset_id"], item["quantity"]) for item in items]
        venue_value = sum(v for v in values if v is not None)
        if not venue["archived"]:
            custody[venue["custody"]] += venue_value
        venue_rows.append(
            {
                **venue,
                "value_eur": venue_value,
                "unpriced": sum(1 for v in values if v is None),
                "balances_day": venue_day.get(venue["id"]),
                "credential": exchanges.describe(credentials.get(venue["id"])),
                "addresses": [
                    {
                        **address,
                        "reads": [
                            _read_summary(r) for r in reads.get(address["id"], [])
                        ],
                    }
                    for address in addresses.get(venue["id"], [])
                ],
                "holdings": [
                    {
                        "asset": _asset_summary(registry[item["asset_id"]]),
                        "compartment": item["compartment"],
                        "quantity": format_quantity(item["quantity"]),
                        "price_eur": prices[item["asset_id"]]["price_eur"],
                        "value_eur": v,
                        "source": item["source"],
                        "observed_at": item["observed_at"],
                        "address_id": item["address_id"],
                        "network": item["network"],
                        "contract": contracts.get(
                            (str(item["asset_id"]), str(item["network"]))
                        )
                        if item["network"]
                        else None,
                    }
                    for item, v in zip(items, values, strict=True)
                ],
            }
        )
    venue_rows.sort(
        key=lambda row: (row["archived"], -row["value_eur"], row["name"].lower())
    )

    alerts = _alerts(asset_rows, registry, quantities, usd_rate)
    alerts += balances.read_alerts(user_id)
    price_times = [
        row["price_at"]
        for row in asset_rows
        if row["price_source"] == "coingecko_current"
    ]
    stable = sum(
        row["value_eur"] or 0
        for row in asset_rows
        if row["asset"]["kind"] in ("stablecoin", "fiat")
    )
    return {
        "total_eur": total,
        "total_usd": total / usd_rate if usd_rate else None,
        "usd_rate": usd_rate,
        "usd_rate_date": rate.get("rate_date") if rate else None,
        "change_eur": total_now_with_baseline - total_before if total_before else None,
        "change_pct": total_now_with_baseline / total_before - 1
        if total_before
        else None,
        "custody": custody,
        "stable_eur": stable,
        "assets_total": len(asset_rows),
        "assets_priced": sum(1 for row in asset_rows if row["value_eur"] is not None),
        "venues_total": sum(1 for v in venue_rows if not v["archived"]),
        "balances_day": max(venue_day.values()) if venue_day else None,
        "prices_at": max(price_times) if price_times else None,
        "assets": asset_rows,
        "groups": groups,
        "venues": venue_rows,
        "alerts": alerts,
    }


def _groups(
    rows: list[dict[str, Any]],
    registry: dict[str, dict[str, Any]],
    total: float,
    usd_rate: float | None,
) -> list[dict[str, Any]]:
    """Gli asset sommati alla loro moneta base: wstETH e rETH con ETH.

    La quantita' equivalente e' il valore diviso il prezzo della base (1
    wstETH non e' 1 ETH); chi non ha prezzo resta fuori dal valore e
    dall'equivalente. Solo un modo di raggruppare: il totale non cambia.
    """
    members: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        asset_id = row["asset"]["id"]
        base_id = registry[asset_id].get("underlying_asset_id")
        members[base_id if base_id in registry else asset_id].append(row)
    groups = []
    for base_id, items in members.items():
        base = registry[base_id]
        priced = [row["value_eur"] for row in items if row["value_eur"] is not None]
        value = sum(priced) if priced else None
        own = len(items) == 1 and items[0]["asset"]["id"] == base_id
        price = items[0]["price_eur"] if own else price_of(base, usd_rate)["price_eur"]
        equivalent: str | None = None
        if own:
            equivalent = items[0]["quantity"]
        elif value is not None and price:
            equivalent = format_quantity(Decimal(str(value / price)))
        groups.append(
            {
                "asset": _asset_summary(base),
                "asset_ids": [row["asset"]["id"] for row in items],
                "quantity_equivalent": equivalent,
                "price_eur": price,
                "value_eur": value,
                "weight": value / total if value is not None and total else None,
                "unpriced": len(items) - len(priced),
            }
        )
    groups.sort(
        key=lambda group: (group["value_eur"] is None, -(group["value_eur"] or 0))
    )
    return groups


def _alerts(rows, registry, quantities, usd_rate) -> list[dict[str, Any]]:
    alerts = []
    if usd_rate is None:
        alerts.append(
            _alert(
                "crypto.fx_missing",
                "Manca il cambio dollaro/euro: le cripto restano fuori dal totale. "
                "Aggiorna i prezzi.",
            )
        )
    for row in rows:
        asset = row["asset"]
        if row["price_usd"] is None:
            alerts.append(
                _alert(
                    "crypto.price_missing",
                    f"{asset['symbol']} non ha un prezzo: {row['quantity']} {asset['symbol']} "
                    "restano fuori dal totale.",
                    asset_id=asset["id"],
                )
            )
        elif row["price_stale"]:
            alerts.append(
                _alert(
                    "crypto.price_stale",
                    f"Il prezzo di {asset['symbol']} è del {str(row['price_at'])[:10]}: aggiorna i prezzi.",
                    level="info",
                    asset_id=asset["id"],
                )
            )
    for asset_id in quantities:
        check = checks.compare(registry[asset_id])
        symbol = registry[asset_id]["symbol"]
        if check["status"] == "diverge":
            alerts.append(
                _alert(
                    "crypto.series_diverge",
                    f"{symbol}: le due fonti dei prezzi divergono da {check['streak']} giorni "
                    f"(scarto {check['gap'] * 100:+.1f} %).",
                    asset_id=asset_id,
                )
            )
        ratio = check.get("ratio") or {}
        last_jump = ratio.get("last_jump")
        if last_jump and last_jump >= (utc_today() - timedelta(days=7)).isoformat():
            alerts.append(
                _alert(
                    "crypto.ratio_jump",
                    f"{symbol}: il rapporto con {ratio['reference_symbol']} è saltato il "
                    f"{last_jump}. Controlla le serie in «Asset e prezzi».",
                    asset_id=asset_id,
                )
            )
    return alerts


def _read_summary(read: dict[str, Any]) -> dict[str, Any]:
    return {
        key: read.get(key)
        for key in (
            "network",
            "status",
            "provider",
            "block",
            "attempted_at",
            "ok_at",
            "error_code",
            "message",
            "detail",
        )
    }


def _asset_summary(asset: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": asset["id"],
        "symbol": asset["symbol"],
        "name": asset["name"],
        "kind": asset["kind"],
        "coingecko_id": asset.get("coingecko_id"),
        "has_logo": asset.get("has_logo", False),
    }
