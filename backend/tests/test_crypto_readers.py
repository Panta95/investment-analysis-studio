"""Sezione Cripto, giri C2 e C2b: indirizzi Bitcoin, EVM, Solana e Cosmos.

La rete e' sostituita in un punto solo, `readers.http.request`, da una catena
finta (FakeChain): server Esplora, nodi JSON-RPC, indicizzatori in stile
Etherscan, il JSON-RPC di Solana, gli LCD Cosmos e il chain-registry.
CoinGecko e Yahoo come in test_crypto.
"""

from __future__ import annotations

import unittest
from decimal import Decimal
from typing import Any, ClassVar
from unittest import mock

import _temp
from app.services.crypto import balances, coingecko, networks
from app.services.crypto.readers import bip32, bitcoin, cosmos, evm, http, solana
from test_crypto import CryptoApiCase, FakeCoinGecko

# Vettori di prova di BIP84 e BIP86 (seme «abandon … about»): pubblici.
ZPUB = (
    "zpub6rFR7y4Q2AijBEqTUquhVz398htDFrtymD9xYYfG1m4wAcvPhXNfE3EfH1r1ADqtfSdVCToUG868"
    "RvUUkgDKf31mGDtKsAYz2oz2AGutZYs"
)
ZPUB_RECEIVE = [
    "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu",
    "bc1qnjg0jd8228aq7egyzacy8cys3knf9xvrerkf9g",
]
ZPUB_CHANGE_0 = "bc1q8c6fshw2dlwun7ekn9qwf37cu2rn755upcp6el"
TAPROOT_XPUB = (
    "xpub6BgBgsespWvERF3LHQu6CnqdvfEvtMcQjYrcRzx53QJjSxarj2afYWcLteoGVky7D3UKDP9Qyr"
    "LprQ3VCECoY49yfdDEHGCtMMj92pReUsQ"
)
OWNER = "0x00000000000000000000000000000000000000aa"
RETH = "0xae78736cd615f374d3085123a210448e74fc6393"
WSTETH_OP = "0x1f32b1c2345538c0c6f582fcb022739c4a194ebb"
WSTETH_BASE = "0xc1cba3fcea344f92d9239c08c0568f6f2f0ee452"
SPAM = "0x00000000000000000000000000000000000005a2"
LCRO = "0x9fae23a2700feecd5b93e43fdbc03c76aa7c08a6"

# Solana e Cosmos: indirizzi costruiti per i test, di nessuno.
SOL_OWNER = "US517G5965aydkZ46HS38QLi7UQiSojurfbQfKCELFx"
MSOL = "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So"
SOL_SPAM = "cGfHiC6Kgg3FpFZvgwGcswsCRtp4aBP2fzuXRQPizuN"
COSMOS_BYTES = bytes(range(1, 21))
STATOM_IBC = "ibc/C140AFD542AE77BD7DCC83F13FDD8C5E5BB8C4929785E6EC2F4C636F98F17901"
LUNC_IBC = "ibc/0EF15DF2F02480ADE0BB6E85D9EBB5DAEA2836D3860E9F97F9AADE4F57A31AA0"
HAVA_IBC = "ibc/884EBC228DFCE8F1304D917A712AA9611427A6C1ECC3179B2E91D7468FB091A2"
USDC_HOPS = "ibc/FA33D22EED651DC2D9F0B1D4AD8E0A1D3F8F9F61F2A4CC5D3C3E2B3E4F5A6B7C"


def cosmos_address(prefix: str) -> str:
    return cosmos.bech32_encode(prefix, COSMOS_BYTES)


