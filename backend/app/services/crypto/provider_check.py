"""Prova dei fornitori cripto, per la Diagnostica: rispondono, e sono chi dicono?

Solo dati pubblici e di nessuno: l'altezza della catena, un indirizzo dei
vettori di prova di BIP84, un indirizzo noto per l'indicizzatore, il blocco
di genesi di Solana, l'id delle catene Cosmos, il chain-registry e l'ora del
server degli exchange. Gli indirizzi e le chiavi dell'utente non partono mai
da qui.

Per ogni endpoint: esito, tempo di risposta e cosa ha detto (blocco, rete).
Un nodo EVM che risponde con un'altra rete e' un errore di configurazione, e
lo si dice.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from app.core.config import settings
from app.services.crypto import coingecko, networks
from app.services.crypto.readers import cosmos, evm, exchanges, http, solana
from app.services.provider_contract import ProviderFailure, provider_error_code

#: Il primo indirizzo dei vettori di prova di BIP84: pubblico, di nessuno.
_BTC_PROBE = "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
#: Un indirizzo pubblico con molti token: l'indicizzatore deve trovarne almeno uno.
_EVM_PROBE = "0xd8da6bf26964af9d7eed9e03e53415d37aa96045"


def _timed(check: Callable[[], str | None]) -> dict[str, Any]:
    started = time.monotonic()
    try:
        detail = check()
    except ProviderFailure as exc:
        return {
            "status": "error",
            "error_code": provider_error_code(exc),
            "message": str(exc),
            "ms": round((time.monotonic() - started) * 1000),
        }
    return {
        "status": "ok",
        "detail": detail,
        "ms": round((time.monotonic() - started) * 1000),
    }


def _esplora(url: str) -> str:
    label = networks.host(url)
    height = http.request("GET", f"{url}/blocks/tip/height", label=label)
    payload = http.request("GET", f"{url}/address/{_BTC_PROBE}", label=label)
    if not isinstance(payload, dict) or payload.get("address") != _BTC_PROBE:
        raise http.ReaderError(f"{label}: risposta inattesa.", code="invalid_data")
    return f"blocco {height}"


def _rpc(network_id: str) -> str:
    read = evm.read_balances(_EVM_PROBE, network_id, {})
    return f"blocco {read.block}"


def _indexer(network_id: str) -> str:
    found = networks.indexer(network_id)
    if found is None:  # pragma: no cover - filtrato da run()
        raise http.ReaderError("Nessun indicizzatore.", code="unsupported")
    params: dict[str, Any] = {
        "module": "account",
        "action": "tokentx",
        "address": _EVM_PROBE,
        "page": 1,
        "offset": 1,
        "sort": "desc",
    }
    if found.etherscan:
        params["chainid"] = networks.network(network_id).chain_id
        params["apikey"] = settings.etherscan_api_key
    payload = http.request("GET", found.url, params=params, label=found.label)
    rows = evm.tokentx_rows(payload, found.label)
    if not rows:
        raise http.ReaderError(
            f"{found.label}: nessun token trovato.", code="empty_data"
        )
    return "token trovati"


def _registry(chain_id: str) -> str:
    found = cosmos.registry_assets(chain_id)
    native = networks.cosmos_chain(chain_id).native_denom
    if native not in found:
        raise http.ReaderError(
            "chain-registry: manca la moneta della catena.", code="empty_data"
        )
    return f"{len(found)} asset"


def _coingecko() -> str:
    coingecko._request("/ping")
    return "chiave Demo" if settings.coingecko_api_key else "senza chiave"


def run() -> dict[str, Any]:
    rows: list[dict[str, Any]] = [
        {
            "provider": "CoinGecko",
            "role": "anagrafica e prezzi",
            "network": None,
            **_timed(_coingecko),
        }
    ]
    for url in networks.esplora_urls():
        rows.append(
            {
                "provider": networks.host(url),
                "role": "saldi Bitcoin",
                "network": networks.BITCOIN,
                **_timed(lambda url=url: _esplora(url)),
            }
        )
    for network in networks.EVM_NETWORKS.values():
        rows.append(
            {
                "provider": networks.host(networks.rpc_url(network.id)),
                "role": "saldi (JSON-RPC)",
                "network": network.id,
                **_timed(lambda network=network: _rpc(network.id)),
            }
        )
        found = networks.indexer(network.id)
        rows.append(
            {
                "provider": found.label if found else None,
                "role": "scoperta dei token",
                "network": network.id,
                **(
                    _timed(lambda network=network: _indexer(network.id))
                    if found
                    else {
                        "status": "unavailable",
                        "message": "Nessun indicizzatore gratuito: si leggono la "
                        "moneta della rete e gli asset in anagrafica.",
                    }
                ),
            }
        )
    rows.append(
        {
            "provider": networks.host(networks.solana_rpc_url()),
            "role": "saldi e token (JSON-RPC)",
            "network": networks.SOLANA.id,
            **_timed(solana.probe),
        }
    )
    for chain in networks.COSMOS_CHAINS.values():
        rows.append(
            {
                "provider": networks.host(networks.cosmos_lcd_url(chain.id)),
                "role": "saldi (LCD)",
                "network": chain.id,
                **_timed(lambda chain=chain: cosmos.probe(chain.id)),
            }
        )
        rows.append(
            {
                "provider": networks.host(networks.COSMOS_REGISTRY),
                "role": "chi è un token (chain-registry)",
                "network": chain.id,
                **_timed(lambda chain=chain: _registry(chain.id)),
            }
        )
    for exchange in exchanges.EXCHANGES.values():
        rows.append(
            {
                "provider": exchange.label,
                "role": "saldi dell'exchange (chiamata pubblica)",
                "network": None,
                **_timed(exchange.server_time),
            }
        )
    for row in rows:
        row["network_label"] = (
            networks.NETWORK_LABELS.get(row["network"]) if row["network"] else None
        )
    return {
        "checks": rows,
        "ok": sum(1 for r in rows if r["status"] == "ok"),
        "failed": sum(1 for r in rows if r["status"] == "error"),
    }
