"""Le reti lette dall'app: catalogo, endpoint predefiniti e sostituzioni.

Ogni rete EVM ha due fonti, entrambe con interfacce standard e intercambiabili
(scelta S6 del piano):

- un endpoint **JSON-RPC** per i saldi: la moneta della rete e i token in
  anagrafica (`balanceOf`). Gratuito, senza chiave;
- un **indicizzatore** in stile Etherscan (`module=account&action=tokentx`)
  solo per *scoprire* quali token l'indirizzo ha ricevuto: le quantita' le
  legge comunque il JSON-RPC. Etherscan V2 con la chiave dove il piano gratuito
  copre la rete; Blockscout, aperto, altrove.

Esito della prova dell'11/11/2026, da cui vengono i predefiniti: il piano
gratuito di Etherscan copre Ethereum e Arbitrum, non Base, Optimism, BNB Chain
e Cronos; Blockscout risponde per Ethereum, Optimism e Cronos, mentre per Base
rifiuta i client automatici e per BNB Chain non esiste. Su Base e BNB Chain,
quindi, nessuna scoperta: si leggono la moneta della rete e gli asset gia' in
anagrafica. `EVM_INDEXER_<RETE>` aggiunge un indicizzatore compatibile.

Solana e le catene Cosmos (giro C2b, prova del 15/11/2026) non hanno bisogno
di un indicizzatore: il JSON-RPC di Solana elenca da se' i token di un
indirizzo, e l'LCD di Cosmos da' tutti i saldi bancari. Chi e' un token Cosmos
lo dice il chain-registry; `SOLANA_RPC_URL` e `COSMOS_LCD_<CATENA>` sostituiscono
gli endpoint.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.config import settings

ETHERSCAN_V2 = "https://api.etherscan.io/v2/api"


@dataclass(frozen=True)
class EvmNetwork:
    id: str
    label: str
    chain_id: int
    #: Id CoinGecko della moneta con cui si paga il gas.
    native_coingecko_id: str
    native_symbol: str
    #: Id della piattaforma su CoinGecko (detail_platforms).
    coingecko_platform: str
    default_rpc: str
    #: Blockscout o simile senza chiave; None se non ce n'e' uno che risponde.
    default_indexer: str | None
    #: Il piano gratuito di Etherscan V2 copre la rete.
    etherscan_free: bool
    #: Richieste per lotto JSON-RPC: Cronos ne accetta al massimo 10.
    batch_size: int = 20


EVM_NETWORKS: dict[str, EvmNetwork] = {
    network.id: network
    for network in (
        EvmNetwork(
            "ethereum",
            "Ethereum",
            1,
            "ethereum",
            "ETH",
            "ethereum",
            "https://ethereum-rpc.publicnode.com",
            "https://eth.blockscout.com/api",
            True,
        ),
        EvmNetwork(
            "base",
            "Base",
            8453,
            "ethereum",
            "ETH",
            "base",
            "https://base-rpc.publicnode.com",
            None,
            False,
        ),
        EvmNetwork(
            "optimism",
            "Optimism",
            10,
            "ethereum",
            "ETH",
            "optimistic-ethereum",
            "https://optimism-rpc.publicnode.com",
            "https://optimism.blockscout.com/api",
            False,
        ),
        EvmNetwork(
            "arbitrum",
            "Arbitrum",
            42161,
            "ethereum",
            "ETH",
            "arbitrum-one",
            "https://arbitrum-one-rpc.publicnode.com",
            None,
            True,
        ),
        EvmNetwork(
            "bsc",
            "BNB Chain",
            56,
            "binancecoin",
            "BNB",
            "binance-smart-chain",
            "https://bsc-rpc.publicnode.com",
            None,
            False,
        ),
        EvmNetwork(
            "cronos",
            "Cronos",
            25,
            "crypto-com-chain",
            "CRO",
            "cronos",
            "https://evm.cronos.org",
            "https://cronos.blockscout.com/api",
            False,
            batch_size=10,
        ),
    )
}

BITCOIN = "bitcoin"
BITCOIN_COINGECKO_ID = "bitcoin"


@dataclass(frozen=True)
class SolanaNetwork:
    """Solana (giro C2b): JSON-RPC, una rete sola."""

    id: str = "solana"
    label: str = "Solana"
    native_coingecko_id: str = "solana"
    native_symbol: str = "SOL"
    native_decimals: int = 9
    coingecko_platform: str = "solana"
    #: L'endpoint ufficiale: nella prova del 15/11/2026 PublicNode leggeva il
    #: saldo ma rifiutava i token con un 403.
    default_rpc: str = "https://api.mainnet-beta.solana.com"
    #: Il blocco di genesi di mainnet-beta: un endpoint di un'altra rete
    #: (devnet, testnet) si scopre prima di leggere un saldo sbagliato.
    genesis_hash: str = "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"


SOLANA = SolanaNetwork()


@dataclass(frozen=True)
class CosmosChain:
    """Una catena Cosmos letta dall'app: LCD REST e chain-registry.

    La catena la dice il prefisso bech32 dell'indirizzo. Le monete native
    vengono da qui; i token (IBC, factory) dal chain-registry, che ne da'
    simbolo, decimali e id CoinGecko.
    """

    id: str
    label: str
    prefix: str
    #: L'id della catena che il nodo dichiara: un LCD di un'altra catena si
    #: scopre prima di leggere un saldo sbagliato.
    chain_id: str
    native_denom: str
    native_decimals: int
    native_coingecko_id: str
    native_symbol: str
    #: Il nome nel chain-registry e su cosmos.directory.
    registry_name: str
    #: La piattaforma su CoinGecko (detail_platforms), se c'e'.
    coingecko_platform: str | None


COSMOS_CHAINS: dict[str, CosmosChain] = {
    chain.id: chain
    for chain in (
        CosmosChain(
            "cosmoshub",
            "Cosmos Hub",
            "cosmos",
            "cosmoshub-4",
            "uatom",
            6,
            "cosmos",
            "ATOM",
            "cosmoshub",
            "cosmos",
        ),
        CosmosChain(
            "osmosis",
            "Osmosis",
            "osmo",
            "osmosis-1",
            "uosmo",
            6,
            "osmosis",
            "OSMO",
            "osmosis",
            "osmosis",
        ),
        # Crypto.org (oggi «Cronos POS»): il CRO nativo ha 8 decimali.
        CosmosChain(
            "cryptoorgchain",
            "Crypto.org",
            "cro",
            "crypto-org-chain-mainnet-1",
            "basecro",
            8,
            "crypto-com-chain",
            "CRO",
            "cryptoorgchain",
            None,
        ),
    )
}
COSMOS_BY_PREFIX = {chain.prefix: chain for chain in COSMOS_CHAINS.values()}
#: Le monete native come denominazione: CoinGecko le elenca fra le piattaforme.
NATIVE_DENOMS = {(chain.id, chain.native_denom) for chain in COSMOS_CHAINS.values()}
COSMOS_LCD = "https://rest.cosmos.directory"
COSMOS_REGISTRY = "https://chains.cosmos.directory"

#: Da piattaforma CoinGecko a rete dell'app.
PLATFORM_TO_NETWORK = {
    **{n.coingecko_platform: n.id for n in EVM_NETWORKS.values()},
    SOLANA.coingecko_platform: SOLANA.id,
    **{
        c.coingecko_platform: c.id
        for c in COSMOS_CHAINS.values()
        if c.coingecko_platform
    },
}

NETWORK_LABELS = {
    BITCOIN: "Bitcoin",
    **{n.id: n.label for n in EVM_NETWORKS.values()},
    SOLANA.id: SOLANA.label,
    **{c.id: c.label for c in COSMOS_CHAINS.values()},
}
#: Tutte le reti, nell'ordine in cui si mostrano.
ALL_NETWORKS = tuple(NETWORK_LABELS)


def family_of(network_id: str) -> str:
    """La famiglia di una rete: bitcoin, evm, solana o cosmos."""
    if network_id == BITCOIN:
        return "bitcoin"
    if network_id in EVM_NETWORKS:
        return "evm"
    if network_id == SOLANA.id:
        return "solana"
    if network_id in COSMOS_CHAINS:
        return "cosmos"
    raise ValueError(f"Rete non gestita: {network_id}")


_BASE58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_EVM_CONTRACT = re.compile(r"^0x[0-9a-fA-F]{40}$")
#: Una denominazione Cosmos (regola dell'SDK): «uatom», «ibc/<hash>»,
#: «factory/<indirizzo>/<nome>», «gamm/pool/1».
_COSMOS_DENOM = re.compile(r"^[a-zA-Z][a-zA-Z0-9/:._-]{2,127}$")


def normalize_contract(network_id: str, contract: str) -> str:
    """La chiave di un token su una rete, nella forma unica in cui si salva.

    EVM: il contratto in minuscolo. Solana: il mint, che distingue maiuscole e
    minuscole. Cosmos: la denominazione, con l'hash IBC in maiuscolo (la forma
    che danno i nodi). Solleva ValueError se la chiave non e' valida.
    """
    value = contract.strip()
    family = family_of(network_id)
    if family == "evm" and _EVM_CONTRACT.match(value):
        return value.lower()
    if family == "solana" and _BASE58.match(value):
        return value
    if family == "cosmos" and _COSMOS_DENOM.match(value):
        if value.lower().startswith("ibc/"):
            return "ibc/" + value[4:].upper()
        return value
    raise ValueError("Contratto non valido.")


def network(network_id: str) -> EvmNetwork:
    try:
        return EVM_NETWORKS[network_id]
    except KeyError:
        raise ValueError(f"Rete non gestita: {network_id}") from None


def rpc_url(network_id: str) -> str:
    return settings.evm_rpc_overrides.get(network_id) or network(network_id).default_rpc


@dataclass(frozen=True)
class Indexer:
    url: str
    #: Etherscan V2 vuole chainid e chiave; Blockscout nessuno dei due.
    etherscan: bool

    @property
    def label(self) -> str:
        return "Etherscan V2" if self.etherscan else host(self.url)


def indexer(network_id: str) -> Indexer | None:
    """L'API che trova i token di un indirizzo, o None se la rete non ne ha."""
    override = settings.evm_indexer_overrides.get(network_id)
    if override:
        if override.lower() == "none":
            return None
        return Indexer(override, etherscan="etherscan.io" in override)
    current = network(network_id)
    if current.etherscan_free and settings.etherscan_api_key:
        return Indexer(ETHERSCAN_V2, etherscan=True)
    if current.default_indexer:
        return Indexer(current.default_indexer, etherscan=False)
    return None


def solana_rpc_url() -> str:
    return settings.solana_rpc_url or SOLANA.default_rpc


def cosmos_chain(chain_id: str) -> CosmosChain:
    try:
        return COSMOS_CHAINS[chain_id]
    except KeyError:
        raise ValueError(f"Catena non gestita: {chain_id}") from None


def cosmos_lcd_url(chain_id: str) -> str:
    chain = cosmos_chain(chain_id)
    return settings.cosmos_lcd_overrides.get(chain_id) or (
        f"{COSMOS_LCD}/{chain.registry_name}"
    )


def esplora_urls() -> tuple[str, ...]:
    return settings.bitcoin_esplora_urls


def host(url: str) -> str:
    """Il nome del fornitore da mostrare: l'host, senza percorso ne' chiavi."""
    return url.split("://", 1)[-1].split("/", 1)[0]