class FakeChain:
    """Esplora, JSON-RPC e indicizzatori finti; conta le chiamate per host."""

    def __init__(self) -> None:
        #: indirizzo Bitcoin -> (ricevuto, speso, transazioni)
        self.btc: dict[str, tuple[int, int, int]] = {}
        #: (rete, contratto o "native") -> unita' intere
        self.evm: dict[tuple[str, str], int] = {}
        #: rete -> righe tokentx
        self.tokentx: dict[str, list[dict[str, Any]]] = {}
        #: (rete, contratto) -> (simbolo, decimali): quello che risponde il token
        self.meta: dict[tuple[str, str], tuple[str, int]] = {}
        self.down: set[str] = set()
        self.calls: list[str] = []
        self.chain_ids = {n.id: n.chain_id for n in networks.EVM_NETWORKS.values()}
        #: Solana: lamport, e (mint, conto) -> (unita' intere, decimali)
        self.sol_native = 0
        self.sol_tokens: dict[tuple[str, str], tuple[int, int]] = {}
        self.sol_genesis = networks.SOLANA.genesis_hash
        #: Cosmos: (catena, indirizzo) -> {denominazione: quantita' grezza}
        self.cosmos: dict[tuple[str, str], dict[str, int]] = {}
        self.cosmos_chain_ids = {
            c.id: c.chain_id for c in networks.COSMOS_CHAINS.values()
        }
        #: catena -> righe del chain-registry
        self.registry: dict[str, list[dict[str, Any]]] = {
            c.id: [
                {
                    "denom": c.native_denom,
                    "symbol": c.native_symbol,
                    "decimals": c.native_decimals,
                    "coingecko_id": c.native_coingecko_id,
                }
            ]
            for c in networks.COSMOS_CHAINS.values()
        }
        #: hash IBC -> traccia, nella forma nuova (Cosmos Hub) o vecchia (Osmosis)
        self.traces: dict[str, dict[str, Any]] = {}

    def __call__(self, method, url, *, params=None, json=None, label):
        host = networks.host(url)
        self.calls.append(f"{url} {params} {json}")
        if host in self.down:
            raise http.ReaderError(f"{label}: troppe richieste.", code="rate_limit")
        if url == networks.SOLANA.default_rpc:
            return self._solana(json)
        if url.startswith(networks.COSMOS_LCD):
            return self._lcd(url, params or {})
        if url.startswith(networks.COSMOS_REGISTRY):
            chain = url.rsplit("/", 1)[1]
            return {"chain": {"assets": self.registry.get(chain, [])}}
        if "/address/" in url:
            address = url.rsplit("/", 1)[1]
            funded, spent, count = self.btc.get(address, (0, 0, 0))
            return {
                "address": address,
                "chain_stats": {
                    "funded_txo_sum": funded,
                    "spent_txo_sum": spent,
                    "tx_count": count,
                },
                "mempool_stats": {
                    "funded_txo_sum": 0,
                    "spent_txo_sum": 0,
                    "tx_count": 0,
                },
            }
        if url.endswith("/blocks/tip/height"):
            return 975_000
        # L'ora del server degli exchange, per la Diagnostica.
        if url.endswith("/v5/market/time"):
            return {"retCode": 0, "result": {}}
        if url.endswith("/api/v5/public/time"):
            return {"code": "0", "data": [{"ts": "1"}]}
        if method == "POST":
            network = next(
                n.id for n in networks.EVM_NETWORKS.values() if n.default_rpc == url
            )
            # In ordine inverso, come Cronos: le risposte si abbinano per id.
            return [self._rpc(network, call) for call in reversed(json)]
        network = next(
            n.id
            for n in networks.EVM_NETWORKS.values()
            if url in (n.default_indexer, networks.ETHERSCAN_V2)
            and (params.get("chainid") in (None, n.chain_id))
            and (n.default_indexer == url or n.etherscan_free)
        )
        rows = self.tokentx.get(network, [])
        if not rows:
            return {"status": "0", "message": "No transactions found", "result": []}
        return {"status": "1", "message": "OK", "result": rows}

    def _rpc(self, network: str, call: dict[str, Any]) -> dict[str, Any]:
        method, params = call["method"], call["params"]
        if method == "eth_chainId":
            result = hex(self.chain_ids[network])
        elif method == "eth_blockNumber":
            result = hex(123_456)
        elif method == "eth_getBalance":
            result = hex(self.evm.get((network, "native"), 0))
        elif params[0]["data"] in ("0x313ce567", "0x95d89b41", "0x06fdde03"):
            meta = self.meta.get((network, params[0]["to"]))
            if meta is None:
                return {
                    "jsonrpc": "2.0",
                    "id": call["id"],
                    "error": {"message": "revert"},
                }
            symbol, places = meta
            if params[0]["data"] == "0x313ce567":
                result = hex(places)
            else:
                text = symbol.encode()
                result = (
                    "0x"
                    + (
                        (32).to_bytes(32, "big")
                        + len(text).to_bytes(32, "big")
                        + text.ljust(32, b"\0")
                    ).hex()
                )
        else:
            contract = params[0]["to"]
            if (network, contract) not in self.evm:
                return {
                    "jsonrpc": "2.0",
                    "id": call["id"],
                    "error": {"message": "revert"},
                }
            result = hex(self.evm[(network, contract)])
        return {"jsonrpc": "2.0", "id": call["id"], "result": result}

    def _solana(self, call: dict[str, Any]) -> dict[str, Any]:
        method, params = call["method"], call["params"]
        if method == "getGenesisHash":
            result: Any = self.sol_genesis
        elif method == "getSlot":
            result = 300_000_000
        elif method == "getBalance":
            result = {"context": {"slot": 300_000_001}, "value": self.sol_native}
        else:
            program = params[1]["programId"]
            result = {
                "context": {"slot": 300_000_001},
                "value": [
                    {
                        "pubkey": account,
                        "account": {
                            "data": {
                                "program": "spl-token",
                                "parsed": {
                                    "info": {
                                        "mint": mint,
                                        "tokenAmount": {
                                            "amount": str(amount),
                                            "decimals": decimals,
                                        },
                                    }
                                },
                            }
                        },
                    }
                    for (mint, account), (amount, decimals) in self.sol_tokens.items()
                    if (program == solana.TOKEN_2022) == account.startswith("2022")
                ],
            }
        return {"jsonrpc": "2.0", "id": call["id"], "result": result}

    def _lcd(self, url: str, params: dict[str, Any]) -> Any:
        chain = url[len(networks.COSMOS_LCD) + 1 :].split("/", 1)[0]
        path = url.split(chain, 1)[1]
        if path.endswith("/blocks/latest"):
            header = {"chain_id": self.cosmos_chain_ids[chain], "height": "4242"}
            return {"sdk_block": {"header": header}}
        if "/bank/v1beta1/balances/" in path:
            address = path.rsplit("/", 1)[1]
            rows = sorted(self.cosmos.get((chain, address), {}).items())
            # Due per pagina: la paginazione si segue.
            start = int(params.get("pagination.key") or 0)
            page = rows[start : start + 2]
            following = str(start + 2) if start + 2 < len(rows) else None
            return {
                "balances": [{"denom": d, "amount": str(a)} for d, a in page],
                "pagination": {"next_key": following},
            }
        if "/auth/v1beta1/accounts/" in path:
            address = path.rsplit("/", 1)[1]
            if (chain, address) not in self.cosmos:
                raise http.ReaderError("non trovato", code="not_found")
            return {"account": {"address": address}}
        if "/ibc/apps/transfer/v1/" in path:
            digest = path.rsplit("/", 1)[1]
            trace = self.traces.get(digest)
            kind = "denoms" if "/denoms/" in path else "denom_traces"
            if trace is None or trace["kind"] != kind:
                raise http.ReaderError("non trovato", code="not_found")
            return trace["payload"]
        raise AssertionError(f"LCD inatteso: {url}")


def tokentx(contract: str, symbol: str, name: str, decimals: int = 18) -> dict:
    return {
        "contractAddress": contract,
        "tokenSymbol": symbol,
        "tokenName": name,
        "tokenDecimal": str(decimals),
    }


