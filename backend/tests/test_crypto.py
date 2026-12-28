"""Sezione Cripto, giro C1: interruttore, anagrafica, prezzi, saldi e valore.

I fornitori sono sostituiti in due punti soli, gli stessi della prova E2E:
`coingecko._request` (anagrafica, prezzo corrente, serie di controllo) e
`prices.yahoo_history` (serie in uso). Il cambio USD si scrive in cache.
"""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import ClassVar
from unittest import mock

from _api_support import ApiTestCase
from app.db.cache import upsert_prices
from app.services.crypto import checks, coingecko
from app.services.crypto import prices as crypto_prices
from app.services.crypto.venues import format_quantity, parse_quantity
from app.services.errors import ServiceError
from app.services.price_csv import parse_price_csv
from app.services.providers import ProviderPayload


def _today() -> date:
    return datetime.now(UTC).date()


def _days(count: int, *, end: date | None = None) -> list[str]:
    end = end or _today() - timedelta(days=1)
    return [
        (end - timedelta(days=offset)).isoformat()
        for offset in range(count - 1, -1, -1)
    ]


def _yahoo(symbol: str, closes: dict[str, float]) -> None:
    upsert_prices(
        "yahoo",
        symbol,
        [
            {
                "trade_date": day,
                "close": close,
                "adj_close": close,
                "fetched_at": f"{day}T23:59:00Z",
            }
            for day, close in closes.items()
        ],
    )


def _coingecko(symbol: str, closes: dict[str, float]) -> None:
    upsert_prices(
        "coingecko",
        symbol,
        [
            {"trade_date": day, "close": close, "fetched_at": f"{day}T23:59:00Z"}
            for day, close in closes.items()
        ],
    )


def _usd_rate(rate: float = 0.9) -> None:
    _yahoo("USDEUR=X", {day: rate for day in _days(5)})


class FakeCoinGecko:
    """Risposte di CoinGecko per tre asset; conta le chiamate."""

    COINS: ClassVar[dict[str, dict]] = {
        "bitcoin": {
            "symbol": "btc",
            "name": "Bitcoin",
            "platform": None,
            "categories": ["Layer 1 (L1)"],
            "price": 100.0,
        },
        "wrapped-steth": {
            "symbol": "wsteth",
            "name": "Wrapped stETH",
            "platform": "ethereum",
            "categories": ["Liquid Staking Tokens"],
            "price": 50.0,
        },
        "euro-coin": {
            "symbol": "eurc",
            "name": "EURC",
            "platform": "ethereum",
            "categories": [
                "Stablecoins",
                "EUR Stablecoin",
                "MiCA-Compliant Stablecoin",
            ],
            "price": 1.1,
        },
    }

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, path: str, params=None):
        self.calls.append(path)
        if path == "/search":
            return {
                "coins": [
                    {
                        "id": key,
                        "symbol": coin["symbol"].upper(),
                        "name": coin["name"],
                        "market_cap_rank": 1,
                    }
                    for key, coin in self.COINS.items()
                    if params["query"].lower() in coin["name"].lower()
                ]
            }
        if path == "/simple/price":
            stamp = int(datetime.now(UTC).timestamp()) - 60
            return {
                key: {"usd": self.COINS[key]["price"], "last_updated_at": stamp}
                for key in params["ids"].split(",")
                if key in self.COINS
            }
        if path.endswith("/market_chart"):
            coin_id = path.split("/")[2]
            price = self.COINS[coin_id]["price"]
            start = datetime.combine(
                _today() - timedelta(days=5), datetime.min.time(), UTC
            )
            points = [
                [int((start + timedelta(days=i)).timestamp() * 1000), price]
                for i in range(6)
            ]
            points.append([int(datetime.now(UTC).timestamp() * 1000) - 5000, price])
            return {"prices": points}
        coin_id = path.split("/")[2]
        coin = self.COINS[coin_id]
        return {
            "id": coin_id,
            "symbol": coin["symbol"],
            "name": coin["name"],
            "asset_platform_id": coin["platform"],
            "categories": coin["categories"],
            "image": {"small": f"https://coin-images.coingecko.com/{coin_id}.png"},
        }


