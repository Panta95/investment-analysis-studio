"""«Verifica saldi»: legge i wallet dalle chain e ne salva la fotografia.

Per ogni indirizzo e ogni rete una lettura a se', con il suo esito in
crypto_reads. Le regole (docs/technical/cripto.md §2):

- un fornitore che non risponde e' un errore della lettura, non un saldo a
  zero: non si scrive niente, e la fotografia precedente resta e invecchia;
- una lettura riuscita scrive la fotografia del giorno UTC per quell'indirizzo
  e quella rete; un saldo che c'era e non c'e' piu' diventa zero. Un token il
  cui `balanceOf` non risponde non diventa zero: resta l'ultimo letto;
- conta solo l'anagrafica. Un token trovato e non riconosciuto si salva con il
  contratto come chiave grezza, resta fuori dal valore e compare fra i token
  «da riconoscere» finche' l'utente non lo aggiunge, lo associa o lo ignora;
- la moneta di una rete (BTC, ETH, BNB, CRO, SOL, ATOM, OSMO) entra in
  anagrafica da sola la prima volta che un saldo la trova: senza, il saldo
  piu' ovvio resterebbe fuori dal valore;
- una venue manuale collegata a un indirizzo (giro C2b) ha ancora i saldi
  dichiarati: la prima lettura riuscita li azzera, e da li' contano i letti.
"""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any

from app.core.diagnostics import diagnostics
from app.db import crypto as crypto_db
from app.db.timestamps import utc_now_iso
from app.services.crypto import assets as crypto_assets
from app.services.crypto import coingecko, exchanges, networks, wallets
from app.services.crypto.prices import utc_today
from app.services.crypto.readers import bitcoin, cosmos, evm, solana
from app.services.crypto.venues import format_quantity
from app.services.download_activity import download_activity
from app.services.errors import NotFoundError, ServiceError
from app.services.provider_contract import ProviderFailure, provider_error_code

#: Ricerche su CoinGecko per contratto in una verifica: il piano Demo ha
#: 10.000 chiamate al mese, e un indirizzo pieno di spam non deve consumarle.
#: Lo stesso tetto vale per le denom trace dei token IBC fuori dal registry.
_LOOKUPS_PER_READ = 10
#: Il fornitore di ogni famiglia, per la Diagnostica.
_PROVIDERS = {
    "bitcoin": "esplora",
    "evm": "evm_rpc",
    "solana": "solana_rpc",
    "cosmos": "cosmos_lcd",
}
#: Nomi da token di spam: un indirizzo web o un invito a «riscattare».
_SPAM = re.compile(
    r"https?://|www\W|\.(com|xyz|io|org|net|cfd|top|app|gift|farm|world|site|club|live)\b"
    r"|discord|telegram|t\.me/|claim|reward|airdrop|visit|bonus|voucher|gift",
    re.IGNORECASE,
)


def looks_like_spam(symbol: str | None, name: str | None) -> bool:
    return bool(_SPAM.search(f"{symbol or ''} {name or ''}"))


# ------------------------------------------------------------------ lettura


def read(user_id: str, venue_id: str | None = None) -> dict[str, Any]:
    """Rilegge wallet ed exchange dell'utente (o uno solo) e salva le fotografie."""
    venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
    if venue_id is not None:
        venue = venues.get(venue_id)
        if venue is None:
            raise NotFoundError("Venue non trovata.")
        if venue["kind"] not in ("wallet", "exchange"):
            raise ServiceError("Questa venue non ha un lettore: i saldi si dichiarano.")
    accounts = [
        venue
        for venue in venues.values()
        if venue["kind"] == "exchange"
        and not venue["archived"]
        and (venue_id is None or venue["id"] == venue_id)
    ]
    plans = [
        (venues[address["venue_id"]], address, network)
        for address in crypto_db.list_addresses(user_id)
        if address["venue_id"] in venues
        and (venue_id is None or address["venue_id"] == venue_id)
        and not venues[address["venue_id"]]["archived"]
        for network in (
            [networks.BITCOIN]
            if address["family"] == "bitcoin"
            else address["networks"]
        )
    ]
    if any(network != networks.BITCOIN for _, _, network in plans):
        # Gli asset aggiunti al giro C1 non avevano ancora i loro contratti.
        crypto_assets.ensure_contracts()
    budget = {"lookups": _LOOKUPS_PER_READ}
    results = []
    with download_activity.batch(len(plans) + len(accounts)) as step:
        for venue in accounts:
            results.append(exchanges.read_venue(user_id, venue))
            step()
        for venue, address, network in plans:
            results.append(_read_one(user_id, venue, address, network, budget))
            step()
    return {
        "reads": results,
        "ok": sum(1 for r in results if r["status"] == "ok"),
        "failed": sum(1 for r in results if r["status"] == "error"),
    }


