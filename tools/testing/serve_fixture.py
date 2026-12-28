"""Backend reale della prova E2E, con provider guasto simulato e rete bloccata.

Non è un'opzione dell'app in produzione: è avviato solo dal runner di verifica.
"""

import argparse
import io
import os
import sys
import zipfile
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from offline import OfflineGuard  # noqa: E402


def main():
    if os.getenv("APP_TEST_INSTANCE") != "1" or not os.getenv("DATA_DIR"):
        raise SystemExit(
            "Avviare soltanto tramite tools/checks/run-invariants.sh --e2e"
        )
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--simulate-failure", action="store_true")
    args = parser.parse_args()
    import uvicorn

    from app.services.errors import ServiceError
    from app.services.morningstar import MorningstarDataError
    from app.services.providers import DataProviderError

    class UnavailableProvider:
        def download_history(self, symbol, *args, **kwargs):
            if symbol == "IT0000000098":
                from app.services.price_validation import validated_prices
                from app.services.providers import ProviderPayload

                return ProviderPayload(
                    metadata={
                        "provider": "borsaitaliana",
                        "symbol": symbol,
                        "currency": "EUR",
                    },
                    prices=validated_prices(
                        "borsaitaliana",
                        symbol,
                        [
                            {"trade_date": "2026-01-05", "close": None},
                            {
                                "trade_date": "2026-01-06",
                                "close": 102,
                                "fetched_at": "2026-01-06T20:00:00Z",
                            },
                            {"trade_date": "2026-01-07", "close": None},
                        ],
                    ),
                )
            raise DataProviderError(
                "Provider di prova non raggiungibile. I dati già salvati restano consultabili.",
                code="network",
            )

    override = (
        patch(
            "app.services.market_downloads.get_provider",
            return_value=UnavailableProvider(),
        )
        if args.simulate_failure
        else nullcontext()
    )
    factor_calls = {}

    def factor_download(provider):
        fixture_dir = ROOT / "backend/tests/fixtures/factors"
        factor_calls[provider] = factor_calls.get(provider, 0) + 1
        if provider == "ecb_estr":
            return (fixture_dir / "ecb-estr.csv").read_bytes()
        if provider == "french_developed" and factor_calls[provider] > 1:
            raise ServiceError(
                "Fonte fattoriale di prova non raggiungibile; revisione precedente conservata."
            )
        filename = (
            "french-momentum.csv"
            if provider == "french_momentum"
            else "french-developed.csv"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("data.csv", (fixture_dir / filename).read_text())
        return buffer.getvalue()

    factor_override = (
        patch(
            "app.services.factors.service.download_source", side_effect=factor_download
        )
        if args.simulate_failure
        else nullcontext()
    )
    # Runtime checks exercise the real supervisor/API, with deterministic probe
    # outcomes. Live adapters remain exclusively opt-in in production.
    from app.runtime_checks.manager import runtime_checks
    from app.runtime_checks.models import StepResult

    def runtime_probe(step, work, run, cancel, deadline):
        cancel.wait(0.35)
        if step["kind"] == "morningstar" and step["step"] == "history":
            return StepResult(status="failed", code="authentication")
        if step["step"] == "history":
            return StepResult(
                status="passed",
                count=30,
                rows_received=32,
                rows_usable=30,
                rows_duplicate=1,
                rows_excluded=1,
                warnings=["Finestra della fonte più ampia del periodo richiesto."],
                first_date=run["start_date"],
                last_date=run["end_date"],
                currency="EUR",
                preview=[{"date": run["end_date"], "close": 123.45}],
            )
        return StepResult(status="passed", count=3)

    runtime_override = (
        patch.object(runtime_checks, "runner", side_effect=runtime_probe)
        if args.simulate_failure
        else nullcontext()
    )
    from app.services.automation import automation

    def automation_download(item, policy, now):
        from time import sleep

        sleep(3)
        return {
            "status": "error",
            "message": "Provider di prova non raggiungibile; cache conservata.",
        }

    crypto_override = ExitStack()
    for fake in crypto_fakes() if args.simulate_failure else []:
        crypto_override.enter_context(fake)
    automation_override = (
        patch.object(automation, "downloader", side_effect=automation_download)
        if args.simulate_failure
        else nullcontext()
    )
    if args.simulate_failure:
        from app.db.instrument_cards import insert_instrument_card
        from app.db.schema import init_db

        init_db()
        insert_instrument_card(
            {
                "primary_identifier": "IT0005425233",
                "primary_identifier_type": "isin",
                "isin": "IT0005425233",
                "name": "Collaudo prezzo manuale",
                "instrument_type": "bond",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )
        insert_instrument_card(
            {
                "primary_identifier": "IT0000000098",
                "primary_identifier_type": "isin",
                "isin": "IT0000000098",
                "name": "Collaudo prezzi mancanti",
                "instrument_type": "bond",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )
        from app.db.cache import upsert_prices

        upsert_prices(
            "borsaitaliana",
            "IT0000000098",
            [
                {
                    "trade_date": "2026-01-05",
                    "close": 100,
                    "fetched_at": "2026-01-05T20:00:00Z",
                }
            ],
        )
    # Il dialogo delle novità coprirebbe le pagine dei collaudi: per gli utenti
    # della fixture le novità della versione in uso risultano già viste.
    from app.db.connection import get_connection
    from app.db.schema import init_db as prepare_db
    from app.version import APP_VERSION

    prepare_db()
    with get_connection() as connection:
        connection.execute("UPDATE users SET last_seen_version = ?", (APP_VERSION,))
    with (
        OfflineGuard(report_path=os.environ["APP_OFFLINE_VIOLATIONS"]) as guard,
        override,
        patch(
            "app.services.morningstar.MorningstarDataService.fetch_history",
            side_effect=MorningstarDataError(
                "Provider di prova non disponibile.", code="network"
            ),
        )
        if args.simulate_failure
        else nullcontext(),
        factor_override,
        runtime_override,
        automation_override,
        crypto_override,
    ):
        uvicorn.run("app.main:app", host="127.0.0.1", port=args.port)
    if guard.attempts:
        raise SystemExit("Chiamata esterna imprevista durante la verifica E2E")


def crypto_fakes():
    """CoinGecko e Yahoo finti per la sezione Cripto: tre asset, prezzi fissi.

    Le date sono relative a oggi, come quelle che darebbero i fornitori veri.
    La serie di controllo di ETH si allontana del 10% negli ultimi quattro
    giorni: e' il caso «diverge» che il collaudo controlla.
    """
    from datetime import UTC, date, datetime, timedelta

    from app.services.providers import DataProviderError, ProviderPayload

    coins = {
        "bitcoin": ("btc", "Bitcoin", None, ["Layer 1 (L1)"], 60000.0),
        "ethereum": ("eth", "Ethereum", None, ["Smart Contract Platform"], 3000.0),
        "usd-coin": (
            "usdc",
            "USDC",
            "ethereum",
            ["Stablecoins", "USD Stablecoin"],
            1.0,
        ),
        "osmosis": ("osmo", "Osmosis", "osmosis", [], 0.5),
    }
    yahoo = {f"{v[0].upper()}-USD": v[4] for v in coins.values()}

    def coingecko(path, params=None):
        if path == "/search":
            text = params["query"].lower()
            return {
                "coins": [
                    {
                        "id": key,
                        "symbol": v[0].upper(),
                        "name": v[1],
                        "market_cap_rank": rank,
                    }
                    for rank, (key, v) in enumerate(coins.items(), start=1)
                    if text in v[1].lower() or text in key
                ]
            }
        if path == "/simple/price":
            stamp = int(datetime.now(UTC).timestamp()) - 120
            return {
                key: {"usd": coins[key][4], "last_updated_at": stamp}
                for key in params["ids"].split(",")
                if key in coins
            }
        if path == "/ping":
            return {"gecko_says": "(V3) To the Moon!"}
        if "/contract/" in path:
            from app.services.crypto.coingecko import CoinGeckoError

            if path.rsplit("/", 1)[1] == CHAIN_USDC:
                return {"id": "usd-coin"}
            raise CoinGeckoError("coin not found", code="not_found")
        coin_id = path.split("/")[2]
        symbol, name, platform, categories, price = coins[coin_id]
        if path.endswith("/market_chart"):
            today = datetime.combine(datetime.now(UTC).date(), datetime.min.time(), UTC)
            points = []
            for back in range(40, -1, -1):
                moment = today - timedelta(days=back)
                value = price * (1.10 if coin_id == "ethereum" and back < 4 else 1.0)
                points.append([int(moment.timestamp() * 1000), value])
            return {"prices": points}
        return {
            "id": coin_id,
            "symbol": symbol,
            "name": name,
            "asset_platform_id": platform,
            "categories": categories,
            "image": {},
        }

    def yahoo_history(symbol, start, end):
        if symbol not in yahoo:
            raise DataProviderError("Nessuna quotazione.", code="empty_data")
        today = datetime.now(UTC).date()
        first = max(start, today - timedelta(days=40))
        rows = []
        day = first
        while day < today:
            rows.append(
                {
                    "trade_date": day.isoformat(),
                    "close": yahoo[symbol],
                    "adj_close": yahoo[symbol],
                    "fetched_at": f"{day.isoformat()}T23:59:00+00:00",
                }
            )
            day += timedelta(days=1)
        return ProviderPayload(
            metadata={
                "provider": "yahoo",
                "symbol": symbol,
                "currency": "USD",
                "source_timezone": "UTC",
            },
            prices=rows,
        )

    def usd_rate():
        from app.db.cache import upsert_prices

        today = date.today()
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": (today - timedelta(days=back)).isoformat(),
                    "close": 0.9,
                    "adj_close": 0.9,
                    "fetched_at": "2026-01-01T00:00:00+00:00",
                }
                for back in range(1, 6)
            ],
        )
        return {"status": "updated", "rate": 0.9, "rate_date": None, "message": None}

    return [
        *chain_fakes(),
        patch("app.services.crypto.coingecko._request", side_effect=coingecko),
        patch("app.services.crypto.coingecko.download_logo", return_value=None),
        patch("app.services.crypto.prices.yahoo_history", side_effect=yahoo_history),
        patch("app.services.crypto.prices._refresh_usd", side_effect=usd_rate),
    ]