def fake_yahoo(prices: dict[str, float]):
    """Lo storico Yahoo: dieci giorni chiusi al prezzo dato, o nessuna serie."""

    def history(symbol: str, start: date, end: date):
        from app.services.providers import DataProviderError

        if symbol not in prices:
            raise DataProviderError("Nessuna quotazione.", code="empty_data")
        days = [d for d in _days(10) if d >= start.isoformat()] or _days(1)
        rows = [
            {
                "trade_date": d,
                "close": prices[symbol],
                "adj_close": prices[symbol],
                "fetched_at": "x",
            }
            for d in days
        ]
        return ProviderPayload(
            metadata={
                "provider": "yahoo",
                "symbol": symbol,
                "currency": "USD",
                "source_timezone": "UTC",
            },
            prices=rows,
        )

    return history


class CryptoApiCase(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.setup_and_login("admin", "password-sicura")
        me = self.get("/auth/session")["user"]
        self.admin_id = me["id"]
        self.fake = FakeCoinGecko()
        self.enterContext(
            mock.patch.object(coingecko, "_request", side_effect=self.fake)
        )
        self.enterContext(
            mock.patch.object(
                coingecko, "download_logo", return_value=("image/png", b"\x89PNG")
            )
        )
        self.enterContext(
            mock.patch.object(
                crypto_prices.fx,
                "refresh_rates",
                return_value=[{"currency": "USD", "status": "unchanged"}],
            )
        )
        self.enterContext(
            mock.patch.object(
                crypto_prices,
                "yahoo_history",
                side_effect=fake_yahoo({"BTC-USD": 101.0, "WSTETH-USD": 50.0}),
            )
        )
        _usd_rate(0.9)

    def enable(self, user_id: str | None = None, on: bool = True) -> None:
        response = self.client.patch(
            f"/api/users/{user_id or self.admin_id}", json={"crypto_enabled": on}
        )
        self.assertEqual(response.status_code, 200, response.text)

    def add(self, coingecko_id: str) -> dict:
        return self.post("/crypto/assets", {"coingecko_id": coingecko_id})["asset"]


class AccessTests(CryptoApiCase):
    def test_every_route_answers_403_until_the_section_is_enabled(self) -> None:
        for method, path in (
            ("GET", "/api/crypto/overview"),
            ("GET", "/api/crypto/history"),
            ("GET", "/api/crypto/assets"),
            ("GET", "/api/crypto/venues"),
            ("POST", "/api/crypto/venues"),
            ("POST", "/api/crypto/prices/refresh"),
        ):
            response = self.client.request(method, path, json={"name": "x"})
            self.assertEqual(response.status_code, 403, f"{method} {path}")
        self.assertFalse(self.get("/auth/session")["user"]["crypto_enabled"])

        self.enable()

        self.assertTrue(self.get("/auth/session")["user"]["crypto_enabled"])
        self.assertEqual(self.get("/crypto/overview")["total_eur"], 0)

    def test_venues_and_balances_stay_with_their_owner(self) -> None:
        self.enable()
        btc = self.add("bitcoin")
        venue = self.post(
            "/crypto/venues",
            {"name": "Ledger", "balances": [{"asset_id": btc["id"], "quantity": "1"}]},
        )
        created = self.post(
            "/users",
            {
                "username": "ospite",
                "password": "password-ospite",
                "crypto_enabled": True,
            },
        )
        self.assertTrue(created["crypto_enabled"])

        self.switch_to_new_user("secondo", "password-secondo", crypto_enabled=True)

        self.assertEqual(self.get("/crypto/venues")["results"], [])
        self.assertEqual(self.client.get("/api/crypto/overview").json()["total_eur"], 0)
        response = self.client.put(
            f"/api/crypto/venues/{venue['id']}/balances", json={"balances": []}
        )
        self.assertEqual(response.status_code, 404)
        # L'anagrafica invece e' condivisa, e le sue modifiche sono dell'amministratore.
        self.assertEqual(len(self.get("/crypto/assets")["results"]), 1)
        response = self.client.patch(
            f"/api/crypto/assets/{btc['id']}", json={"emt_euro": True}
        )
        self.assertEqual(response.status_code, 403)


class AssetTests(CryptoApiCase):
    def setUp(self) -> None:
        super().setUp()
        self.enable()

    def test_search_marks_what_is_already_in_the_registry(self) -> None:
        self.add("bitcoin")
        results = self.get("/crypto/assets/search", q="bitc")["results"]
        self.assertEqual([r["coingecko_id"] for r in results], ["bitcoin"])
        self.assertIsNotNone(results[0]["asset_id"])
        euro = self.get("/crypto/assets/search", q="eur")["results"]
        self.assertEqual(euro[0]["fiat_currency"], "EUR")

    def test_a_yahoo_ticker_that_matches_becomes_the_series_in_use(self) -> None:
        asset = self.add("bitcoin")

        self.assertEqual(
            (asset["price_provider"], asset["price_symbol"]), ("yahoo", "BTC-USD")
        )
        self.assertEqual(asset["kind"], "coin")
        self.assertTrue(asset["has_logo"])
        self.assertEqual(asset["control_series"]["symbol"], "bitcoin")
        # Riempite le due serie: il controllo confronta 101 con 100, scarto sotto l'1%.
        self.assertEqual(asset["check"]["status"], "ok")
        self.assertAlmostEqual(asset["check"]["gap"], 100 / 101 - 1)
        self.assertEqual(
            self.client.get(f"/api/crypto/assets/{asset['id']}/logo").content,
            b"\x89PNG",
        )

    def test_without_a_yahoo_ticker_coingecko_carries_the_series(self) -> None:
        asset = self.add("euro-coin")

        self.assertEqual(
            (asset["price_provider"], asset["price_symbol"]), ("coingecko", "euro-coin")
        )
        self.assertEqual(
            (asset["kind"], asset["anchor"], asset["emt_euro"]),
            ("stablecoin", "EUR", True),
        )
        self.assertIsNone(asset["control_series"])
        self.assertEqual(asset["check"]["status"], "no_control")
        self.assertGreater(len(self.fake.calls), 0)

    def test_a_yahoo_ticker_that_was_another_token_is_not_used(self) -> None:
        # Come GRAM-USD l'11/11/2026: oggi quota l'asset giusto, prima un altro.
        def history(symbol, start, end):
            rows = [
                {
                    "trade_date": day,
                    "close": 100.0 if i >= 8 else 0.003,
                    "adj_close": 100.0 if i >= 8 else 0.003,
                    "fetched_at": "x",
                }
                for i, day in enumerate(_days(10))
            ]
            return ProviderPayload(
                metadata={"provider": "yahoo", "symbol": symbol, "currency": "USD"},
                prices=rows,
            )

        with mock.patch.object(crypto_prices, "yahoo_history", side_effect=history):
            asset = self.add("bitcoin")

        self.assertEqual(
            (asset["price_provider"], asset["price_symbol"]), ("coingecko", "bitcoin")
        )

    def test_liquid_staking_points_to_ether(self) -> None:
        asset = self.add("wrapped-steth")
        self.assertEqual(
            (asset["kind"], asset["reference_coingecko_id"]),
            ("liquid_staking", "ethereum"),
        )

    def test_adding_twice_returns_the_same_asset(self) -> None:
        first = self.add("bitcoin")
        second = self.post("/crypto/assets", {"coingecko_id": "bitcoin"})
        self.assertFalse(second["created"])
        self.assertEqual(second["asset"]["id"], first["id"])

    def test_admin_switches_series_and_a_used_asset_cannot_be_deleted(self) -> None:
        asset = self.add("bitcoin")
        changed = self.client.patch(
            f"/api/crypto/assets/{asset['id']}", json={"price_provider": "coingecko"}
        ).json()
        self.assertEqual(
            (changed["price_provider"], changed["price_symbol"]),
            ("coingecko", "bitcoin"),
        )
        self.post(
            "/crypto/venues",
            {
                "name": "Ledger",
                "balances": [{"asset_id": asset["id"], "quantity": "1"}],
            },
        )

        response = self.client.delete(f"/api/crypto/assets/{asset['id']}")

        self.assertEqual(response.status_code, 409)

    def test_csv_prices_preview_then_become_the_series_of_an_asset_without_one(
        self,
    ) -> None:
        asset = self.add("bitcoin")
        self.client.patch(
            f"/api/crypto/assets/{asset['id']}", json={"price_provider": "manual"}
        )
        content = "Data;Prezzo\n02/01/2024;1,5\n03/01/2024;1,75\n"

        preview = self.post(
            f"/crypto/assets/{asset['id']}/prices/csv", {"content": content}
        )
        self.assertEqual(
            (preview["rows"], preview["applied"], preview["last_price"]),
            (2, False, 1.75),
        )

        applied = self.post(
            f"/crypto/assets/{asset['id']}/prices/csv",
            {"content": content, "apply": True},
        )
        self.assertTrue(applied["applied"])
        described = self.get(f"/crypto/assets/{asset['id']}")
        self.assertEqual(
            (described["series"]["provider"], described["last_close"]), ("manual", 1.75)
        )

        bad = self.client.post(
            f"/api/crypto/assets/{asset['id']}/prices/csv",
            json={"content": "x;y\n01/01/2024;abc", "apply": True},
        )
        self.assertEqual(bad.status_code, 400)


class ValuationTests(CryptoApiCase):
    def setUp(self) -> None:
        super().setUp()
        self.enable()
        self.btc = self.add("bitcoin")
        self.eur = self.post("/crypto/assets", {"fiat_currency": "EUR"})["asset"]

    def test_declared_balances_are_valued_at_the_current_price(self) -> None:
        venue = self.post(
            "/crypto/venues",
            {
                "name": "Nexo",
                "custody": "platform",
                "balances": [
                    {"asset_id": self.btc["id"], "quantity": "0,5"},
                    {
                        "asset_id": self.eur["id"],
                        "quantity": "200",
                        "compartment": "earn",
                    },
                ],
            },
        )
        overview = self.get("/crypto/overview")

        # 0,5 BTC al prezzo corrente CoinGecko (100 $) al cambio 0,9, piu' 200 €.
        self.assertAlmostEqual(overview["total_eur"], 0.5 * 100 * 0.9 + 200)
        self.assertEqual(overview["custody"]["platform"], overview["total_eur"])
        btc = next(
            row for row in overview["assets"] if row["asset"]["id"] == self.btc["id"]
        )
        self.assertEqual(
            (btc["quantity"], btc["price_source"]), ("0.5", "coingecko_current")
        )
        # Da ieri: 100 contro la chiusura Yahoo di ieri, 101.
        self.assertAlmostEqual(btc["change_pct"], 100 / 101 - 1)
        self.assertEqual(overview["assets_priced"], 2)
        self.assertEqual(overview["venues"][0]["id"], venue["id"])
        self.assertEqual(overview["balances_day"], _today().isoformat())

    def test_a_removed_asset_becomes_zero_and_leaves_the_venue(self) -> None:
        venue = self.post(
            "/crypto/venues",
            {
                "name": "Ledger",
                "balances": [{"asset_id": self.btc["id"], "quantity": "1"}],
            },
        )

        updated = self.client.put(
            f"/api/crypto/venues/{venue['id']}/balances",
            json={"balances": [{"asset_id": self.eur["id"], "quantity": "10"}]},
        ).json()

        self.assertEqual([h["asset"]["symbol"] for h in updated["holdings"]], ["EUR"])
        self.assertEqual(self.get("/crypto/overview")["total_eur"], 10)

    def test_an_asset_without_price_stays_out_of_the_total_and_says_so(self) -> None:
        self.client.patch(
            f"/api/crypto/assets/{self.btc['id']}", json={"price_provider": "manual"}
        )
        self.post(
            "/crypto/venues",
            {
                "name": "Ledger",
                "balances": [{"asset_id": self.btc["id"], "quantity": "2"}],
            },
        )

        overview = self.get("/crypto/overview")

        self.assertEqual(overview["total_eur"], 0)
        self.assertEqual(
            [a["code"] for a in overview["alerts"]], ["crypto.price_missing"]
        )

    def test_deleting_a_venue_needs_the_delete_permission(self) -> None:
        self.enable()
        venue = self.post("/crypto/venues", {"name": "Ledger"})
        self.assertEqual(
            self.client.delete(f"/api/crypto/venues/{venue['id']}").status_code, 204
        )


class CheckTests(unittest.TestCase):
    def setUp(self) -> None:
        import _temp

        _temp.isolate(self, "crypto-checks")
        from app.db import crypto as crypto_db

        self.db = crypto_db

    def _asset(self, coingecko_id: str, symbol: str, **fields) -> dict:
        return self.db.insert_asset(
            {
                "symbol": symbol,
                "name": symbol,
                "kind": "coin",
                "coingecko_id": coingecko_id,
                "price_provider": "yahoo",
                "price_symbol": f"{symbol}-USD",
                **fields,
            },
            None,
        )

    def test_three_days_apart_raise_the_alarm_until_reviewed(self) -> None:
        asset = self._asset("crypto-com-chain", "CRO")
        days = _days(10)
        _yahoo("CRO-USD", dict.fromkeys(days, 0.10))
        _coingecko(
            "crypto-com-chain",
            {d: (0.114 if i >= 7 else 0.1005) for i, d in enumerate(days)},
        )

        outcome = checks.compare(asset)

        self.assertEqual(
            (outcome["status"], outcome["streak"], outcome["episodes"]),
            ("diverge", 3, 1),
        )
        self.assertAlmostEqual(outcome["gap"], 0.14)
        checks.mark_reviewed(asset)
        self.assertEqual(
            checks.compare(self.db.get_asset(asset["id"]))["status"], "reviewed"
        )

    def test_a_jump_in_the_ratio_with_ether_is_found(self) -> None:
        self._asset("ethereum", "ETH")
        lst = self._asset(
            "wrapped-steth",
            "WSTETH",
            kind="liquid_staking",
            reference_coingecko_id="ethereum",
        )
        days = _days(6)
        _yahoo("ETH-USD", dict.fromkeys(days, 3000.0))
        _yahoo("WSTETH-USD", {d: 3690.0 for d in days})
        _coingecko("ethereum", dict.fromkeys(days, 3000.0))
        _coingecko(
            "wrapped-steth",
            {d: (3690.0 if i < 3 else 3150.0) for i, d in enumerate(days)},
        )

        ratio = checks.compare(lst)["ratio"]

        # Il salto e' della serie di controllo: quella in uso resta stabile.
        self.assertEqual(ratio["reference_symbol"], "ETH")
        self.assertEqual((ratio["jump_days"], ratio["control_jump_days"]), (0, 1))
        self.assertEqual(ratio["status"], "stable")
        self.assertAlmostEqual(ratio["value"], 1.23)
        _yahoo("WSTETH-USD", {days[-1]: 3000.0})
        ratio = checks.compare(lst)["ratio"]
        self.assertEqual((ratio["status"], ratio["last_jump"]), ("jumps", days[-1]))


class PureTests(unittest.TestCase):
    def test_coingecko_midnight_points_close_the_previous_day(self) -> None:
        midnight = datetime(2026, 11, 10, tzinfo=UTC)
        rows = coingecko.closes_from_market_chart(
            {
                "prices": [
                    [midnight.timestamp() * 1000, 10.0],
                    [(midnight + timedelta(days=1)).timestamp() * 1000, 11.0],
                    [(midnight + timedelta(days=1, hours=9)).timestamp() * 1000, 12.0],
                ]
            }
        )
        self.assertEqual(
            [(r["trade_date"], r["close"]) for r in rows],
            [("2026-11-09", 10.0), ("2026-11-10", 11.0)],
        )

    def test_quantities_are_exact(self) -> None:
        self.assertEqual(parse_quantity("1.234,5"), Decimal("1234.5"))
        self.assertEqual(parse_quantity("0.000000000000000001"), Decimal("1e-18"))
        self.assertEqual(format_quantity(parse_quantity("2e-8")), "0.00000002")
        self.assertEqual(format_quantity(parse_quantity("10.500")), "10.5")
        for bad in ("-1", "abc", "0.0000000000000000001", "nan"):
            with self.assertRaises(ServiceError, msg=bad):
                parse_quantity(bad)

    def test_price_csv_accepts_common_shapes(self) -> None:
        parsed = parse_price_csv(
            'date,close\n2024-01-02,1234.5\n2024-01-01,"1,234.0"\n'
        )
        self.assertEqual([r["close"] for r in parsed.rows], [1234.0, 1234.5])
        self.assertTrue(parsed.skipped_header)
        parsed = parse_price_csv("02.01.2024\t1.234,5\n", today=date(2024, 1, 1))
        self.assertEqual(parsed.rows, [])
        self.assertIn("futuro", parsed.errors[0])
        self.assertIn("vuoto", parse_price_csv("  ").errors[0])

    def test_yahoo_crypto_never_saves_today_as_a_close(self) -> None:
        from app.services.providers import YahooCryptoProvider

        self.assertEqual(
            YahooCryptoProvider()._provisional_session(None), _today().isoformat()
        )


if __name__ == "__main__":
    unittest.main()