def _read_one(
    user_id: str,
    venue: dict[str, Any],
    address: dict[str, Any],
    network: str,
    budget: dict[str, int],
) -> dict[str, Any]:
    label = f"{venue['name']} · {networks.NETWORK_LABELS.get(network, network)}"
    outcome = {
        "venue_id": venue["id"],
        "address_id": address["id"],
        "network": network,
    }
    family = address["family"]
    try:
        with download_activity.track("crypto_balances", label=label):
            if family == "bitcoin":
                result = _read_bitcoin(user_id, venue, address)
            elif family == "solana":
                result = _read_solana(user_id, venue, address, budget)
            elif family == "cosmos":
                result = _read_cosmos(user_id, venue, address, network, budget)
            else:
                result = _read_evm(user_id, venue, address, network, budget)
    except ProviderFailure as exc:
        code = provider_error_code(exc)
        diagnostics.emit(
            "provider.failed",
            level="WARNING",
            provider=_PROVIDERS.get(family, "evm_rpc"),
            symbol=network,
            exc=exc,
        )
        crypto_db.save_read(
            address["id"],
            network,
            ok=False,
            provider=None,
            error_code=code,
            message=str(exc),
        )
        return {**outcome, "status": "error", "error_code": code, "message": str(exc)}
    return {**outcome, "status": "ok", **result}


def _native_asset(user_id: str, coingecko_id: str) -> dict[str, Any]:
    """La moneta della rete in anagrafica; la si aggiunge se manca."""
    asset = crypto_db.find_asset(coingecko_id=coingecko_id)
    if asset is not None:
        return asset
    try:
        return crypto_assets.add(
            user_id, coingecko_id=coingecko_id, fiat_currency=None
        )["asset"]
    except ServiceError as exc:
        # Il saldo si e' letto: senza anagrafica resta da riconoscere.
        raise _NoAsset(str(exc)) from exc


class _NoAsset(Exception):
    pass


def _snapshot(
    user_id: str,
    venue: dict[str, Any],
    address: dict[str, Any],
    network: str,
    rows: dict[tuple[str | None, str | None], Decimal],
    *,
    block: str | None,
    keep: set[str] = frozenset(),  # type: ignore[assignment]
) -> None:
    """La fotografia di oggi di (indirizzo, rete), con gli zeri dei saldi spariti.

    `rows` va da (asset_id, raw_key) alla quantita'; `keep` sono le chiavi da
    non azzerare anche se mancano (token che non hanno risposto).
    """
    present = {asset_id or raw_key for asset_id, raw_key in rows}
    clean = [
        {
            "asset_id": asset_id,
            "raw_key": raw_key,
            "compartment": "available",
            "quantity": format_quantity(quantity),
        }
        for (asset_id, raw_key), quantity in rows.items()
    ]
    for previous in crypto_db.latest_balances(user_id):
        if (
            previous.get("address_id") != address["id"]
            or previous.get("network") != network
        ):
            continue
        key = previous.get("asset_id") or previous.get("raw_key")
        if key in present or key in keep or Decimal(str(previous["quantity"])) == 0:
            continue
        clean.append(
            {
                "asset_id": previous.get("asset_id"),
                "raw_key": previous.get("raw_key"),
                "compartment": previous["compartment"],
                "quantity": "0",
            }
        )
    crypto_db.write_balances(
        user_id,
        venue["id"],
        clean,
        source="chain",
        snapshot_day=utc_today().isoformat(),
        observed_at=utc_now_iso(),
        address_id=address["id"],
        network=network,
        block=block,
    )
    _retire_declared(user_id, venue)


