"""Saldi di un indirizzo Cosmos: LCD REST, chain-registry e denom trace.

- `read_balances`: l'altezza e l'id della catena (un LCD di un'altra catena si
  scopre prima di leggere un saldo sbagliato) e i saldi bancari, paginati. La
  quantita' arriva grezza, senza decimali: li danno il catalogo delle reti per
  la moneta nativa e il chain-registry per i token;
- `registry_assets`: gli asset del chain-registry di una catena, da
  cosmos.directory: denominazione, simbolo, decimali, id CoinGecko. Si legge
  una volta al giorno per catena e si tiene in memoria;
- `denom_trace`: da dove viene un token IBC (percorso e moneta d'origine). I
  nodi recenti (ibc-go v8) rispondono solo alla forma nuova, Osmosis ancora
  alla vecchia: si provano tutte e due. Serve a descrivere un token da
  riconoscere, mai a riconoscerlo: l'hash dipende dal canale, e un token si
  riconosce dall'hash per intero, non dal simbolo ne' dalla moneta d'origine.

Niente deleghe, unbonding e ricompense: l'utente usa solo liquid staking
(docs/technical/cripto.md §1). Bech32 e' scritto a mano (BIP173), come la derivazione BIP32.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from app.core.diagnostics import traced
from app.services.crypto import networks
from app.services.crypto.readers import http

_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_GENERATOR = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
#: Il chain-registry cambia di rado: una lettura al giorno per catena basta.
REGISTRY_TTL_SECONDS = 24 * 3600
_PAGE_LIMIT = 200
_MAX_PAGES = 10


# ------------------------------------------------------------------ bech32


def _polymod(values: list[int]) -> int:
    checksum = 1
    for value in values:
        top = checksum >> 25
        checksum = (checksum & 0x1FFFFFF) << 5 ^ value
        for index, generator in enumerate(_GENERATOR):
            if (top >> index) & 1:
                checksum ^= generator
    return checksum


def _expand(hrp: str) -> list[int]:
    return [ord(char) >> 5 for char in hrp] + [0] + [ord(char) & 31 for char in hrp]


def _convert(data: list[int] | bytes, source: int, target: int, pad: bool) -> list[int]:
    accumulator = bits = 0
    out: list[int] = []
    limit = (1 << target) - 1
    for value in data:
        accumulator = (accumulator << source) | value
        bits += source
        while bits >= target:
            bits -= target
            out.append((accumulator >> bits) & limit)
    if pad and bits:
        out.append((accumulator << (target - bits)) & limit)
    elif not pad and (bits >= source or (accumulator << (target - bits)) & limit):
        raise ValueError("Riempimento non valido.")
    return out


def bech32_decode(value: str) -> tuple[str, bytes]:
    """Prefisso e dati di un indirizzo bech32 (BIP173), con il controllo."""
    if value.lower() != value and value.upper() != value:
        raise ValueError("Maiuscole e minuscole mescolate.")
    text = value.lower()
    hrp, separator, data = text.rpartition("1")
    if not separator or not hrp or len(data) < 6 or len(text) > 90:
        raise ValueError("Non è un indirizzo bech32.")
    try:
        values = [_CHARSET.index(char) for char in data]
    except ValueError:
        raise ValueError("Carattere non valido.") from None
    if _polymod(_expand(hrp) + values) != 1:
        raise ValueError(
            "Il controllo dell'indirizzo non torna: c'è un errore di battitura?"
        )
    return hrp, bytes(_convert(values[:-6], 5, 8, False))


def bech32_encode(hrp: str, payload: bytes) -> str:
    values = _convert(payload, 8, 5, True)
    checksum = _polymod(_expand(hrp) + values + [0] * 6) ^ 1
    values += [(checksum >> 5 * (5 - index)) & 31 for index in range(6)]
    return hrp + "1" + "".join(_CHARSET[value] for value in values)


def parse_address(value: str) -> tuple[networks.CosmosChain, str]:
    """La catena (dal prefisso) e l'indirizzo in minuscolo."""
    try:
        hrp, payload = bech32_decode(value.strip())
    except ValueError as exc:
        raise ValueError(
            f"Indirizzo Cosmos non valido: {str(exc).rstrip('.').lower()}."
        ) from exc
    chain = networks.COSMOS_BY_PREFIX.get(hrp)
    if chain is None:
        known = ", ".join(
            f"{c.prefix}1… ({c.label})" for c in networks.COSMOS_CHAINS.values()
        )
        raise ValueError(
            f"Il prefisso «{hrp}» è di una catena senza lettore: per lei crea una "
            f"venue manuale. Catene lette: {known}."
        )
    if len(payload) not in (20, 32):
        raise ValueError("Indirizzo Cosmos di lunghezza inattesa.")
    return chain, bech32_encode(hrp, payload)