class FakeCoinGeckoChains(FakeCoinGecko):
    """Con ether, i contratti delle reti e la ricerca per contratto."""

    COINS: ClassVar[dict[str, dict]] = {
        **FakeCoinGecko.COINS,
        "ethereum": {
            "symbol": "eth",
            "name": "Ethereum",
            "platform": None,
            "categories": ["Layer 1 (L1)"],
            "price": 2000.0,
        },
        "rocket-pool-eth": {
            "symbol": "reth",
            "name": "Rocket Pool ETH",
            "platform": "ethereum",
            "categories": ["Liquid Staking Tokens"],
            "price": 2300.0,
            "platforms": {"ethereum": RETH},
        },
        "liquid-cro": {
            "symbol": "lcro",
            "name": "Liquid CRO",
            "platform": "cronos",
            "categories": [],
            "price": 0.2,
            "platforms": {"cronos": LCRO},
        },
        "solana": {
            "symbol": "sol",
            "name": "Solana",
            "platform": None,
            "categories": ["Layer 1 (L1)"],
            "price": 150.0,
        },
        "msol": {
            "symbol": "msol",
            "name": "Marinade Staked SOL",
            "platform": "solana",
            "categories": ["Liquid Staking Tokens"],
            "price": 180.0,
            "platforms": {"solana": MSOL},
            "decimals": 9,
        },
        "osmosis": {
            "symbol": "osmo",
            "name": "Osmosis",
            "platform": "osmosis",
            "categories": [],
            "price": 0.2,
            "platforms": {"osmosis": "uosmo"},
            "decimals": 6,
        },
        "cosmos": {
            "symbol": "atom",
            "name": "Cosmos Hub",
            "platform": "cosmos",
            "categories": [],
            "price": 5.0,
            "platforms": {"cosmos": "uatom"},
            "decimals": 6,
        },
        "stride-staked-atom": {
            "symbol": "statom",
            "name": "Stride Staked ATOM",
            "platform": "osmosis",
            "categories": ["Liquid Staking Tokens"],
            "price": 7.0,
            "platforms": {"osmosis": STATOM_IBC.lower()},
            "decimals": 6,
        },
        "terra-luna": {
            "symbol": "lunc",
            "name": "Terra Luna Classic",
            "platform": None,
            "categories": [],
            "price": 0.0001,
        },
    }
    BY_CONTRACT: ClassVar[dict[str, str]] = {LCRO: "liquid-cro"}

    def __call__(self, path: str, params=None):
        if path == "/ping":
            return {"gecko_says": "(V3) To the Moon!"}
        if "/contract/" in path:
            self.calls.append(path)
            coin_id = self.BY_CONTRACT.get(path.rsplit("/", 1)[1])
            if coin_id is None:
                raise coingecko.CoinGeckoError("coin not found", code="not_found")
            return {"id": coin_id}
        payload = super().__call__(path, params)
        if path.startswith("/coins/") and isinstance(payload, dict) and "id" in payload:
            platforms = self.COINS[payload["id"]].get("platforms", {})
            decimals = self.COINS[payload["id"]].get("decimals", 18)
            payload["detail_platforms"] = {
                platform: {"contract_address": contract, "decimal_place": decimals}
                for platform, contract in platforms.items()
            }
        return payload


# ------------------------------------------------------------------ puri


class Bip32Tests(unittest.TestCase):
    def test_official_vectors_give_the_official_addresses(self) -> None:
        native = bip32.parse_xpub(ZPUB)
        self.assertEqual(bip32.account_type(native, None), "native")
        receive = native.child(0)
        self.assertEqual(
            [bip32.address(receive.child(i), "native") for i in range(2)], ZPUB_RECEIVE
        )
        self.assertEqual(bip32.derive(native, "native", 1, 0), ZPUB_CHANGE_0)
        taproot = bip32.parse_xpub(TAPROOT_XPUB)
        self.assertEqual(
            bip32.derive(taproot, "taproot", 0, 0),
            "bc1p5cyxnuxmeuwuvkwfem96lqzszd02n6xdcjrs20cac6yqjjwudpxqkedrcr",
        )
        self.assertEqual(
            bip32.derive(taproot, "taproot", 1, 0),
            "bc1p3qkhfews2uk44qtvauqyr2ttdsw7svhkl9nkm9s9c3x4ax5h60wqwruhk7",
        )
        segwit = bip32.parse_xpub(
            "ypub6Ww3ibxVfGzLrAH1PNcjyAWenMTbbAosGNB6VvmSEgytSER9azLDWCxoJwW7Ke7icmiz"
            "BMXrzBx9979FfaHxHcrArf3zbeJJJUZPf663zsP"
        )
        self.assertEqual(
            bip32.derive(segwit, "segwit", 0, 0), "37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf"
        )
        legacy = bip32.parse_xpub(
            "xpub6BosfCnifzxcFwrSzQiqu2DBVTshkCXacvNsWGYJVVhhawA7d4R5WSWGFNbi8Aw6ZRc1"
            "brxMyWMzG3DSSSSoekkudhUd9yLb6qx39T9nMdj"
        )
        self.assertEqual(
            bip32.derive(legacy, "legacy", 0, 0), "1LqBGSKuX5yYUonjxT5qGfpUsXKYYWeabA"
        )

    def test_bad_keys_are_refused_with_a_reason(self) -> None:
        with self.assertRaisesRegex(bip32.XpubError, "privata"):
            bip32.parse_xpub("xprv9s21ZrQH143K3QTDL4LXw2F7HEK3wJUD2nW2nRk4stbPy6cq3jPP")
        with self.assertRaisesRegex(bip32.XpubError, "copia"):
            bip32.parse_xpub(ZPUB[:-1] + ("t" if ZPUB[-1] != "t" else "u"))
        key = bip32.parse_xpub(TAPROOT_XPUB)
        with self.assertRaisesRegex(bip32.XpubError, "tipo di conto"):
            bip32.account_type(key, None)
        with self.assertRaisesRegex(bip32.XpubError, "native"):
            bip32.account_type(bip32.parse_xpub(ZPUB), "taproot")


def with_key():
    """Una chiave Etherscan finta, qualunque sia il .env di chi esegue i test."""
    # Ricostruire Settings rilegge l'ambiente e annulla la chiave di test.
    return _temp.overridden_settings(
        etherscan_api_key="prova", evm_indexer_overrides={}
    )


class ReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(with_key())
        self.chain = FakeChain()
        self.enterContext(mock.patch.object(http, "request", side_effect=self.chain))
        self.enterContext(mock.patch.object(bitcoin, "PAUSE_SECONDS", 0))
        self.enterContext(mock.patch.object(evm, "PAUSE_SECONDS", 0))

    def test_bitcoin_reads_both_branches_up_to_twenty_empty_addresses(self) -> None:
        self.chain.btc[ZPUB_RECEIVE[1]] = (150_000_000, 50_000_000, 2)
        self.chain.btc[ZPUB_CHANGE_0] = (2_000, 0, 1)

        read = bitcoin.read_xpub(ZPUB, "native")

        self.assertEqual(read.quantity, Decimal("1.00002"))
        self.assertEqual(read.used, 2)
        # Ricezione: indici 0-21 (l'1 usato, poi 20 vuoti); resto: 0-20.
        self.assertEqual(read.scanned, 22 + 21)
        self.assertEqual(read.block, "975000")
        self.assertEqual([f["path"] for f in read.funded], ["0/1", "1/0"])

    def test_a_server_that_refuses_hands_over_to_the_next(self) -> None:
        self.chain.down.add("blockstream.info")
        read = bitcoin.read_xpub(ZPUB, "native")
        self.assertEqual(read.provider, "mempool.space")
        self.chain.down.add("mempool.space")
        with self.assertRaises(http.ReaderError):
            bitcoin.read_xpub(ZPUB, "native")

    def test_an_answer_for_another_address_is_not_a_balance(self) -> None:
        def wrong(method, url, **kwargs):
            payload = self.chain(method, url, **kwargs)
            if isinstance(payload, dict):
                payload["address"] = "bc1qaltro"
            return payload

        with (
            mock.patch.object(http, "request", side_effect=wrong),
            self.assertRaises(http.ReaderError) as caught,
        ):
            bitcoin.read_xpub(ZPUB, "native")
        self.assertEqual(caught.exception.error_code, "invalid_data")

    def test_evm_reads_native_and_tokens_matching_answers_by_id(self) -> None:
        self.chain.evm[("cronos", "native")] = 2 * 10**18
        self.chain.evm[("cronos", LCRO)] = 4_200 * 10**18
        tokens = {LCRO: 18, SPAM: 2}

        read = evm.read_balances(OWNER, "cronos", tokens)

        self.assertEqual(read.native, Decimal(2))
        self.assertEqual(read.tokens, {LCRO: Decimal(4200)})
        self.assertEqual(read.failed, [SPAM])
        self.assertEqual(read.block, "123456")

    def test_a_node_of_another_network_is_refused(self) -> None:
        self.chain.chain_ids["base"] = 1
        with self.assertRaisesRegex(http.ReaderError, "EVM_RPC_BASE"):
            evm.read_balances(OWNER, "base", {})

    def test_discovery_keeps_one_row_per_contract(self) -> None:
        self.chain.tokentx["cronos"] = [
            tokentx(LCRO.upper().replace("0X", "0x"), "LCRO", "Liquid CRO"),
            tokentx(LCRO, "LCRO", "Liquid CRO"),
            tokentx(SPAM, "Visit x.com", "Claim", 2),
        ]
        found = evm.discover_tokens(OWNER, "cronos")
        self.assertEqual(sorted(t["contract"] for t in found), sorted([LCRO, SPAM]))
        self.assertEqual(evm.discover_tokens(OWNER, "optimism"), [])
        with self.assertRaises(http.ReaderError):
            evm.discover_tokens(OWNER, "bsc")

    def test_spam_names_are_spotted(self) -> None:
        self.assertTrue(balances.looks_like_spam("Visit usdc-airdrop.com", None))
        self.assertTrue(balances.looks_like_spam(None, "Earn rewards at https://x"))
        self.assertTrue(balances.looks_like_spam("www`discord`gg/DCPrime", None))
        self.assertFalse(balances.looks_like_spam("LCRO", "Liquid CRO"))
        self.assertFalse(
            balances.looks_like_spam("WSTETH", "Wrapped liquid staked Ether 2.0")
        )


# ------------------------------------------------------------------ API


class WalletApiCase(CryptoApiCase):
    def setUp(self) -> None:
        super().setUp()
        self.fake = FakeCoinGeckoChains()
        self.enterContext(
            mock.patch.object(coingecko, "_request", side_effect=self.fake)
        )
        self.chain = FakeChain()
        self.enterContext(mock.patch.object(http, "request", side_effect=self.chain))
        self.enterContext(mock.patch.object(bitcoin, "PAUSE_SECONDS", 0))
        self.enterContext(mock.patch.object(evm, "PAUSE_SECONDS", 0))
        self.enterContext(mock.patch.object(solana, "PAUSE_SECONDS", 0))
        self.enterContext(with_key())
        cosmos.forget_registry()
        self.addCleanup(cosmos.forget_registry)
        self.enable()

    def wallet(self, family: str, addresses: list[dict], name: str = "Ledger") -> dict:
        return self.post(
            "/crypto/venues",
            {"name": name, "kind": "wallet", "family": family, "addresses": addresses},
        )

    def read(self, venue_id: str | None = None) -> dict:
        return self.post("/crypto/balances/read", {"venue_id": venue_id})

    def venue(self, venue_id: str) -> dict:
        return next(
            v for v in self.get("/crypto/venues")["results"] if v["id"] == venue_id
        )