def _retire_declared(user_id: str, venue: dict[str, Any]) -> None:
    """I saldi dichiarati di una venue manuale diventata wallet vanno a zero.

    Restano nella storia fino a ieri; da oggi contano i saldi letti. Senza, il
    valore li sommerebbe a quelli letti.
    """
    zeros = [
        {
            "asset_id": row.get("asset_id"),
            "raw_key": row.get("raw_key"),
            "compartment": row["compartment"],
            "quantity": "0",
        }
        for row in crypto_db.latest_balances(user_id)
        if row["venue_id"] == venue["id"]
        and not row.get("address_id")
        and Decimal(str(row["quantity"])) != 0
    ]
    if zeros:
        crypto_db.write_balances(
            user_id,
            venue["id"],
            zeros,
            source="manual",
            snapshot_day=utc_today().isoformat(),
            observed_at=utc_now_iso(),
        )


def _read_bitcoin(
    user_id: str, venue: dict[str, Any], address: dict[str, Any]
) -> dict[str, Any]:
    outcome = bitcoin.read_xpub(address["value"], address["account_type"])
    rows: dict[tuple[str | None, str | None], Decimal] = {}
    if outcome.satoshi or _had_balance(user_id, address["id"], networks.BITCOIN):
        try:
            asset = _native_asset(user_id, networks.BITCOIN_COINGECKO_ID)
            rows[(asset["id"], None)] = outcome.quantity
        except _NoAsset:
            rows[(None, "native")] = outcome.quantity
    _snapshot(user_id, venue, address, networks.BITCOIN, rows, block=outcome.block)
    detail = outcome.detail()
    crypto_db.save_read(
        address["id"],
        networks.BITCOIN,
        ok=True,
        provider=outcome.provider,
        block=outcome.block,
        detail=detail,
    )
    return {"provider": outcome.provider, "block": outcome.block, "detail": detail}


def _had_balance(user_id: str, address_id: str, network: str) -> bool:
    return any(
        row.get("address_id") == address_id
        and row.get("network") == network
        and Decimal(str(row["quantity"])) != 0
        for row in crypto_db.latest_balances(user_id)
    )


def _read_evm(
    user_id: str,
    venue: dict[str, Any],
    address: dict[str, Any],
    network: str,
    budget: dict[str, int],
) -> dict[str, Any]:
    current = networks.network(network)
    registry = crypto_db.contracts_on(network)
    known_tokens = crypto_db.get_tokens(network)
    ignored = {c for n, c in crypto_db.ignored_tokens(user_id) if n == network}
    previous_raw = {
        str(row["raw_key"])
        for row in crypto_db.latest_balances(user_id)
        if row.get("address_id") == address["id"]
        and row.get("network") == network
        and row.get("raw_key")
        and row["raw_key"] != "native"
    }

    discovery: dict[str, Any] = {"status": "unavailable"}
    discovered: set[str] = set()
    if networks.indexer(network) is not None:
        try:
            found = evm.discover_tokens(address["value"], network)
        except ProviderFailure as exc:
            discovery = {"status": "error", "message": str(exc)}
        else:
            discovery = {"status": "ok", "provider": networks.indexer(network).label}
            for token in found:
                crypto_db.upsert_token(
                    network,
                    token["contract"],
                    symbol=token["symbol"],
                    name=token["name"],
                    decimals=token["decimals"],
                )
                discovered.add(token["contract"])
            known_tokens = crypto_db.get_tokens(network)

    decimals: dict[str, int] = {c: int(r["decimals"]) for c, r in registry.items()}
    for contract in (discovered | previous_raw) - set(registry) - ignored:
        token = known_tokens.get(contract)
        if token and token.get("decimals") is not None:
            decimals[contract] = int(token["decimals"])
    outcome = evm.read_balances(address["value"], network, decimals)

    rows: dict[tuple[str | None, str | None], Decimal] = defaultdict(Decimal)
    if outcome.native or _had_native(
        user_id, address["id"], network, current.native_coingecko_id
    ):
        try:
            asset = _native_asset(user_id, current.native_coingecko_id)
            rows[(asset["id"], None)] += outcome.native
        except _NoAsset:
            rows[(None, "native")] += outcome.native
    unknown_with_balance = []
    for contract, quantity in outcome.tokens.items():
        if contract in registry:
            # Due contratti dello stesso asset sulla stessa rete si sommano.
            rows[(registry[contract]["asset_id"], None)] += quantity
        elif quantity:
            rows[(None, contract)] += quantity
            unknown_with_balance.append(contract)
    keep = {registry[c]["asset_id"] for c in outcome.failed if c in registry} | {
        c for c in outcome.failed if c not in registry
    }
    _snapshot(
        user_id, venue, address, network, dict(rows), block=outcome.block, keep=keep
    )
    _look_up(network, unknown_with_balance, budget)
    detail = {
        "discovery": discovery,
        "unrecognized": len(unknown_with_balance),
        "failed": outcome.failed,
    }
    message = None
    # Solo gli asset in anagrafica: un token di spam che non risponde non conta.
    failed_known = [c for c in outcome.failed if c in registry]
    if discovery["status"] == "error":
        message = f"Token nuovi non cercati: {discovery['message']}"
    elif failed_known:
        message = (
            f"{len(failed_known)} asset non hanno risposto: resta l'ultimo saldo letto."
        )
    crypto_db.save_read(
        address["id"],
        network,
        ok=True,
        provider=outcome.provider,
        block=outcome.block,
        message=message,
        detail=detail,
    )
    return {
        "provider": outcome.provider,
        "block": outcome.block,
        "message": message,
        "detail": detail,
    }