def sibling(address: str, chain: networks.CosmosChain) -> str:
    """Lo stesso indirizzo sull'altra catena: stessi byte, altro prefisso.

    E' lo stesso conto solo se la chiave usa lo stesso coin type: vale per
    Keplr e per il Ledger con l'app Cosmos, non per l'app Crypto.org del Ledger.
    """
    _, payload = bech32_decode(address)
    return bech32_encode(chain.prefix, payload)


# ------------------------------------------------------------------ LCD


@dataclass
class CosmosRead:
    chain: str
    provider: str
    height: str | None = None
    #: denominazione -> quantita' grezza, intera.
    balances: dict[str, int] = field(default_factory=dict)


def _get(chain_id: str, path: str, params: dict[str, Any] | None = None) -> Any:
    url = networks.cosmos_lcd_url(chain_id)
    return http.request("GET", f"{url}{path}", params=params, label=networks.host(url))


def _head(chain: networks.CosmosChain) -> str | None:
    """L'altezza dell'ultimo blocco, controllando che la catena sia quella."""
    payload = _get(chain.id, "/cosmos/base/tendermint/v1beta1/blocks/latest")
    block = (
        (payload.get("sdk_block") or payload.get("block"))
        if isinstance(payload, dict)
        else None
    )
    header = block.get("header") if isinstance(block, dict) else None
    if not isinstance(header, dict):
        raise http.ReaderError(
            f"{networks.host(networks.cosmos_lcd_url(chain.id))}: risposta illeggibile.",
            code="invalid_data",
        )
    if header.get("chain_id") != chain.chain_id:
        variable = f"COSMOS_LCD_{chain.id.upper()}"
        raise http.ReaderError(
            f"{networks.host(networks.cosmos_lcd_url(chain.id))} non è un nodo di "
            f"{chain.label}: controlla {variable}.",
            code="invalid_data",
        )
    height = header.get("height")
    return str(height) if height is not None else None


@traced(provider="cosmos_lcd")
def read_balances(address: str) -> CosmosRead:
    chain, owner = parse_address(address)
    label = networks.host(networks.cosmos_lcd_url(chain.id))
    read = CosmosRead(chain=chain.id, provider=label, height=_head(chain))
    key: str | None = None
    for _ in range(_MAX_PAGES):
        params: dict[str, Any] = {"pagination.limit": _PAGE_LIMIT}
        if key:
            params["pagination.key"] = key
        payload = _get(chain.id, f"/cosmos/bank/v1beta1/balances/{owner}", params)
        rows = payload.get("balances") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise http.ReaderError(
                f"{label}: risposta illeggibile.", code="invalid_data"
            )
        for row in rows:
            try:
                denom = networks.normalize_contract(chain.id, str(row["denom"]))
                amount = int(str(row["amount"]))
            except (KeyError, TypeError, ValueError):
                continue
            read.balances[denom] = read.balances.get(denom, 0) + amount
        pagination = payload.get("pagination")
        key = pagination.get("next_key") if isinstance(pagination, dict) else None
        if not key:
            break
    return read