class BitcoinWalletTests(WalletApiCase):
    def test_an_xpub_is_read_valued_and_its_coin_joins_the_registry(self) -> None:
        self.chain.btc[ZPUB_RECEIVE[0]] = (25_000_000, 0, 1)
        venue = self.wallet("bitcoin", [{"value": ZPUB}])

        outcome = self.read()

        self.assertEqual((outcome["ok"], outcome["failed"]), (1, 0))
        detail = self.venue(venue["id"])
        self.assertEqual(detail["kind"], "wallet")
        holding = detail["holdings"][0]
        self.assertEqual(
            (holding["asset"]["symbol"], holding["quantity"]), ("BTC", "0.25")
        )
        self.assertEqual(holding["source"], "chain")
        self.assertEqual(holding["network"], "bitcoin")
        # 0,25 BTC a 100 $ (prezzo corrente CoinGecko) per 0,9.
        self.assertAlmostEqual(detail["value_eur"], 22.5)
        address = detail["addresses"][0]
        self.assertEqual(address["account_type"], "native")
        self.assertNotIn("value", address)
        self.assertEqual(address["reads"][0]["block"], "975000")
        self.assertEqual(address["reads"][0]["detail"]["used"], 1)

    def test_a_failed_read_keeps_the_last_snapshot_and_says_so(self) -> None:
        self.chain.btc[ZPUB_RECEIVE[0]] = (25_000_000, 0, 1)
        venue = self.wallet("bitcoin", [{"value": ZPUB}])
        self.read()
        self.chain.down |= {"blockstream.info", "mempool.space"}

        outcome = self.read(venue["id"])

        self.assertEqual(outcome["failed"], 1)
        self.assertEqual(self.venue(venue["id"])["holdings"][0]["quantity"], "0.25")
        alerts = self.get("/crypto/overview")["alerts"]
        self.assertIn("crypto.read_failed", [a["code"] for a in alerts])
        check = self.get("/crypto/checks")["reads"][0]
        self.assertEqual(check["status"], "error")
        self.assertIsNotNone(check["ok_at"])

    def test_wrong_keys_never_create_a_venue(self) -> None:
        for value, family in (
            ("xprv9s21ZrQH143K3QTDL4LXw2F7HEK3wJUD2nW2nRk4stbPy6cq3jPP", "bitcoin"),
            (TAPROOT_XPUB, "bitcoin"),  # xpub senza tipo di conto
            ("0x123", "evm"),
        ):
            response = self.client.post(
                "/api/crypto/venues",
                json={
                    "name": "x",
                    "kind": "wallet",
                    "family": family,
                    "addresses": [{"value": value, "networks": ["ethereum"]}],
                },
            )
            self.assertEqual(response.status_code, 400, value)
        self.assertEqual(self.get("/crypto/venues")["results"], [])
        venue = self.wallet(
            "bitcoin", [{"value": TAPROOT_XPUB, "account_type": "taproot"}]
        )
        response = self.client.post(
            f"/api/crypto/venues/{venue['id']}/addresses",
            json={"value": OWNER, "family": "evm", "networks": ["ethereum"]},
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.put(
            f"/api/crypto/venues/{venue['id']}/balances", json={"balances": []}
        )
        self.assertEqual(response.status_code, 400)

    def test_addresses_stay_with_their_owner(self) -> None:
        venue = self.wallet("bitcoin", [{"value": ZPUB}])
        address_id = self.venue(venue["id"])["addresses"][0]["id"]
        self.switch_to_new_user("secondo", "password-secondo", crypto_enabled=True)
        self.assertEqual(self.get("/crypto/checks")["reads"], [])
        response = self.client.patch(
            f"/api/crypto/addresses/{address_id}", json={"label": "x"}
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.read()["reads"], [])


class EvmWalletTests(WalletApiCase):
    def setUp(self) -> None:
        super().setUp()
        self.chain.evm[("ethereum", "native")] = 10**18
        self.chain.evm[("optimism", "native")] = 5 * 10**17
        self.chain.evm[("ethereum", RETH)] = 2 * 10**18
        self.chain.evm[("ethereum", SPAM)] = 1_250
        self.chain.evm[("cronos", LCRO)] = 100 * 10**18
        self.chain.evm[("optimism", WSTETH_OP)] = 3 * 10**18
        self.chain.tokentx["ethereum"] = [
            tokentx(RETH, "rETH", "Rocket Pool ETH"),
            tokentx(SPAM, "Earn rewards at https://reth.farm", "x", 2),
        ]
        self.chain.tokentx["cronos"] = [tokentx(LCRO, "LCRO", "Liquid CRO")]
        self.chain.tokentx["optimism"] = [tokentx(WSTETH_OP, "WSTETH", "Wrapped stETH")]
        self.reth = self.add("rocket-pool-eth")

    def test_networks_are_separate_readings_and_tokens_are_recognised(self) -> None:
        venue = self.wallet(
            "evm",
            [
                {
                    "value": OWNER.upper().replace("0X", "0x"),
                    "networks": ["ethereum", "optimism", "cronos"],
                }
            ],
        )
        outcome = self.read()
        self.assertEqual((outcome["ok"], outcome["failed"]), (3, 0))

        held = {
            (h["asset"]["symbol"], h["network"]): h["quantity"]
            for h in self.venue(venue["id"])["holdings"]
        }
        self.assertEqual(
            held,
            {
                ("ETH", "ethereum"): "1",
                ("ETH", "optimism"): "0.5",
                ("RETH", "ethereum"): "2",
            },
        )
        checks = self.get("/crypto/checks")
        tokens = {t["contract"]: t for t in checks["tokens"]}
        self.assertEqual(set(tokens), {SPAM, LCRO, WSTETH_OP})
        self.assertTrue(tokens[SPAM]["spam"])
        self.assertEqual(tokens[SPAM]["quantity"], "12.5")
        self.assertEqual(tokens[LCRO]["coingecko_id"], "liquid-cro")
        # Lo spam non si cerca su CoinGecko.
        self.assertFalse(any(SPAM in call for call in self.fake.calls))
        alerts = [a["code"] for a in self.get("/crypto/overview")["alerts"]]
        self.assertIn("crypto.tokens_unrecognized", alerts)

        # Ignorato: sparisce dall'elenco, resta fra gli ignorati.
        self.client.post(
            "/api/crypto/tokens/ignore", json={"network": "ethereum", "contract": SPAM}
        )
        checks = self.get("/crypto/checks")
        self.assertNotIn(SPAM, [t["contract"] for t in checks["tokens"]])
        self.assertEqual([t["contract"] for t in checks["ignored"]], [SPAM])
        # Dopo la verifica non si legge piu', ma si puo' ancora ripristinare.
        self.read()
        ignored = self.get("/crypto/checks")["ignored"]
        self.assertEqual(
            [(t["contract"], t["quantity"]) for t in ignored], [(SPAM, None)]
        )

        # Riconosciuto da CoinGecko: entra in anagrafica e nel valore, subito.
        added = self.post(
            "/crypto/tokens/recognize", {"network": "cronos", "contract": LCRO}
        )
        self.assertEqual(added["asset"]["coingecko_id"], "liquid-cro")
        held = {
            h["asset"]["symbol"]: h["quantity"]
            for h in self.venue(venue["id"])["holdings"]
        }
        self.assertEqual(held["LCRO"], "100")

        # Il wstETH di Optimism e' un altro id su CoinGecko: l'amministratore lo associa.
        wsteth = self.add("wrapped-steth")
        self.post(
            "/crypto/tokens/link",
            {"network": "optimism", "contract": WSTETH_OP, "asset_id": wsteth["id"]},
        )
        self.assertEqual(self.get("/crypto/checks")["tokens"], [])
        held = {
            (h["asset"]["symbol"], h["network"]): h["quantity"]
            for h in self.venue(venue["id"])["holdings"]
        }
        self.assertEqual(held[("WSTETH", "optimism")], "3")

        # Il saldo sparito diventa zero alla lettura dopo.
        self.chain.evm[("ethereum", RETH)] = 0
        self.read()
        held = {h["asset"]["symbol"] for h in self.venue(venue["id"])["holdings"]}
        self.assertNotIn("RETH", held)

    def test_a_token_that_does_not_answer_keeps_its_last_balance(self) -> None:
        venue = self.wallet("evm", [{"value": OWNER, "networks": ["ethereum"]}])
        self.read()
        del self.chain.evm[("ethereum", RETH)]

        self.read()

        held = {
            h["asset"]["symbol"]: h["quantity"]
            for h in self.venue(venue["id"])["holdings"]
        }
        self.assertEqual(held["RETH"], "2")
        read = self.get("/crypto/checks")["reads"][0]
        self.assertEqual(read["status"], "ok")
        self.assertIn("non hanno risposto", read["message"])
        # Uno spam che non risponde non e' una notizia.
        self.chain.evm[("ethereum", RETH)] = 2 * 10**18
        del self.chain.evm[("ethereum", SPAM)]
        self.read()
        self.assertIsNone(self.get("/crypto/checks")["reads"][0]["message"])

    def test_a_failed_discovery_still_reads_the_known_tokens(self) -> None:
        venue = self.wallet("evm", [{"value": OWNER, "networks": ["ethereum"]}])
        self.chain.down.add("api.etherscan.io")
        self.chain.down.add("eth.blockscout.com")

        self.read()

        held = {h["asset"]["symbol"] for h in self.venue(venue["id"])["holdings"]}
        self.assertEqual(held, {"ETH", "RETH"})
        read = self.get("/crypto/checks")["reads"][0]
        self.assertIn("Token nuovi non cercati", read["message"])

    def test_a_network_taken_away_takes_its_balances(self) -> None:
        venue = self.wallet(
            "evm", [{"value": OWNER, "networks": ["ethereum", "optimism"]}]
        )
        self.read()
        address = self.venue(venue["id"])["addresses"][0]

        self.client.patch(
            f"/api/crypto/addresses/{address['id']}", json={"networks": ["ethereum"]}
        )

        networks_left = {h["network"] for h in self.venue(venue["id"])["holdings"]}
        self.assertEqual(networks_left, {"ethereum"})
        self.assertEqual(
            [r["network"] for r in self.get("/crypto/checks")["reads"]], ["ethereum"]
        )

    def test_a_contract_never_seen_is_linked_from_the_node(self) -> None:
        """Su Base nessun indicizzatore gratuito elenca i token: il wstETH c'e'
        ma la lettura non lo vede. Associato, i decimali vengono dal nodo."""
        venue = self.wallet("evm", [{"value": OWNER, "networks": ["base"]}])
        self.chain.evm[("base", WSTETH_BASE)] = 7 * 10**17
        self.read()
        held = {h["asset"]["symbol"] for h in self.venue(venue["id"])["holdings"]}
        self.assertNotIn("WSTETH", held)
        wsteth = self.add("wrapped-steth")

        self.chain.meta[("base", WSTETH_BASE)] = ("wstETH", 18)
        self.post(
            "/crypto/tokens/link",
            {"network": "base", "contract": WSTETH_BASE, "asset_id": wsteth["id"]},
        )
        self.read()

        held = {
            (h["asset"]["symbol"], h["network"]): h["quantity"]
            for h in self.venue(venue["id"])["holdings"]
        }
        self.assertEqual(held[("WSTETH", "base")], "0.7")

    def test_a_contract_that_is_not_a_token_is_refused(self) -> None:
        wsteth = self.add("wrapped-steth")
        for contract, meta in (
            (SPAM, None),
            (WSTETH_BASE, ("", 18)),
            (RETH, ("X", 77)),
        ):
            if meta:
                self.chain.meta[("base", contract)] = meta
            response = self.client.post(
                "/api/crypto/tokens/link",
                json={
                    "network": "base",
                    "contract": contract,
                    "asset_id": wsteth["id"],
                },
            )
            self.assertEqual(response.status_code, 400, contract)
            self.assertIn("non risponde come un token", response.json()["detail"])
        # Fuori da EVM serve ancora una lettura che l'abbia visto.
        response = self.client.post(
            "/api/crypto/tokens/link",
            json={"network": "solana", "contract": MSOL, "asset_id": wsteth["id"]},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("mai letto", response.json()["detail"])

    def test_linking_is_for_the_administrator(self) -> None:
        self.wallet("evm", [{"value": OWNER, "networks": ["optimism"]}])
        self.read()
        self.switch_to_new_user("secondo", "password-secondo", crypto_enabled=True)
        response = self.client.post(
            "/api/crypto/tokens/link",
            json={
                "network": "optimism",
                "contract": WSTETH_OP,
                "asset_id": self.reth["id"],
            },
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post("/api/crypto/providers/check")
        self.assertEqual(response.status_code, 403)


# ------------------------------------------------------------------ C2b


class SolanaCosmosPureTests(unittest.TestCase):
    def test_bech32_follows_bip173_and_keeps_the_bytes_across_prefixes(self) -> None:
        hrp, _ = cosmos.bech32_decode("abcdef1qpzry9x8gf2tvdw0s3jn54khce6mua7lmqqqxw")
        self.assertEqual(hrp, "abcdef")
        self.assertEqual(cosmos.bech32_encode("a", b""), "a12uel5l")
        hub = cosmos_address("cosmos")
        chain, address = cosmos.parse_address(hub.upper())
        self.assertEqual((chain.id, address), ("cosmoshub", hub))
        osmo = cosmos.sibling(hub, networks.COSMOS_CHAINS["osmosis"])
        self.assertEqual(osmo, cosmos_address("osmo"))
        self.assertEqual(cosmos.bech32_decode(osmo)[1], COSMOS_BYTES)
        typo = hub[:-1] + ("q" if hub[-1] != "q" else "p")
        with self.assertRaisesRegex(ValueError, "battitura"):
            cosmos.parse_address(typo)
        with self.assertRaisesRegex(ValueError, "venue manuale"):
            cosmos.parse_address(cosmos_address("stride"))

    def test_solana_addresses_and_token_keys_keep_their_case(self) -> None:
        self.assertEqual(solana.normalize_address(f" {SOL_OWNER} "), SOL_OWNER)
        self.assertEqual(
            solana.normalize_address("11111111111111111111111111111111"),
            "11111111111111111111111111111111",
        )
        for wrong in (OWNER, "abc", SOL_OWNER + "0"):
            with self.assertRaises(ValueError):
                solana.normalize_address(wrong)
        self.assertEqual(networks.normalize_contract("solana", MSOL), MSOL)
        self.assertEqual(
            networks.normalize_contract("osmosis", STATOM_IBC.lower()), STATOM_IBC
        )
        self.assertEqual(
            networks.normalize_contract("ethereum", "0x" + RETH[2:].upper()), RETH
        )
        with self.assertRaises(ValueError):
            networks.normalize_contract("solana", RETH)
        self.assertEqual(networks.family_of("cryptoorgchain"), "cosmos")


class SolanaCosmosReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.chain = FakeChain()
        self.enterContext(mock.patch.object(http, "request", side_effect=self.chain))
        self.enterContext(mock.patch.object(solana, "PAUSE_SECONDS", 0))
        cosmos.forget_registry()
        self.addCleanup(cosmos.forget_registry)

    def test_solana_sums_the_accounts_of_a_mint_on_both_programs(self) -> None:
        self.chain.sol_native = 1_500_000_000
        self.chain.sol_tokens[(MSOL, "conto-a")] = (2_000_000_000, 9)
        self.chain.sol_tokens[(MSOL, "2022-conto-b")] = (500_000_000, 9)

        read = solana.read_balances(SOL_OWNER)

        self.assertEqual(read.native, Decimal("1.5"))
        self.assertEqual(read.tokens, {MSOL: (Decimal("2.5"), 9)})
        self.assertEqual(read.slot, "300000001")
        self.chain.sol_genesis = "devnet"
        with self.assertRaisesRegex(http.ReaderError, "SOLANA_RPC_URL"):
            solana.read_balances(SOL_OWNER)

    def test_cosmos_follows_the_pages_and_checks_the_chain(self) -> None:
        osmo = cosmos_address("osmo")
        self.chain.cosmos[("osmosis", osmo)] = {
            "uosmo": 34_622,
            STATOM_IBC.lower(): 49_289_106,
            LUNC_IBC: 52_061_772_384,
        }

        read = cosmos.read_balances(osmo)

        self.assertEqual(
            read.balances,
            {"uosmo": 34_622, STATOM_IBC: 49_289_106, LUNC_IBC: 52_061_772_384},
        )
        self.assertEqual(read.height, "4242")
        self.chain.cosmos_chain_ids["osmosis"] = "osmo-test-5"
        with self.assertRaisesRegex(http.ReaderError, "COSMOS_LCD_OSMOSIS"):
            cosmos.read_balances(osmo)

    def test_a_trace_is_asked_in_the_new_form_then_the_old(self) -> None:
        self.chain.traces[USDC_HOPS[4:]] = {
            "kind": "denoms",
            "payload": {
                "denom": {
                    "base": "uusdc",
                    "trace": [
                        {"port_id": "transfer", "channel_id": "channel-569"},
                        {"port_id": "transfer", "channel_id": "channel-2"},
                    ],
                }
            },
        }
        self.chain.traces[HAVA_IBC[4:]] = {
            "kind": "denom_traces",
            "payload": {
                "denom_trace": {"path": "transfer/channel-122", "base_denom": "uhava"}
            },
        }
        self.assertEqual(
            cosmos.denom_trace("cosmoshub", USDC_HOPS),
            {"path": "transfer/channel-569/transfer/channel-2", "base": "uusdc"},
        )
        self.assertEqual(
            cosmos.denom_trace("osmosis", HAVA_IBC),
            {"path": "transfer/channel-122", "base": "uhava"},
        )
        self.assertIsNone(cosmos.denom_trace("osmosis", LUNC_IBC))
        self.assertIsNone(cosmos.denom_trace("osmosis", "uosmo"))


class SolanaCosmosWalletTests(WalletApiCase):
    def add_asset(self, coingecko_id: str) -> dict:
        return self.post("/crypto/assets", {"coingecko_id": coingecko_id})["asset"]

    def holdings(self, venue_id: str) -> dict[str, str]:
        return {
            h["asset"]["symbol"]: h["quantity"]
            for h in self.venue(venue_id)["holdings"]
        }

    def test_a_solana_wallet_reads_sol_and_recognizes_the_mint(self) -> None:
        self.add_asset("msol")
        self.chain.sol_native = 25_766_312
        self.chain.sol_tokens[(MSOL, "conto-a")] = (30_731_618_009, 9)
        self.chain.sol_tokens[(SOL_SPAM, "conto-b")] = (1_000, 6)
        venue = self.wallet("solana", [{"value": SOL_OWNER}], name="Solana")

        outcome = self.read()

        self.assertEqual((outcome["ok"], outcome["failed"]), (1, 0))
        self.assertEqual(
            self.holdings(venue["id"]), {"SOL": "0.025766312", "MSOL": "30.731618009"}
        )
        address = self.venue(venue["id"])["addresses"][0]
        self.assertEqual(
            (address["family"], address["networks"]), ("solana", ["solana"])
        )
        self.assertEqual(address["display"], SOL_OWNER)
        token = self.get("/crypto/checks")["tokens"][0]
        self.assertEqual((token["network"], token["contract"]), ("solana", SOL_SPAM))
        self.assertEqual(token["quantity"], "0.001")
        # Il mint si cerca su CoinGecko come un contratto, senza minuscole.
        self.assertIn(f"/coins/solana/contract/{SOL_SPAM}", self.fake.calls)
        self.client.post(
            "/api/crypto/tokens/ignore",
            json={"network": "solana", "contract": SOL_SPAM, "ignored": True},
        ).raise_for_status()
        self.assertEqual(self.get("/crypto/checks")["tokens"], [])

    def test_a_cosmos_wallet_recognizes_tokens_by_their_full_denomination(
        self,
    ) -> None:
        self.add_asset("stride-staked-atom")
        self.add_asset("terra-luna")
        osmo = cosmos_address("osmo")
        self.chain.registry["osmosis"] += [
            {
                "denom": LUNC_IBC,
                "symbol": "LUNC",
                "decimals": 6,
                "coingecko_id": "terra-luna",
            },
            {"denom": HAVA_IBC, "symbol": "HAVA", "name": "Hava", "decimals": 6},
        ]
        self.chain.traces[USDC_HOPS[4:]] = {
            "kind": "denom_traces",
            "payload": {
                "denom_trace": {"path": "transfer/channel-9", "base_denom": "uusdc"}
            },
        }
        self.chain.cosmos[("osmosis", osmo)] = {
            "uosmo": 34_622,
            STATOM_IBC: 49_289_106,
            LUNC_IBC: 52_061_772_384,
            HAVA_IBC: 34_045_144_280,
            USDC_HOPS: 1_205,
        }
        venue = self.wallet("cosmos", [{"value": osmo.upper()}], name="Osmosis")

        self.read()

        self.assertEqual(
            self.holdings(venue["id"]),
            {
                "OSMO": "0.034622",
                "STATOM": "49.289106",
                "LUNC": "52061.772384",
            },
        )
        address = self.venue(venue["id"])["addresses"][0]
        self.assertEqual((address["display"], address["networks"]), (osmo, ["osmosis"]))
        sources = {
            (c["network"], c["contract"]): c["source"]
            for asset in self.get("/crypto/assets")["results"]
            for c in self.get(f"/crypto/assets/{asset['id']}").get("contracts", [])
        }
        self.assertEqual(sources[("osmosis", STATOM_IBC)], "coingecko")
        self.assertEqual(sources[("osmosis", LUNC_IBC)], "chain_registry")
        tokens = {t["contract"]: t for t in self.get("/crypto/checks")["tokens"]}
        self.assertEqual(set(tokens), {HAVA_IBC, USDC_HOPS})
        self.assertEqual(
            (tokens[HAVA_IBC]["symbol"], tokens[HAVA_IBC]["quantity"]),
            ("HAVA", "34045.14428"),
        )
        self.assertFalse(tokens[HAVA_IBC]["raw_quantity"])
        # Fuori dal registry: quantita' grezza, e da dove viene come nome.
        self.assertTrue(tokens[USDC_HOPS]["raw_quantity"])
        self.assertEqual(tokens[USDC_HOPS]["quantity"], "1205")
        self.assertEqual(tokens[USDC_HOPS]["name"], "uusdc via transfer/channel-9")

    def test_a_manual_venue_becomes_a_wallet_and_back(self) -> None:
        osmo_asset = self.add_asset("osmosis")
        venue = self.post(
            "/crypto/venues",
            {
                "name": "Osmosis",
                "kind": "manual",
                "balances": [{"asset_id": osmo_asset["id"], "quantity": "5"}],
            },
        )
        osmo = cosmos_address("osmo")
        self.chain.cosmos[("osmosis", osmo)] = {"uosmo": 2_000_000}

        linked = self.post(
            f"/crypto/venues/{venue['id']}/link", {"family": "cosmos", "value": osmo}
        )

        self.assertEqual(linked["networks"], ["osmosis"])
        detail = self.venue(venue["id"])
        self.assertEqual(detail["kind"], "wallet")
        # Fino alla prima lettura riuscita resta il dichiarato.
        self.assertEqual(self.holdings(venue["id"]), {"OSMO": "5"})
        self.chain.down.add("rest.cosmos.directory")
        self.read(venue["id"])
        self.assertEqual(self.holdings(venue["id"]), {"OSMO": "5"})
        self.chain.down.clear()
        self.read(venue["id"])
        self.assertEqual(self.holdings(venue["id"]), {"OSMO": "2"})
        self.assertEqual(
            {h["source"] for h in self.venue(venue["id"])["holdings"]}, {"chain"}
        )

        self.client.delete(f"/api/crypto/addresses/{linked['id']}").raise_for_status()

        detail = self.venue(venue["id"])
        self.assertEqual(detail["kind"], "manual")
        self.assertEqual(self.holdings(venue["id"]), {"OSMO": "2"})
        self.assertEqual({h["source"] for h in detail["holdings"]}, {"manual"})

    def test_only_a_manual_venue_in_self_custody_is_linked(self) -> None:
        venue = self.post(
            "/crypto/venues", {"name": "Nexo", "kind": "manual", "custody": "platform"}
        )
        response = self.client.post(
            f"/api/crypto/venues/{venue['id']}/link",
            json={"family": "solana", "value": SOL_OWNER},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.venue(venue["id"])["kind"], "manual")
        mine = self.post("/crypto/venues", {"name": "Solana", "kind": "manual"})
        response = self.client.post(
            f"/api/crypto/venues/{mine['id']}/link",
            json={"family": "solana", "value": "non-un-indirizzo"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.venue(mine["id"])["kind"], "manual")

    def test_the_same_key_is_offered_on_the_other_chains(self) -> None:
        hub = self.post("/crypto/venues", {"name": "Cosmos Hub", "kind": "manual"})
        self.post("/crypto/venues", {"name": "Crypto.org", "kind": "manual"})
        self.chain.cosmos[("cosmoshub", cosmos_address("cosmos"))] = {"uatom": 1}

        result = self.get("/crypto/cosmos/siblings", address=cosmos_address("osmo"))

        self.assertEqual(result["network"], "osmosis")
        rows = {r["network"]: r for r in result["siblings"]}
        self.assertEqual(rows["cosmoshub"]["address"], cosmos_address("cosmos"))
        self.assertEqual(rows["cosmoshub"]["venue_id"], hub["id"])
        self.assertTrue(rows["cosmoshub"]["exists"])
        self.assertEqual(rows["cryptoorgchain"]["address"], cosmos_address("cro"))
        self.assertFalse(rows["cryptoorgchain"]["exists"])
        self.assertIsNotNone(rows["cryptoorgchain"]["venue_id"])
        self.assertEqual(len(result["venues"]), 2)


class ProviderCheckTests(WalletApiCase):
    def test_every_endpoint_is_tried_with_public_data_only(self) -> None:
        self.chain.tokentx = {
            n: [tokentx(RETH, "rETH", "Rocket Pool ETH")] for n in networks.EVM_NETWORKS
        }
        self.wallet("evm", [{"value": OWNER, "networks": ["ethereum"]}])
        result = self.post("/crypto/providers/check", {})
        self.assertEqual(result["failed"], 0)
        roles = {(c["role"], c["network"]) for c in result["checks"]}
        self.assertIn(("saldi Bitcoin", "bitcoin"), roles)
        self.assertIn(("saldi (JSON-RPC)", "cronos"), roles)
        self.assertIn(("saldi e token (JSON-RPC)", "solana"), roles)
        self.assertIn(("saldi (LCD)", "cryptoorgchain"), roles)
        self.assertIn(("chi è un token (chain-registry)", "osmosis"), roles)
        exchanges = {c["provider"] for c in result["checks"] if c["network"] is None}
        self.assertEqual(exchanges, {"CoinGecko", "Bybit EU", "OKX EEA"})
        unavailable = {
            c["network"] for c in result["checks"] if c["status"] == "unavailable"
        }
        self.assertEqual(unavailable, {"base", "bsc"})
        self.assertFalse(any(OWNER[2:] in call for call in self.chain.calls))


if __name__ == "__main__":
    unittest.main()