def _had_native(
    user_id: str, address_id: str, network: str, native_coingecko_id: str
) -> bool:
    native = crypto_db.find_asset(coingecko_id=native_coingecko_id)
    return any(
        row.get("address_id") == address_id
        and row.get("network") == network
        and (
            (native and row.get("asset_id") == native["id"])
            or row.get("raw_key") == "native"
        )
        and Decimal(str(row["quantity"])) != 0
        for row in crypto_db.latest_balances(user_id)
    )


def _read_solana(
    user_id: str,
    venue: dict[str, Any],
    address: dict[str, Any],
    budget: dict[str, int],
) -> dict[str, Any]:
    """SOL e token: il JSON-RPC li elenca tutti, con i decimali del mint."""
    network = networks.SOLANA.id
    registry = crypto_db.contracts_on(network)
    ignored = {c for n, c in crypto_db.ignored_tokens(user_id) if n == network}
    outcome = solana.read_balances(address["value"])
    rows: dict[tuple[str | None, str | None], Decimal] = defaultdict(Decimal)
    if outcome.native or _had_native(
        user_id, address["id"], network, networks.SOLANA.native_coingecko_id
    ):
        try:
            asset = _native_asset(user_id, networks.SOLANA.native_coingecko_id)
            rows[(asset["id"], None)] += outcome.native
        except _NoAsset:
            rows[(None, "native")] += outcome.native
    unknown_with_balance = []
    for mint, (quantity, decimals) in outcome.tokens.items():
        if mint in registry:
            rows[(registry[mint]["asset_id"], None)] += quantity
            continue
        if not quantity or mint in ignored:
            continue
        crypto_db.upsert_token(network, mint, symbol=None, name=None, decimals=decimals)
        rows[(None, mint)] += quantity
        unknown_with_balance.append(mint)
    _snapshot(user_id, venue, address, network, dict(rows), block=outcome.slot)
    _look_up(network, unknown_with_balance, budget)
    detail = {"unrecognized": len(unknown_with_balance), "tokens": len(outcome.tokens)}
    crypto_db.save_read(
        address["id"],
        network,
        ok=True,
        provider=outcome.provider,
        block=outcome.slot,
        detail=detail,
    )
    return {"provider": outcome.provider, "block": outcome.slot, "detail": detail}