#: Indirizzi e contratti della catena finta. L'indirizzo Bitcoin e' il primo
#: dei vettori di prova di BIP84 (seme «abandon … about»): pubblico, di nessuno.
CHAIN_BTC = "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
CHAIN_USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
CHAIN_SPAM = "0x00000000000000000000000000000000000005a1"
CHAIN_OSMO = "osmo1ut3w9chzut3w9chzut3w9chzut3w9chzmt3vvc"


#: Le chiavi dell'exchange finto: la prima in sola lettura, la seconda no.
EXCHANGE_READ_ONLY = "E2E-READONLY-KEY"
EXCHANGE_TRADE = "E2E-TRADE-KEY"


def exchange_answer(url, headers):
    """Bybit EU finto: chiave, scadenza fra 10 giorni, spot e Funding.

    Le firme non si controllano qui (lo fanno i test del backend): 0,1 BTC e
    50 € nel conto unificato, 3 «XYZ» in Funding, un ticker che nessun asset
    porta e che il collaudo associa a USDC.
    """
    from datetime import UTC, datetime, timedelta

    path = url.split("api.bybit.eu", 1)[1].split("?", 1)[0]
    key = (headers or {}).get("X-BAPI-API-KEY")
    if path == "/v5/market/time":
        return {"retCode": 0, "result": {}}
    if key not in (EXCHANGE_READ_ONLY, EXCHANGE_TRADE):
        return {"retCode": 10003, "retMsg": "API key is invalid."}
    if path == "/v5/user/query-api":
        return {
            "retCode": 0,
            "result": {
                "readOnly": 1 if key == EXCHANGE_READ_ONLY else 0,
                "permissions": {"Spot": ["SpotTrade"], "Wallet": ["AccountTransfer"]},
                "ips": ["*"],
                "expiredAt": (
                    datetime.now(UTC) + timedelta(days=10, hours=1)
                ).isoformat(),
                "note": "E2E",
                "uta": 1,
            },
        }
    if path == "/v5/account/wallet-balance":
        coins = [
            {"coin": "BTC", "walletBalance": "0.1"},
            {"coin": "EUR", "walletBalance": "50"},
        ]
        return {"retCode": 0, "result": {"list": [{"coin": coins}]}}
    if path == "/v5/asset/transfer/query-account-coins-balance":
        return {
            "retCode": 0,
            "result": {"balance": [{"coin": "XYZ", "walletBalance": "3"}]},
        }
    return {"retCode": 10005, "retMsg": "Permission denied"}


