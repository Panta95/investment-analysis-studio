"""Sezione Cripto, giro C3: exchange in sola lettura e giro automatico.

La rete e' sostituita in `readers.http.request` da due exchange finti
(FakeExchanges), che controllano la firma di ogni richiesta come farebbe
l'exchange vero. La chiave maestra e' una chiave Fernet di prova.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import urllib.parse
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest import mock

from cryptography.fernet import Fernet

from app.db.connection import get_connection
from app.schemas.automation import AutomationPolicy
from app.services import automation
from app.services.crypto import exchanges, schedule, secrets
from app.services.crypto.readers import exchanges as readers
from app.services.crypto.readers import http
from test_crypto import CryptoApiCase

MASTER = Fernet.generate_key().decode()
BYBIT = {"api_key": "BYBITKEY1234567890", "api_secret": "bybit-secret-abcdef"}
OKX = {
    "api_key": "okx-key-0000-1111",
    "api_secret": "OKXSECRET999",
    "passphrase": "Frase!segreta",
}


def with_master(key: str = MASTER):
    # Non dataclasses.replace: rifarebbe __post_init__, che rilegge l'ambiente.
    return mock.patch.object(
        secrets, "settings", SimpleNamespace(crypto_secrets_key=key)
    )


class FakeExchanges:
    """Bybit EU e OKX EEA: chiavi note, saldi, firme controllate."""

    def __init__(self) -> None:
        self.bybit_read_only = True
        self.okx_perm = "read_only"
        self.bybit_expires = (datetime.now(UTC) + timedelta(days=90)).isoformat()
        self.bybit_unified: list[dict[str, str]] = [
            {"coin": "BTC", "walletBalance": "0.5"},
            {"coin": "EUR", "walletBalance": "10.25"},
        ]
        self.bybit_funding: list[dict[str, str]] = [
            {"coin": "BTC", "walletBalance": "0.25"},
            {"coin": "XYZ", "walletBalance": "7"},
        ]
        self.okx_trading = [{"ccy": "WSTETH", "cashBal": "2"}]
        self.okx_funding: list[dict[str, str]] = []
        self.okx_savings: list[dict[str, str]] = [{"ccy": "BTC", "amt": "0.1"}]
        self.down = False
        self.calls: list[str] = []

    def __call__(self, method, url, *, params=None, json=None, label, headers=None):
        self.calls.append(url)
        parsed = urllib.parse.urlsplit(url)
        if self.down:
            raise http.ReaderError(f"{label} non ha risposto in tempo.", code="timeout")
        if parsed.netloc == "api.bybit.eu":
            return self._bybit(parsed, headers or {})
        if parsed.netloc == "eea.okx.com":
            return self._okx(parsed, headers or {})
        raise AssertionError(f"host inatteso: {url}")

    def _bybit(self, parsed, headers):
        if parsed.path == "/v5/market/time":
            return {"retCode": 0, "result": {}}
        key = headers.get("X-BAPI-API-KEY")
        if key != BYBIT["api_key"]:
            return {"retCode": 10003, "retMsg": "API key is invalid."}
        expected = hmac.new(
            BYBIT["api_secret"].encode(),
            (
                headers["X-BAPI-TIMESTAMP"]
                + key
                + headers["X-BAPI-RECV-WINDOW"]
                + parsed.query
            ).encode(),
            hashlib.sha256,
        ).hexdigest()
        if headers.get("X-BAPI-SIGN") != expected:
            return {
                "retCode": 10004,
                "retMsg": f"Error sign, origin_string[{headers['X-BAPI-TIMESTAMP']}{key}10000]",
            }
        query = dict(urllib.parse.parse_qsl(parsed.query))
        if parsed.path == "/v5/user/query-api":
            return {
                "retCode": 0,
                "result": {
                    "readOnly": 1 if self.bybit_read_only else 0,
                    "permissions": {"Spot": ["SpotTrade"], "Wallet": [], "Earn": []},
                    "ips": ["*"],
                    "expiredAt": self.bybit_expires,
                    "note": "Main",
                    "uta": 1,
                },
            }
        if parsed.path == "/v5/account/wallet-balance":
            assert query == {"accountType": "UNIFIED"}
            return {
                "retCode": 0,
                "result": {"list": [{"coin": self.bybit_unified}]},
            }
        if parsed.path == "/v5/asset/transfer/query-account-coins-balance":
            return {"retCode": 0, "result": {"balance": self.bybit_funding}}
        if parsed.path == "/v5/earn/position":
            return {"retCode": 10005, "retMsg": "Permission denied"}
        raise AssertionError(parsed.path)

    def _okx(self, parsed, headers):
        if parsed.path == "/api/v5/public/time":
            return {"code": "0", "data": [{"ts": "1"}]}
        if headers.get("OK-ACCESS-KEY") != OKX["api_key"]:
            return {"code": "50111", "msg": "Invalid OK-ACCESS-KEY"}
        if headers.get("OK-ACCESS-PASSPHRASE") != OKX["passphrase"]:
            return {"code": "50105", "msg": "OK-ACCESS-PASSPHRASE incorrect"}
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        expected = base64.b64encode(
            hmac.new(
                OKX["api_secret"].encode(),
                (headers["OK-ACCESS-TIMESTAMP"] + "GET" + path).encode(),
                hashlib.sha256,
            ).digest()
        ).decode()
        if headers.get("OK-ACCESS-SIGN") != expected:
            return {"code": "50113", "msg": "Invalid Sign"}
        data = {
            "/api/v5/account/config": [
                {"perm": self.okx_perm, "ip": "", "label": "Main"}
            ],
            "/api/v5/account/balance": [{"details": self.okx_trading}],
            "/api/v5/asset/balances": [
                {"ccy": row["ccy"], "bal": row["cashBal"]} for row in self.okx_funding
            ],
            "/api/v5/finance/savings/balance": self.okx_savings,
            "/api/v5/finance/staking-defi/orders-active": [],
        }[parsed.path]
        return {"code": "0", "data": data}


class ExchangeApiCase(CryptoApiCase):
    def setUp(self) -> None:
        super().setUp()
        self.exchanges = FakeExchanges()
        self.enterContext(
            mock.patch.object(http, "request", side_effect=self.exchanges)
        )
        self.enterContext(with_master())
        self.enable()
        self.btc = self.add("bitcoin")

    def connect(self, exchange: str, keys: dict, name: str | None = None):
        return self.client.post(
            "/api/crypto/venues",
            json={
                "name": name or exchange,
                "kind": "exchange",
                "exchange": exchange,
                "credentials": keys,
            },
        )

    def venue(self, venue_id: str) -> dict:
        return next(
            v for v in self.get("/crypto/venues")["results"] if v["id"] == venue_id
        )

    def read(self, venue_id: str | None = None) -> dict:
        return self.post("/crypto/balances/read", {"venue_id": venue_id})


class ConnectTests(ExchangeApiCase):
    def test_a_read_only_key_is_stored_encrypted_and_never_returned(self) -> None:
        response = self.connect("bybit_eu", BYBIT, "Bybit")
        self.assertEqual(response.status_code, 200, response.text)
        venue = self.venue(response.json()["id"])
        self.assertEqual(venue["kind"], "exchange")
        self.assertEqual(venue["custody"], "platform")
        credential = venue["credential"]
        self.assertEqual(credential["key_hint"], "BYBI…7890")
        self.assertTrue(credential["read_only"])
        self.assertEqual(credential["permissions"], ["Spot"])
        self.assertEqual(credential["ips"], [])
        self.assertIn(credential["expires_in_days"], (88, 89, 90))

        everything = json.dumps(
            [self.get("/crypto/venues"), self.get("/crypto/checks")]
        )
        for secret in (BYBIT["api_key"], BYBIT["api_secret"]):
            self.assertNotIn(secret, everything)
        with get_connection() as connection:
            box = connection.execute(
                "SELECT secret_box FROM crypto_credentials"
            ).fetchone()[0]
        self.assertNotIn(BYBIT["api_secret"], box)
        self.assertEqual(secrets.unseal(box)["api_secret"], BYBIT["api_secret"])

    def test_a_key_that_can_trade_is_refused_and_nothing_is_saved(self) -> None:
        self.exchanges.okx_perm = "read_only,trade"
        response = self.connect("okx_eea", OKX)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("non è in sola lettura", response.json()["detail"])
        self.assertIn("trade", response.json()["detail"])
        self.assertEqual(self.get("/crypto/venues")["results"], [])

        self.exchanges.bybit_read_only = False
        self.assertEqual(self.connect("bybit_eu", BYBIT).status_code, 400)
        self.assertEqual(self.get("/crypto/venues")["results"], [])

    def test_wrong_keys_and_a_missing_master_key_explain_themselves(self) -> None:
        response = self.connect("okx_eea", {**OKX, "passphrase": "sbagliata"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("non riconosce la chiave", response.json()["detail"])
        response = self.connect("okx_eea", {**OKX, "passphrase": None})
        self.assertIn("passphrase", response.json()["detail"])
        # La firma sbagliata: Bybit ripete la chiave nel messaggio, l'app no.
        response = self.connect("bybit_eu", {**BYBIT, "api_secret": "altro"})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(BYBIT["api_key"], response.json()["detail"])
        self.assertNotIn("origin_string", response.json()["detail"])
        calls = len(self.exchanges.calls)
        with with_master(""):
            response = self.connect("bybit_eu", BYBIT)
        self.assertEqual(response.status_code, 400)
        self.assertIn("CRYPTO_SECRETS_KEY", response.json()["detail"])
        # Senza chiave maestra la chiave API non parte nemmeno verso l'exchange.
        self.assertEqual(len(self.exchanges.calls), calls)
        self.assertEqual(self.get("/crypto/venues")["results"], [])

    def test_another_master_key_asks_for_the_key_again(self) -> None:
        venue = self.connect("bybit_eu", BYBIT).json()
        with with_master(Fernet.generate_key().decode()):
            report = self.read(venue["id"])
        self.assertEqual(report["failed"], 1)
        self.assertIn("reinserisci", report["reads"][0]["message"])
        # La chiave nuova si mette sopra, controllata come la prima.
        response = self.client.put(
            f"/api/crypto/venues/{venue['id']}/credentials", json=BYBIT
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["credential"]["status"], "never")
        self.assertEqual(self.read(venue["id"])["ok"], 1)

    def test_keys_stay_with_their_owner(self) -> None:
        venue = self.connect("bybit_eu", BYBIT).json()
        self.switch_to_new_user("secondo", "password-secondo", crypto_enabled=True)
        self.assertEqual(self.get("/crypto/venues")["results"], [])
        response = self.client.put(
            f"/api/crypto/venues/{venue['id']}/credentials", json=BYBIT
        )
        self.assertEqual(response.status_code, 404)
        response = self.client.post(
            "/api/crypto/balances/read", json={"venue_id": venue["id"]}
        )
        self.assertEqual(response.status_code, 404)


class ReadTests(ExchangeApiCase):
    def test_spot_and_funding_add_up_and_tickers_find_their_asset(self) -> None:
        bybit = self.connect("bybit_eu", BYBIT, "Bybit").json()
        report = self.read()
        self.assertEqual((report["ok"], report["failed"]), (1, 0))
        detail = report["reads"][0]["detail"]
        self.assertEqual(detail["accounts"], ["funding", "unified"])
        self.assertEqual(detail["unrecognized"], ["XYZ"])
        self.assertTrue(any("Earn non letto" in note for note in detail["notes"]))

        venue = self.venue(bybit["id"])
        held = {(h["asset"]["symbol"], h["compartment"]): h for h in venue["holdings"]}
        # BTC: 0,5 nel conto unificato e 0,25 in Funding; l'euro entra da solo.
        self.assertEqual(held[("BTC", "available")]["quantity"], "0.75")
        self.assertEqual(held[("EUR", "available")]["quantity"], "10.25")
        self.assertEqual(held[("BTC", "available")]["source"], "exchange")
        # 0,75 BTC a 100 $ (prezzo corrente CoinGecko) per 0,9, piu' 10,25 €.
        self.assertAlmostEqual(venue["value_eur"], 0.75 * 100 * 0.9 + 10.25)

        checks = self.get("/crypto/checks")
        self.assertEqual(checks["tickers"][0]["ticker"], "XYZ")
        self.assertEqual(checks["tickers"][0]["quantity"], "7")
        self.assertEqual(checks["exchanges"][0]["status"], "ok")
        codes = [a["code"] for a in self.get("/crypto/overview")["alerts"]]
        self.assertIn("crypto.tickers_unrecognized", codes)

        # Un alias porta il saldo dentro, subito e alle letture seguenti.
        wsteth = self.add("wrapped-steth")
        response = self.client.post(
            "/api/crypto/aliases",
            json={"source": "bybit_eu", "ticker": "xyz", "asset_id": wsteth["id"]},
        )
        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(self.get("/crypto/checks")["tickers"], [])
        held = {h["asset"]["symbol"] for h in self.venue(bybit["id"])["holdings"]}
        self.assertIn("WSTETH", held)
        self.read()
        self.assertEqual(self.get("/crypto/checks")["tickers"], [])

    def test_earn_is_its_own_compartment_and_vanished_balances_become_zero(
        self,
    ) -> None:
        okx = self.connect("okx_eea", OKX, "OKX").json()
        self.add("wrapped-steth")
        self.read(okx["id"])
        held = {
            (h["asset"]["symbol"], h["compartment"]): h["quantity"]
            for h in self.venue(okx["id"])["holdings"]
        }
        self.assertEqual(held, {("WSTETH", "available"): "2", ("BTC", "earn"): "0.1"})

        self.exchanges.okx_savings = []
        self.read(okx["id"])
        held = {
            (h["asset"]["symbol"], h["compartment"])
            for h in self.venue(okx["id"])["holdings"]
        }
        self.assertEqual(held, {("WSTETH", "available")})

    def test_a_failed_read_keeps_the_last_snapshot_and_says_so(self) -> None:
        bybit = self.connect("bybit_eu", BYBIT, "Bybit").json()
        self.read()
        before = self.venue(bybit["id"])["value_eur"]
        self.exchanges.down = True
        report = self.read()
        self.assertEqual(report["reads"][0]["error_code"], "timeout")
        venue = self.venue(bybit["id"])
        self.assertEqual(venue["value_eur"], before)
        self.assertEqual(venue["credential"]["status"], "error")
        self.assertIsNotNone(venue["credential"]["ok_at"])
        codes = [a["code"] for a in self.get("/crypto/overview")["alerts"]]
        self.assertIn("crypto.read_failed", codes)

    def test_an_alias_already_chosen_is_changed_by_the_administrator(self) -> None:
        self.connect("bybit_eu", BYBIT)
        self.read()
        wsteth = self.add("wrapped-steth")
        eurc = self.add("euro-coin")
        alias = {"source": "bybit_eu", "ticker": "XYZ", "asset_id": wsteth["id"]}
        self.assertEqual(
            self.client.post("/api/crypto/aliases", json=alias).status_code, 204
        )
        self.switch_to_new_user("secondo", "password-secondo", crypto_enabled=True)
        response = self.client.post(
            "/api/crypto/aliases", json={**alias, "asset_id": eurc["id"]}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("amministratore", response.json()["detail"])


class ReminderTests(ExchangeApiCase):
    def test_a_key_close_to_expiry_is_something_to_do(self) -> None:
        self.exchanges.bybit_expires = (
            datetime.now(UTC) + timedelta(days=5, hours=1)
        ).isoformat()
        self.connect("bybit_eu", BYBIT, "Bybit")
        items = self.get("/reminders")["results"]
        crypto = [item for item in items if item["kind"] == "crypto"]
        self.assertEqual(len(crypto), 1)
        self.assertIn("scade tra 5 giorni", crypto[0]["message"])
        self.assertEqual(crypto[0]["venue_name"], "Bybit")
        codes = [a["code"] for a in self.get("/crypto/overview")["alerts"]]
        self.assertIn("crypto.key_expiring", codes)
        # Senza la sezione accesa niente promemoria.
        self.enable(on=False)
        self.assertFalse(
            [i for i in self.get("/reminders")["results"] if i["kind"] == "crypto"]
        )

    def test_days_left_counts_whole_days(self) -> None:
        now = datetime(2026, 11, 11, 12, tzinfo=UTC)
        self.assertEqual(exchanges.days_left("2026-11-23T15:00:00Z", now), 12)
        self.assertEqual(exchanges.days_left("2026-11-10T15:00:00Z", now), -1)
        self.assertIsNone(exchanges.days_left(None, now))
        self.assertIn("scaduta", exchanges.key_expiry_message("Bybit", -1))
        self.assertIn("domani", exchanges.key_expiry_message("Bybit", 1))


class ProviderCheckTests(ExchangeApiCase):
    def test_exchanges_are_tried_without_a_key(self) -> None:
        from app.services.crypto import provider_check

        rows = [
            provider_check._timed(exchange.server_time)
            for exchange in readers.EXCHANGES.values()
        ]
        self.assertEqual([row["status"] for row in rows], ["ok", "ok"])
        self.assertEqual(
            self.exchanges.calls,
            [
                "https://api.bybit.eu/v5/market/time",
                "https://eea.okx.com/api/v5/public/time",
            ],
        )


class ScheduleTests(ExchangeApiCase):
    """Il giro automatico: ogni giorno all'ora delle cripto, con i ritentativi."""

    def policy(self, **changes: Any) -> AutomationPolicy:
        return AutomationPolicy(enabled=True, crypto_time="07:00", **changes)

    def due(self, now: datetime, policy: AutomationPolicy | None = None) -> list[dict]:
        from app.db import automation as store

        return [
            item
            for item in automation.due_tasks(
                policy or self.policy(),
                now,
                [],
                store.states(),
                crypto=True,
            )
            if item["target"] in schedule.TARGETS
        ]

    def test_prices_and_balances_are_due_once_a_day(self) -> None:
        self.connect("bybit_eu", BYBIT, "Bybit")
        morning = datetime(2026, 11, 14, 6, 30, tzinfo=UTC)  # 07:30 a Roma, sabato
        items = self.due(morning)
        self.assertEqual(
            [(i["target"], i["cycle"]) for i in items],
            [("crypto_prices", "2026-11-13"), ("crypto_balances", "2026-11-14")],
        )
        self.assertTrue(items[1]["label"].startswith("Saldi cripto di"))
        # Prima dell'ora del giro vale ancora quello di ieri.
        early = datetime(2026, 11, 14, 5, 30, tzinfo=UTC)
        self.assertEqual(
            [i["cycle"] for i in self.due(early)], ["2026-11-12", "2026-11-13"]
        )
        # Gli interruttori.
        self.assertEqual(
            self.due(morning, self.policy(crypto_prices_enabled=False))[0]["target"],
            "crypto_balances",
        )
        self.assertEqual(
            self.due(
                morning,
                self.policy(crypto_balances_enabled=False, crypto_prices_enabled=False),
            ),
            [],
        )
        # Senza nessuno con la sezione accesa, niente.
        self.enable(on=False)
        self.assertEqual(self.due(morning), [])

    def test_a_late_close_is_pending_and_retried_then_done(self) -> None:
        from app.db import automation as store

        self.connect("bybit_eu", BYBIT, "Bybit")
        # Cinque minuti dopo il giro: i ritentativi contano a blocchi di due ore.
        now = schedule.cutoff(datetime.now(UTC), self.policy()) + timedelta(minutes=5)
        item = next(i for i in self.due(now) if i["target"] == "crypto_prices")
        result = automation.acquire(item, self.policy(), now)
        # Yahoo finto arriva a oggi: la chiusura attesa c'e'.
        self.assertIn(result["status"], ("updated", "unchanged"), result)

        late = {**item, "expected": "2999-01-01"}
        result = automation.acquire(late, self.policy(), now)
        self.assertEqual(result["status"], "pending")
        run_id = store.claim(item, now)
        store.finish(run_id, item, result, now)
        self.assertEqual(
            self.due(now + timedelta(minutes=10))[0]["target"], "crypto_balances"
        )
        retry = self.due(now + timedelta(minutes=125))
        self.assertEqual(retry[0]["target"], "crypto_prices")
        self.assertIn(":retry", retry[0]["due_key"])

    def test_balances_run_reads_and_a_refused_key_is_an_error(self) -> None:
        self.connect("bybit_eu", BYBIT, "Bybit")
        now = datetime.now(UTC)
        item = next(i for i in self.due(now) if i["target"] == "crypto_balances")
        self.assertEqual(
            automation.acquire(item, self.policy(), now)["status"], "updated"
        )
        self.exchanges.down = True
        self.assertEqual(
            automation.acquire(item, self.policy(), now)["status"], "pending"
        )
        self.exchanges.down = False
        with get_connection() as connection:
            connection.execute(
                "UPDATE crypto_credentials SET secret_box = ?",
                (secrets.seal({**BYBIT, "api_key": "ALTRA", "passphrase": None}),),
            )
        result = automation.acquire(item, self.policy(), now)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["error_code"], "authentication")

    def test_the_overview_shows_the_crypto_round(self) -> None:
        overview = automation.overview()
        self.assertEqual(overview["crypto"]["users"], 1)
        self.assertEqual(overview["crypto"]["time"], "07:00")
        targets = [row["target"] for row in overview["summary"]]
        self.assertIn("crypto_balances", targets)
        self.enable(on=False)
        overview = automation.overview()
        self.assertIsNone(overview["crypto"])
        self.assertNotIn(
            "crypto_prices", [row["target"] for row in overview["summary"]]
        )