def _read_cosmos(
    user_id: str,
    venue: dict[str, Any],
    address: dict[str, Any],
    network: str,
    budget: dict[str, int],
) -> dict[str, Any]:
    """I saldi bancari di una catena Cosmos; chi e' un token lo dice il registry.

    La moneta della catena viene dal catalogo; un token in anagrafica dal suo
    contratto (la denominazione); un token che il chain-registry lega a un id
    CoinGecko gia' in anagrafica diventa un contratto di quell'asset, con la
    fonte «chain_registry». Il resto e' da riconoscere: con i decimali del
    registry se li ha, altrimenti con la quantita' grezza.
    """
    chain = networks.cosmos_chain(network)
    contracts = crypto_db.contracts_on(network)
    ignored = {c for n, c in crypto_db.ignored_tokens(user_id) if n == network}
    outcome = cosmos.read_balances(address["value"])
    message = None
    try:
        registry = cosmos.registry_assets(network)
    except ProviderFailure as exc:
        registry = {}
        message = f"Token nuovi non riconosciuti: {exc}"
    by_coingecko = {
        a["coingecko_id"]: a for a in crypto_db.list_assets() if a.get("coingecko_id")
    }
    tokens = crypto_db.get_tokens(network)
    rows: dict[tuple[str | None, str | None], Decimal] = defaultdict(Decimal)
    native_raw = outcome.balances.pop(chain.native_denom, 0)
    if native_raw or _had_native(
        user_id, address["id"], network, chain.native_coingecko_id
    ):
        quantity = Decimal(native_raw).scaleb(-chain.native_decimals)
        try:
            asset = _native_asset(user_id, chain.native_coingecko_id)
            rows[(asset["id"], None)] += quantity
        except _NoAsset:
            rows[(None, "native")] += quantity
    unknown_with_balance = []
    for denom, raw in outcome.balances.items():
        known = contracts.get(denom)
        info = registry.get(denom)
        if known is None and info and info["decimals"] is not None:
            asset = by_coingecko.get(info["coingecko_id"] or "")
            if asset is not None:
                crypto_db.save_contracts(
                    asset["id"],
                    [
                        {
                            "network": network,
                            "contract": denom,
                            "decimals": info["decimals"],
                        }
                    ],
                    source="chain_registry",
                )
                known = {"asset_id": asset["id"], "decimals": info["decimals"]}
                contracts[denom] = known
        if known is not None:
            rows[(known["asset_id"], None)] += Decimal(raw).scaleb(
                -int(known["decimals"])
            )
            continue
        if not raw or denom in ignored:
            continue
        token = tokens.get(denom) or {}
        name = info["name"] if info else token.get("name")
        if not info and not name and denom.startswith("ibc/") and budget["lookups"] > 0:
            # Da dove viene: descrive il token, non lo riconosce.
            budget["lookups"] -= 1
            try:
                trace = cosmos.denom_trace(network, denom)
            except ProviderFailure:
                trace = None
            if trace:
                name = f"{trace['base']} via {trace['path']}"[:120]
        decimals = info["decimals"] if info else token.get("decimals")
        crypto_db.upsert_token(
            network,
            denom,
            symbol=info["symbol"] if info else None,
            name=name,
            decimals=decimals,
        )
        if info and not token.get("looked_up_at"):
            crypto_db.set_token_lookup(network, denom, info["coingecko_id"])
        quantity = (
            Decimal(raw).scaleb(-int(decimals))
            if decimals is not None
            else Decimal(raw)
        )
        rows[(None, denom)] += quantity
        unknown_with_balance.append(denom)
    _snapshot(user_id, venue, address, network, dict(rows), block=outcome.height)
    detail = {
        "unrecognized": len(unknown_with_balance),
        "registry": "error" if message else "ok",
    }
    crypto_db.save_read(
        address["id"],
        network,
        ok=True,
        provider=outcome.provider,
        block=outcome.height,
        message=message,
        detail=detail,
    )
    return {
        "provider": outcome.provider,
        "block": outcome.height,
        "message": message,
        "detail": detail,
    }


def _look_up(network: str, contracts: list[str], budget: dict[str, int]) -> None:
    """Chiede a CoinGecko chi e' un token nuovo, una volta sola per contratto."""
    platform = next(p for p, n in networks.PLATFORM_TO_NETWORK.items() if n == network)
    tokens = crypto_db.get_tokens(network)
    for contract in contracts:
        token = tokens.get(contract)
        if token is None or token.get("looked_up_at") or budget["lookups"] <= 0:
            continue
        if looks_like_spam(token.get("symbol"), token.get("name")):
            continue
        budget["lookups"] -= 1
        try:
            coin_id = coingecko.coin_by_contract(platform, contract)
        except ProviderFailure:
            budget["lookups"] = 0
            return
        crypto_db.set_token_lookup(network, contract, coin_id)


