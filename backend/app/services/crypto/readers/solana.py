"""Saldi di un indirizzo Solana: JSON-RPC standard, nessun indicizzatore.

Quattro chiamate, una alla volta: il blocco di genesi (un endpoint di un'altra
rete si scopre prima di leggere un saldo sbagliato), il saldo in SOL e i conti
dei token dei due programmi, SPL Token e Token-2022. Non in lotto: nella prova
sulla sandbox (15/11/2026) l'endpoint ufficiale ha rifiutato con un 429 («Too
many requests for a specific RPC call») un lotto con due `getTokenAccountsByOwner`,
che una alla volta passano. `getTokenAccountsByOwner`
elenca gia' tutti i token dell'indirizzo, con mint, quantita' e decimali: a
differenza di EVM non serve un indicizzatore per scoprirli.

I conti di stake (staking nativo) non si leggono: l'utente usa solo liquid
staking (mSOL, jitoSOL), che sono token come gli altri (docs/technical/cripto.md §1).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.core.diagnostics import traced
from app.services.crypto import networks
from app.services.crypto.readers import http

SPL_TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
#: Fra una chiamata e l'altra: l'endpoint pubblico limita le chiamate pesanti.
PAUSE_SECONDS = 0.3


def b58decode(value: str) -> bytes:
    number = 0
    for char in value:
        index = _ALPHABET.find(char)
        if index < 0:
            raise ValueError(f"Carattere non valido: {char!r}")
        number = number * 58 + index
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    return b"\0" * (len(value) - len(value.lstrip("1"))) + raw


def normalize_address(value: str) -> str:
    """Una chiave pubblica Solana: 32 byte in base58, maiuscole comprese."""
    cleaned = value.strip()
    try:
        decoded = b58decode(cleaned)
    except ValueError:
        decoded = b""
    if not 32 <= len(cleaned) <= 44 or len(decoded) != 32:
        raise ValueError(
            "Un indirizzo Solana è una chiave pubblica in base58, di 32–44 caratteri."
        )
    return cleaned


@dataclass
class SolanaRead:
    provider: str
    slot: str | None = None
    native: Decimal = Decimal(0)
    #: mint -> (quantita', decimali): i conti dello stesso mint si sommano.
    tokens: dict[str, tuple[Decimal, int]] = field(default_factory=dict)


def _result(item: Any, label: str) -> Any:
    if not isinstance(item, dict):
        raise http.ReaderError(f"{label}: risposta illeggibile.", code="invalid_data")
    if "error" in item:
        error = item["error"]
        message = error.get("message") if isinstance(error, dict) else None
        raise http.ReaderError(
            f"{label}: {message or 'errore JSON-RPC'}", code="provider_error"
        )
    return item.get("result")


def _calls(url: str, label: str, calls: list[tuple[str, list[Any]]]) -> list[Any]:
    """Le risposte, nell'ordine delle chiamate, fatte una alla volta."""
    results = []
    for index, (method, params) in enumerate(calls):
        if index:
            time.sleep(PAUSE_SECONDS)
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        response = http.request("POST", url, json=payload, label=label)
        if isinstance(response, dict) and isinstance(response.get("error"), dict):
            if response["error"].get("code") == 429:
                raise http.ReaderError(f"{label}: troppe richieste.", code="rate_limit")
        results.append(_result(response, label))
    return results


def _token_rows(value: Any, label: str) -> list[tuple[str, Decimal, int]]:
    if not isinstance(value, dict) or not isinstance(value.get("value"), list):
        raise http.ReaderError(f"{label}: risposta illeggibile.", code="invalid_data")
    rows = []
    for account in value["value"]:
        try:
            info = account["account"]["data"]["parsed"]["info"]
            mint = networks.normalize_contract(networks.SOLANA.id, str(info["mint"]))
            amount = info["tokenAmount"]
            raw = int(str(amount["amount"]))
            decimals = int(amount["decimals"])
        except (KeyError, TypeError, ValueError):
            continue  # un conto che non si capisce non ferma la lettura
        if not 0 <= decimals <= 36:
            continue
        rows.append((mint, Decimal(raw).scaleb(-decimals), decimals))
    return rows


@traced(provider="solana_rpc")
def read_balances(address: str) -> SolanaRead:
    """SOL e token di un indirizzo, dallo stesso lotto di chiamate."""
    owner = normalize_address(address)
    url = networks.solana_rpc_url()
    label = networks.host(url)
    parsed = {"encoding": "jsonParsed"}
    genesis, balance, classic, extended = _calls(
        url,
        label,
        [
            ("getGenesisHash", []),
            ("getBalance", [owner]),
            ("getTokenAccountsByOwner", [owner, {"programId": SPL_TOKEN}, parsed]),
            ("getTokenAccountsByOwner", [owner, {"programId": TOKEN_2022}, parsed]),
        ],
    )
    if genesis != networks.SOLANA.genesis_hash:
        raise http.ReaderError(
            f"{label} non è un nodo di Solana mainnet: controlla SOLANA_RPC_URL.",
            code="invalid_data",
        )
    if not isinstance(balance, dict) or not isinstance(balance.get("value"), int):
        raise http.ReaderError(f"{label}: risposta illeggibile.", code="invalid_data")
    context = balance.get("context")
    slot = context.get("slot") if isinstance(context, dict) else None
    read = SolanaRead(
        provider=label,
        slot=str(slot) if isinstance(slot, int) else None,
        native=Decimal(balance["value"]).scaleb(-networks.SOLANA.native_decimals),
    )
    for mint, quantity, decimals in _token_rows(classic, label) + _token_rows(
        extended, label
    ):
        previous = read.tokens.get(mint)
        read.tokens[mint] = (quantity + (previous[0] if previous else 0), decimals)
    return read


@traced(provider="solana_rpc")
def probe() -> str:
    """Per la Diagnostica: la rete giusta e lo slot attuale, senza indirizzi."""
    url = networks.solana_rpc_url()
    label = networks.host(url)
    genesis, slot = _calls(url, label, [("getGenesisHash", []), ("getSlot", [])])
    if genesis != networks.SOLANA.genesis_hash:
        raise http.ReaderError(
            f"{label} non è un nodo di Solana mainnet.", code="invalid_data"
        )
    return f"slot {slot}"
