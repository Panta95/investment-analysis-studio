"""Saldi di un indirizzo EVM su una rete: JSON-RPC standard, nessun nodo.

- `read_balances`: la moneta della rete (`eth_getBalance`) e i token indicati
  (`eth_call` di `balanceOf`), in lotti di richieste JSON-RPC. Il primo
  elemento di ogni lotto e' `eth_chainId`: un endpoint configurato male (una
  rete al posto di un'altra) si scopre prima di leggere un saldo sbagliato.
- `discover_tokens`: quali token l'indirizzo ha ricevuto, da un indicizzatore
  in stile Etherscan (`tokentx`). Serve solo a sapere quali contratti leggere:
  le quantita' vengono sempre dal JSON-RPC.
- `token_info`: simbolo, nome e decimali di un contratto, chiesti al nodo. Serve
  ad associare un contratto mai visto, sulle reti senza indicizzatore (Base,
  BNB Chain): i decimali vengono dalla catena, non da chi lo associa.

Le risposte di un lotto si abbinano per id, non per posizione: nella prova
dell'11/11/2026 il nodo di Cronos le ha restituite in un altro ordine, e
accetta al massimo 10 richieste per lotto.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.core.config import settings
from app.core.diagnostics import traced
from app.services.crypto import networks
from app.services.crypto.readers import http

ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
_BALANCE_OF = "0x70a08231"
_DECIMALS = "0x313ce567"
_SYMBOL = "0x95d89b41"
_NAME = "0x06fdde03"
#: Oltre questi decimali non e' un token: e' un contratto che risponde altro.
MAX_DECIMALS = 36
#: Pagine dell'indicizzatore: Etherscan non va oltre 10.000 risultati.
_PAGE_SIZE = 1000
_MAX_PAGES = 10
#: Etherscan concede 5 chiamate al secondo con il piano gratuito.
PAUSE_SECONDS = 0.25


def normalize_address(value: str) -> str:
    cleaned = value.strip()
    if not ADDRESS_RE.match(cleaned):
        raise ValueError("Un indirizzo EVM è «0x» seguito da 40 cifre esadecimali.")
    return cleaned.lower()


def _units(raw: int, decimals: int) -> Decimal:
    return Decimal(raw).scaleb(-decimals)


@dataclass
class EvmRead:
    network: str
    provider: str
    block: str | None = None
    native: Decimal = Decimal(0)
    #: contratto -> quantita', per i token letti.
    tokens: dict[str, Decimal] = field(default_factory=dict)
    #: contratti il cui balanceOf non ha risposto (contratti rotti o di spam).
    failed: list[str] = field(default_factory=list)


def _hex_int(value: Any) -> int:
    if not isinstance(value, str) or not value.startswith("0x"):
        raise http.ReaderError("Risposta JSON-RPC illeggibile.", code="invalid_data")
    digits = value[2:]
    if not digits:
        return 0
    try:
        return int(digits, 16)
    except ValueError as exc:
        raise http.ReaderError(
            "Risposta JSON-RPC illeggibile.", code="invalid_data"
        ) from exc


def _batch(
    url: str, label: str, calls: list[tuple[str, list[Any]]], size: int
) -> list[Any]:
    """Le risposte di una lista di chiamate, nell'ordine delle chiamate.

    Un errore della singola chiamata torna come eccezione al suo posto; un
    errore del lotto interrompe la lettura.
    """
    results: list[Any] = []
    for start in range(0, len(calls), size):
        chunk = calls[start : start + size]
        payload = [
            {"jsonrpc": "2.0", "id": offset + 1, "method": method, "params": params}
            for offset, (method, params) in enumerate(chunk)
        ]
        response = http.request("POST", url, json=payload, label=label)
        if isinstance(response, dict) and "error" in response:
            raise http.ReaderError(
                f"{label}: {response['error'].get('message', 'errore JSON-RPC')}"
                if isinstance(response["error"], dict)
                else f"{label}: errore JSON-RPC",
                code="provider_error",
            )
        if not isinstance(response, list):
            raise http.ReaderError(
                f"{label}: risposta illeggibile.", code="invalid_data"
            )
        by_id = {item.get("id"): item for item in response if isinstance(item, dict)}
        for offset in range(len(chunk)):
            item = by_id.get(offset + 1)
            if item is None:
                raise http.ReaderError(
                    f"{label}: risposta incompleta.", code="invalid_data"
                )
            if "error" in item:
                message = (
                    item["error"].get("message")
                    if isinstance(item["error"], dict)
                    else None
                )
                results.append(
                    http.ReaderError(
                        f"{label}: {message or 'errore JSON-RPC'}",
                        code="provider_error",
                    )
                )
            else:
                results.append(item.get("result"))
    return results


@traced(provider="evm_rpc")
def read_balances(address: str, network_id: str, tokens: dict[str, int]) -> EvmRead:
    """Moneta della rete e token (contratto -> decimali) di un indirizzo."""
    current = networks.network(network_id)
    url = networks.rpc_url(network_id)
    label = networks.host(url)
    owner = normalize_address(address)
    contracts = sorted(tokens)
    calls: list[tuple[str, list[Any]]] = [
        ("eth_chainId", []),
        ("eth_blockNumber", []),
    ]
    head = _batch(url, label, calls, current.batch_size)
    for value in head:
        if isinstance(value, Exception):
            raise value
    if _hex_int(head[0]) != current.chain_id:
        raise http.ReaderError(
            f"{label} non è un nodo di {current.label}: controlla EVM_RPC_{network_id.upper()}.",
            code="invalid_data",
        )
    block = hex(_hex_int(head[1]))
    # Tutto allo stesso blocco: saldi coerenti fra loro anche se il nodo avanza.
    body: list[tuple[str, list[Any]]] = [("eth_getBalance", [owner, block])]
    data = _BALANCE_OF + "0" * 24 + owner[2:]
    body += [
        ("eth_call", [{"to": contract, "data": data}, block]) for contract in contracts
    ]
    answers = _batch(url, label, body, current.batch_size)
    if isinstance(answers[0], Exception):
        raise answers[0]
    read = EvmRead(
        network=network_id,
        provider=label,
        block=str(int(block, 16)),
        native=_units(_hex_int(answers[0]), 18),
    )
    for contract, answer in zip(contracts, answers[1:], strict=True):
        if isinstance(answer, Exception) or answer in (None, "0x"):
            read.failed.append(contract)
            continue
        try:
            raw = _hex_int(answer)
        except http.ReaderError:
            read.failed.append(contract)
            continue
        read.tokens[contract] = _units(raw, tokens[contract])
    return read


def _abi_text(value: Any) -> str | None:
    """Una stringa ABI (dinamica, o bytes32 dei token vecchi), o None."""
    if not isinstance(value, str) or not value.startswith("0x") or len(value) < 66:
        return None
    raw = bytes.fromhex(value[2:]) if len(value) % 2 == 0 else b""
    if len(raw) >= 64 and int.from_bytes(raw[:32], "big") == 32:
        length = int.from_bytes(raw[32:64], "big")
        data = raw[64 : 64 + length]
    else:
        data = raw[:32].rstrip(b"\0")
    try:
        text = data.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    return text or None


@traced(provider="evm_rpc")
def token_info(network_id: str, contract: str) -> dict[str, Any]:
    """Simbolo, nome e decimali di un token ERC-20, letti dal nodo della rete."""
    current = networks.network(network_id)
    url = networks.rpc_url(network_id)
    label = networks.host(url)
    calls: list[tuple[str, list[Any]]] = [("eth_chainId", [])] + [
        ("eth_call", [{"to": contract, "data": data}, "latest"])
        for data in (_DECIMALS, _SYMBOL, _NAME)
    ]
    chain_id, decimals, symbol, name = _batch(url, label, calls, current.batch_size)
    if isinstance(chain_id, Exception):
        raise chain_id
    if _hex_int(chain_id) != current.chain_id:
        raise http.ReaderError(
            f"{label} non è un nodo di {current.label}: controlla EVM_RPC_{network_id.upper()}.",
            code="invalid_data",
        )
    not_a_token = http.ReaderError(
        f"Il contratto non risponde come un token su {current.label}: "
        "controlla rete e indirizzo.",
        code="invalid_data",
    )
    if isinstance(decimals, Exception) or decimals in (None, "0x"):
        raise not_a_token
    places = _hex_int(decimals)
    text = None if isinstance(symbol, Exception) else _abi_text(symbol)
    if places > MAX_DECIMALS or not text:
        raise not_a_token
    return {
        "symbol": _text(text, 40),
        "name": None if isinstance(name, Exception) else _text(_abi_text(name), 120),
        "decimals": places,
    }


def _text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned[:limit] or None


@traced(provider="evm_indexer")
def discover_tokens(address: str, network_id: str) -> list[dict[str, Any]]:
    """I token ERC-20 che l'indirizzo ha ricevuto o inviato, una riga per contratto."""
    indexer = networks.indexer(network_id)
    if indexer is None:
        raise http.ReaderError(
            "Nessun indicizzatore per questa rete.", code="unsupported"
        )
    owner = normalize_address(address)
    found: dict[str, dict[str, Any]] = {}
    for page in range(1, _MAX_PAGES + 1):
        params: dict[str, Any] = {
            "module": "account",
            "action": "tokentx",
            "address": owner,
            "page": page,
            "offset": _PAGE_SIZE,
            "sort": "asc",
        }
        if indexer.etherscan:
            params["chainid"] = networks.network(network_id).chain_id
            params["apikey"] = settings.etherscan_api_key
        if page > 1:
            time.sleep(PAUSE_SECONDS)
        payload = http.request("GET", indexer.url, params=params, label=indexer.label)
        rows = tokentx_rows(payload, indexer.label)
        for row in rows:
            contract = row.get("contractAddress")
            if not isinstance(contract, str) or not ADDRESS_RE.match(contract):
                continue
            decimals = row.get("tokenDecimal")
            try:
                decimals_value = int(decimals) if decimals not in (None, "") else None
            except (TypeError, ValueError):
                decimals_value = None
            if decimals_value is not None and not 0 <= decimals_value <= 36:
                decimals_value = None
            found[contract.lower()] = {
                "contract": contract.lower(),
                "symbol": _text(row.get("tokenSymbol"), 40),
                "name": _text(row.get("tokenName"), 120),
                "decimals": decimals_value,
            }
        if len(rows) < _PAGE_SIZE:
            break
    return list(found.values())


def tokentx_rows(payload: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise http.ReaderError(f"{label}: risposta illeggibile.", code="invalid_data")
    result = payload.get("result")
    if isinstance(result, list):
        return [row for row in result if isinstance(row, dict)]
    message = f"{payload.get('message') or ''} {result or ''}".strip()
    lowered = message.lower()
    if "no transactions found" in lowered or "no token transfers" in lowered:
        return []
    if "rate limit" in lowered:
        raise http.ReaderError(f"{label}: troppe richieste.", code="rate_limit")
    if "api key" in lowered or "not supported for this chain" in lowered:
        raise http.ReaderError(f"{label}: {message}", code="authentication")
    raise http.ReaderError(
        f"{label}: {message or 'risposta inattesa'}", code="provider_error"
    )