# ------------------------------------------------------------------ verifiche


def checks(user_id: str) -> dict[str, Any]:
    """Esito delle letture, per indirizzo e rete, e token da riconoscere."""
    venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
    addresses = {a["id"]: a for a in crypto_db.list_addresses(user_id)}
    reads = {(r["address_id"], r["network"]): r for r in crypto_db.list_reads(user_id)}
    rows = []
    for address in addresses.values():
        venue = venues.get(address["venue_id"])
        if venue is None:
            continue
        public = wallets.describe(address)
        for network in public["networks"]:
            read = reads.get((address["id"], network))
            rows.append(
                {
                    "venue_id": venue["id"],
                    "venue_name": venue["name"],
                    "archived": venue["archived"],
                    "address": public,
                    "network": network,
                    "network_label": networks.NETWORK_LABELS.get(network, network),
                    "indexer": _indexer_label(network),
                    "status": read["status"] if read else "never",
                    "provider": read.get("provider") if read else None,
                    "block": read.get("block") if read else None,
                    "attempted_at": read.get("attempted_at") if read else None,
                    "ok_at": read.get("ok_at") if read else None,
                    "error_code": read.get("error_code") if read else None,
                    "message": read.get("message") if read else None,
                    "detail": read.get("detail") if read else None,
                }
            )
    tokens, ignored = unrecognized(user_id, venues, addresses)
    credentials = {c["venue_id"]: c for c in crypto_db.list_credentials(user_id)}
    exchange_rows = [
        {
            "venue_id": venue["id"],
            "venue_name": venue["name"],
            "archived": venue["archived"],
            **(exchanges.describe(credentials.get(venue["id"])) or {"status": "never"}),
        }
        for venue in venues.values()
        if venue["kind"] == "exchange"
    ]
    return {
        "reads": rows,
        "exchanges": exchange_rows,
        "tickers": exchanges.unrecognized(user_id),
        "tokens": tokens,
        "ignored": ignored,
        "networks": [
            *(
                {
                    "id": n.id,
                    "label": n.label,
                    "rpc": networks.host(networks.rpc_url(n.id)),
                    "indexer": _indexer_label(n.id),
                }
                for n in networks.EVM_NETWORKS.values()
            ),
            {
                "id": networks.SOLANA.id,
                "label": networks.SOLANA.label,
                "rpc": networks.host(networks.solana_rpc_url()),
                "indexer": None,
            },
            *(
                {
                    "id": c.id,
                    "label": c.label,
                    "rpc": networks.host(networks.cosmos_lcd_url(c.id)),
                    "indexer": None,
                }
                for c in networks.COSMOS_CHAINS.values()
            ),
        ],
    }


def _indexer_label(network: str) -> str | None:
    if network not in networks.EVM_NETWORKS:
        return None
    found = networks.indexer(network)
    return found.label if found else None