@traced(provider="cosmos_lcd")
def account_exists(address: str) -> bool:
    """Il conto e' sulla catena: ha ricevuto qualcosa almeno una volta."""
    chain, owner = parse_address(address)
    try:
        payload = _get(chain.id, f"/cosmos/auth/v1beta1/accounts/{owner}")
    except http.ReaderError as exc:
        if exc.error_code == "not_found":
            return False
        raise
    return isinstance(payload, dict) and isinstance(payload.get("account"), dict)


@traced(provider="cosmos_lcd")
def probe(chain_id: str) -> str:
    """Per la Diagnostica: la catena giusta e l'altezza, senza indirizzi."""
    return f"blocco {_head(networks.cosmos_chain(chain_id))}"


@traced(provider="cosmos_lcd")
def denom_trace(chain_id: str, denom: str) -> dict[str, str] | None:
    """Percorso e moneta d'origine di un token IBC; None se il nodo non lo sa."""
    if not denom.startswith("ibc/"):
        return None
    digest = denom[4:]
    try:
        payload = _get(chain_id, f"/ibc/apps/transfer/v1/denoms/{digest}")
        found = payload.get("denom") if isinstance(payload, dict) else None
        if isinstance(found, dict) and found.get("base"):
            hops = [
                f"{hop.get('port_id')}/{hop.get('channel_id')}"
                for hop in found.get("trace") or []
                if isinstance(hop, dict)
            ]
            return {"path": "/".join(hops), "base": str(found["base"])}
    except http.ReaderError as exc:
        if exc.error_code not in ("not_found", "provider_error"):
            raise
    try:
        payload = _get(chain_id, f"/ibc/apps/transfer/v1/denom_traces/{digest}")
    except http.ReaderError as exc:
        if exc.error_code in ("not_found", "provider_error"):
            return None
        raise
    trace = payload.get("denom_trace") if isinstance(payload, dict) else None
    if isinstance(trace, dict) and trace.get("base_denom"):
        return {"path": str(trace.get("path") or ""), "base": str(trace["base_denom"])}
    return None


# ------------------------------------------------------------------ chain-registry

_registry_cache: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}
_registry_lock = threading.Lock()


def _registry_row(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or not isinstance(item.get("denom"), str):
        return None
    decimals = item.get("decimals")
    if (
        not isinstance(decimals, int)
        or isinstance(decimals, bool)
        or not 0 <= decimals <= 36
    ):
        decimals = None
    coingecko_id = item.get("coingecko_id")
    return {
        "symbol": str(item["symbol"])[:40] if item.get("symbol") else None,
        "name": str(item["name"])[:120] if item.get("name") else None,
        "decimals": decimals,
        "coingecko_id": str(coingecko_id) if coingecko_id else None,
    }


@traced(provider="cosmos_registry")
def registry_assets(chain_id: str) -> dict[str, dict[str, Any]]:
    """Gli asset del chain-registry: denominazione -> simbolo, nome, decimali, id."""
    chain = networks.cosmos_chain(chain_id)
    now = time.monotonic()
    with _registry_lock:
        cached = _registry_cache.get(chain_id)
        if cached and now - cached[0] < REGISTRY_TTL_SECONDS:
            return cached[1]
    url = f"{networks.COSMOS_REGISTRY}/{chain.registry_name}"
    payload = http.request("GET", url, label=networks.host(url))
    chain_info = payload.get("chain") if isinstance(payload, dict) else None
    items = (chain_info or {}).get("assets") if isinstance(chain_info, dict) else None
    if items is None and isinstance(payload, dict):
        items = payload.get("assets")
    if not isinstance(items, list):
        raise http.ReaderError(
            f"{networks.host(url)}: risposta illeggibile.", code="invalid_data"
        )
    found: dict[str, dict[str, Any]] = {}
    for item in items:
        row = _registry_row(item)
        if row is None:
            continue
        try:
            denom = networks.normalize_contract(chain_id, item["denom"])
        except ValueError:
            continue
        found[denom] = row
    with _registry_lock:
        _registry_cache[chain_id] = (now, found)
    return found


def forget_registry() -> None:
    """Per i test: la prossima lettura chiede di nuovo il chain-registry."""
    with _registry_lock:
        _registry_cache.clear()