def chain_fakes():
    """Esplora, nodi JSON-RPC, indicizzatori ed exchange finti per il collaudo.

    Ogni xpub ha 0,25 BTC sul primo indirizzo di ricezione (se e' quello dei
    vettori di BIP84); ogni indirizzo EVM ha 1 ETH su Ethereum, 100 USDC (che
    CoinGecko riconosce dal contratto) e un token di spam. Su Osmosis
    l'indirizzo CHAIN_OSMO ha 2 OSMO; gli altri conti Cosmos non esistono.
    L'exchange e' in exchange_answer; la chiave maestra e' una chiave Fernet
    usa e getta.
    """
    from types import SimpleNamespace

    from cryptography.fernet import Fernet

    from app.services.crypto import networks

    rpc_hosts = {n.default_rpc: n for n in networks.EVM_NETWORKS.values()}

    def request(method, url, *, params=None, json=None, label, headers=None):
        if url.startswith(networks.COSMOS_REGISTRY):
            chain = networks.COSMOS_CHAINS[url.rsplit("/", 1)[1]]
            native = {
                "denom": chain.native_denom,
                "symbol": chain.native_symbol,
                "decimals": chain.native_decimals,
                "coingecko_id": chain.native_coingecko_id,
            }
            return {"chain": {"assets": [native]}}
        if url.startswith(networks.COSMOS_LCD):
            chain_id = url[len(networks.COSMOS_LCD) + 1 :].split("/", 1)[0]
            if url.endswith("/blocks/latest"):
                header = {"chain_id": networks.COSMOS_CHAINS[chain_id].chain_id}
                return {"sdk_block": {"header": {**header, "height": "75000000"}}}
            address = url.rsplit("/", 1)[1]
            if address != CHAIN_OSMO:
                from app.services.crypto.readers.http import ReaderError

                raise ReaderError("non trovato", code="not_found")
            if "/accounts/" in url:
                return {"account": {"address": address}}
            return {
                "balances": [{"denom": "uosmo", "amount": "2000000"}],
                "pagination": {"next_key": None},
            }
        if "api.bybit.eu" in url:
            return exchange_answer(url, headers)
        if "okx.com" in url:
            return {"code": "0", "data": [{"ts": "1"}]}
        if "/address/" in url:
            address = url.rsplit("/", 1)[1]
            funded = 25_000_000 if address == CHAIN_BTC else 0
            stats = {
                "funded_txo_sum": funded,
                "spent_txo_sum": 0,
                "tx_count": 1 if funded else 0,
            }
            empty = {"funded_txo_sum": 0, "spent_txo_sum": 0, "tx_count": 0}
            return {"address": address, "chain_stats": stats, "mempool_stats": empty}
        if url.endswith("/blocks/tip/height"):
            return 975_000
        if method == "POST":
            network = rpc_hosts[url]
            answers = []
            for call in json:
                name, args = call["method"], call["params"]
                if name == "eth_chainId":
                    value = hex(network.chain_id)
                elif name == "eth_blockNumber":
                    value = hex(21_000_000)
                elif name == "eth_getBalance":
                    value = hex(10**18 if network.id == "ethereum" else 0)
                else:
                    contract = args[0]["to"]
                    value = hex(
                        {CHAIN_USDC: 100 * 10**6, CHAIN_SPAM: 5000 * 10**18}.get(
                            contract, 0
                        )
                        if network.id == "ethereum"
                        else 0
                    )
                answers.append({"jsonrpc": "2.0", "id": call["id"], "result": value})
            return answers
        chain_id = (params or {}).get("chainid", 1)
        if chain_id != 1 and networks.ETHERSCAN_V2 in url:
            return {"status": "0", "message": "No transactions found", "result": []}
        if "eth.blockscout" not in url and networks.ETHERSCAN_V2 not in url:
            return {"status": "0", "message": "No transactions found", "result": []}
        return {
            "status": "1",
            "message": "OK",
            "result": [
                {
                    "contractAddress": CHAIN_USDC,
                    "tokenSymbol": "USDC",
                    "tokenName": "USD Coin",
                    "tokenDecimal": "6",
                },
                {
                    "contractAddress": CHAIN_SPAM,
                    "tokenSymbol": "Visit claim-eth.xyz",
                    "tokenName": "Claim your reward",
                    "tokenDecimal": "18",
                },
            ],
        }

    return [
        patch("app.services.crypto.readers.http.request", side_effect=request),
        patch(
            "app.services.crypto.secrets.settings",
            SimpleNamespace(crypto_secrets_key=Fernet.generate_key().decode()),
        ),
        patch("app.services.crypto.readers.bitcoin.PAUSE_SECONDS", 0),
        patch("app.services.crypto.readers.evm.PAUSE_SECONDS", 0),
        patch("app.services.crypto.readers.solana.PAUSE_SECONDS", 0),
    ]


if __name__ == "__main__":
    main()