def unrecognized(
    user_id: str,
    venues: dict[str, dict[str, Any]] | None = None,
    addresses: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """I token con un saldo e fuori anagrafica: da riconoscere, e ignorati."""
    venues = venues or {v["id"]: v for v in crypto_db.list_venues(user_id)}
    addresses = addresses or {a["id"]: a for a in crypto_db.list_addresses(user_id)}
    ignored_keys = crypto_db.ignored_tokens(user_id)
    registry_by_network: dict[str, dict[str, Any]] = {}
    tokens_by_network: dict[str, dict[str, Any]] = {}
    by_coingecko = {
        a["coingecko_id"]: a for a in crypto_db.list_assets() if a.get("coingecko_id")
    }
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in crypto_db.latest_balances(user_id):
        network, contract = row.get("network"), row.get("raw_key")
        # «native»: la moneta della rete non e' entrata in anagrafica perche'
        # CoinGecko non rispondeva; la prossima lettura riprova da sola.
        if not network or not contract or contract == "native" or row.get("asset_id"):
            continue
        quantity = Decimal(str(row["quantity"]))
        venue = venues.get(row["venue_id"])
        if quantity == 0 or venue is None or venue["archived"]:
            continue
        if network not in registry_by_network:
            registry_by_network[network] = (
                crypto_db.contracts_on(network) if network != networks.BITCOIN else {}
            )
            tokens_by_network[network] = (
                crypto_db.get_tokens(network) if network != networks.BITCOIN else {}
            )
        if contract in registry_by_network[network]:
            continue  # riconosciuto dopo l'ultima lettura: conta dalla prossima
        token = tokens_by_network[network].get(contract) or {}
        key = (network, contract)
        entry = grouped.setdefault(
            key,
            {
                "network": network,
                "network_label": networks.NETWORK_LABELS.get(network, network),
                "contract": contract,
                "symbol": token.get("symbol"),
                "name": token.get("name"),
                "decimals": token.get("decimals"),
                # Un token Cosmos fuori dal registry: decimali ignoti, la
                # quantita' e' quella grezza della catena.
                "raw_quantity": token.get("decimals") is None,
                "spam": looks_like_spam(token.get("symbol"), token.get("name")),
                "coingecko_id": token.get("coingecko_id") or None,
                "looked_up": bool(token.get("looked_up_at")),
                "asset_id": None,
                "quantity": Decimal(0),
                "where": [],
                "ignored": key in ignored_keys,
            },
        )
        suggested = (
            by_coingecko.get(entry["coingecko_id"]) if entry["coingecko_id"] else None
        )
        entry["asset_id"] = suggested["id"] if suggested else None
        entry["quantity"] += quantity
        address = addresses.get(row.get("address_id") or "")
        entry["where"].append(
            {
                "venue_id": venue["id"],
                "venue_name": venue["name"],
                "address": address["value"] if address else None,
                "observed_at": row["observed_at"],
            }
        )
    # Un token ignorato non si legge piu': dopo la prima verifica non ha un saldo,
    # ma resta nell'elenco degli ignorati per poterlo ripristinare.
    for network, contract in ignored_keys - set(grouped):
        token = crypto_db.get_token(network, contract) or {}
        grouped[(network, contract)] = {
            "network": network,
            "network_label": networks.NETWORK_LABELS.get(network, network),
            "contract": contract,
            "symbol": token.get("symbol"),
            "name": token.get("name"),
            "decimals": token.get("decimals"),
            "raw_quantity": token.get("decimals") is None,
            "spam": looks_like_spam(token.get("symbol"), token.get("name")),
            "coingecko_id": token.get("coingecko_id") or None,
            "looked_up": bool(token.get("looked_up_at")),
            "asset_id": None,
            "quantity": None,
            "where": [],
            "ignored": True,
        }
    items = sorted(
        grouped.values(),
        key=lambda t: (
            t["spam"],
            not t["coingecko_id"],
            t["network"],
            t["symbol"] or "",
        ),
    )
    for item in items:
        if item["quantity"] is not None:
            item["quantity"] = format_quantity(item["quantity"])
    return (
        [t for t in items if not t["ignored"]],
        [t for t in items if t["ignored"]],
    )


def set_ignored(user_id: str, network: str, contract: str, ignored: bool) -> None:
    crypto_db.set_ignored(
        user_id, network, _check_token_key(network, contract), ignored
    )


def link(network: str, contract: str, asset_id: str) -> dict[str, Any]:
    """Il token e' l'asset dato: lo stesso, su un'altra rete (token «bridged»).

    Vale per tutti gli utenti, come l'anagrafica. Le fotografie gia' salvate con
    il contratto come chiave grezza passano all'asset: il saldo letto non cambia,
    cambia solo chi lo riconosce.
    """
    contract = _check_token_key(network, contract)
    asset = crypto_assets.require(asset_id)
    if asset["kind"] == "fiat":
        raise ServiceError("Una valuta non vive in un contratto.")
    token = crypto_db.get_token(network, contract)
    if token is None or token.get("decimals") is None:
        token = _token_from_chain(network, contract)
    owner = crypto_db.contracts_on(network).get(contract)
    if owner and owner["asset_id"] != asset_id:
        raise ServiceError("Il contratto è già di un altro asset.")
    crypto_db.save_contracts(
        asset_id,
        [
            {
                "network": network,
                "contract": contract,
                "decimals": int(token["decimals"]),
            }
        ],
        source="linked",
    )
    return crypto_assets.describe(crypto_assets.require(asset_id))


def _token_from_chain(network: str, contract: str) -> dict[str, Any]:
    """Un contratto mai visto in una lettura, chiesto al nodo (solo EVM).

    Su Base e BNB Chain nessun indicizzatore gratuito elenca i token di un
    indirizzo: senza questo un token bridged li' non si potrebbe mai associare.
    """
    if network not in networks.EVM_NETWORKS:
        raise ServiceError("Token mai letto su questa rete: verifica prima i saldi.")
    try:
        info = evm.token_info(network, contract)
    except ProviderFailure as exc:
        raise ServiceError(str(exc)) from exc
    crypto_db.upsert_token(network, contract, **info)
    return {**info, "network": network, "contract": contract}


def recognize(user_id: str, network: str, contract: str) -> dict[str, Any]:
    """Aggiunge all'anagrafica l'asset che CoinGecko riconosce nel contratto."""
    contract = _check_token_key(network, contract)
    token = crypto_db.get_token(network, contract)
    coin_id = token.get("coingecko_id") if token else None
    if not coin_id:
        raise ServiceError("CoinGecko non riconosce questo contratto.")
    outcome = crypto_assets.add(user_id, coingecko_id=coin_id, fiat_currency=None)
    asset = outcome["asset"]
    # CoinGecko (o il chain-registry, per Cosmos) ha dato l'id da questo
    # contratto: e' suo anche se i dettagli dell'asset non lo elencano.
    if (
        contract not in crypto_db.contracts_on(network)
        and token.get("decimals") is not None
    ):
        crypto_db.save_contracts(
            asset["id"],
            [
                {
                    "network": network,
                    "contract": contract,
                    "decimals": int(token["decimals"]),
                }
            ],
            source="chain_registry"
            if network in networks.COSMOS_CHAINS
            else "coingecko",
        )
    return outcome


def _check_token_key(network: str, contract: str) -> str:
    if network not in networks.NETWORK_LABELS or network == networks.BITCOIN:
        raise ServiceError("Rete non gestita.")
    try:
        return networks.normalize_contract(network, contract)
    except ValueError as exc:
        raise ServiceError("Contratto non valido.") from exc


# ------------------------------------------------------------------ valore


def read_alerts(user_id: str) -> list[dict[str, Any]]:
    """Gli avvisi delle letture per la Panoramica: fallite, chiavi in scadenza,
    token e ticker da riconoscere."""
    venues = {v["id"]: v for v in crypto_db.list_venues(user_id)}
    addresses = {a["id"]: a for a in crypto_db.list_addresses(user_id)}
    alerts = []
    for read in crypto_db.list_reads(user_id):
        address = addresses.get(read["address_id"])
        venue = venues.get(address["venue_id"]) if address else None
        if read["status"] != "error" or venue is None or venue["archived"]:
            continue
        since = (
            f"resta il saldo letto il {str(read['ok_at'])[:10]}"
            if read.get("ok_at")
            else "nessun saldo letto finora"
        )
        alerts.append(
            {
                "code": "crypto.read_failed",
                "level": "warning",
                "message": f"{venue['name']} · {networks.NETWORK_LABELS.get(read['network'], read['network'])}: "
                f"lettura non riuscita ({read.get('message') or read.get('error_code')}), {since}.",
                "venue_id": venue["id"],
            }
        )
    alerts += exchanges.alerts(user_id)
    tokens, _ = unrecognized(user_id, venues, addresses)
    if tokens:
        alerts.append(
            {
                "code": "crypto.tokens_unrecognized",
                "level": "info",
                "message": f"{len(tokens)} token trovati on-chain non sono in anagrafica e restano "
                "fuori dal valore: riconoscili o ignorali in «Verifiche».",
            }
        )
    return alerts
