"""Sezione Cripto, giro C5: registro delle operazioni, import ed export, letto e atteso.

Gli stessi fornitori finti del giro C1 (test_crypto.CryptoApiCase): CoinGecko
per l'anagrafica, Yahoo e il cambio scritti in cache. Il file d'esempio del
formato di scambio e' costruito qui, piccolo, con i casi del file vero: un
acquisto, uno scambio forzato non rilevante, un trasferimento con commissione,
un provento da valutare, una venue e un asset da creare, gli strati di
apertura e un anno dichiarato.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from unittest import mock

from app.services import fx
from test_crypto import CryptoApiCase, _days, _yahoo


def _at(days_ago: int, hour: int = 10) -> str:
    moment = datetime.now(UTC).replace(
        hour=hour, minute=0, second=0, microsecond=0
    ) - timedelta(days=days_ago)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def sample_file() -> dict:
    return {
        "format": "crypto-registry/1",
        "generator": "test",
        "source": {"file": "prova.xlsm"},
        "venues": [
            {
                "name": "Ledger",
                "kind": "wallet",
                "custody": "self",
                "tax_container": "Ledger",
                "stamp_duty_withheld": False,
                "archived": False,
                "note": None,
            },
            {
                "name": "Exchange vecchio",
                "kind": "manual",
                "custody": "platform",
                "tax_container": "Exchange vecchio",
                "stamp_duty_withheld": True,
                "archived": True,
                "note": None,
            },
        ],
        "assets": [
            {
                "symbol": "EUR",
                "name": "Euro",
                "kind": "fiat",
                "coingecko_id": None,
                "manual": False,
                "swap_relevant_from": None,
                "note": None,
            },
            {
                "symbol": "BTC",
                "name": "Bitcoin",
                "kind": "coin",
                "coingecko_id": "bitcoin",
                "manual": False,
                "swap_relevant_from": None,
                "note": None,
            },
            {
                "symbol": "PIX",
                "name": "Pixel",
                "kind": "token",
                "coingecko_id": None,
                "manual": True,
                "swap_relevant_from": None,
                "note": None,
            },
        ],
        "operations": [
            {
                "kind": "buy",
                "subtype": None,
                "at": "2023-02-01T09:00:00Z",
                "legs": [
                    {
                        "venue": "Exchange vecchio",
                        "network": None,
                        "asset": "EUR",
                        "quantity": "-100",
                        "role": "out",
                    },
                    {
                        "venue": "Exchange vecchio",
                        "network": None,
                        "asset": "BTC",
                        "quantity": "0.004",
                        "role": "in",
                    },
                    {
                        "venue": "Exchange vecchio",
                        "network": None,
                        "asset": "EUR",
                        "quantity": "-1",
                        "role": "fee",
                    },
                ],
                "eur_value": 100,
                "reason": None,
                "note": None,
                "source": "excel",
                "source_ref": "Swap#2/sc00001",
                "source_local_time": "2023-02-01T10:00:00",
            },
            {
                "kind": "transfer",
                "subtype": None,
                "at": "2023-02-02T09:00:00Z",
                "legs": [
                    {
                        "venue": "Exchange vecchio",
                        "network": None,
                        "asset": "BTC",
                        "quantity": "-0.003",
                        "role": "out",
                    },
                    {
                        "venue": "Ledger",
                        "network": "bitcoin",
                        "asset": "BTC",
                        "quantity": "0.003",
                        "role": "in",
                    },
                    {
                        "venue": "Exchange vecchio",
                        "network": None,
                        "asset": "BTC",
                        "quantity": "-0.0001",
                        "role": "fee",
                    },
                ],
                "eur_value": None,
                "reason": None,
                "note": None,
                "source": "excel",
                "source_ref": "Trasf#2/ts00001",
                "source_local_time": "2023-02-02T10:00:00",
            },
            {
                "kind": "swap",
                "subtype": None,
                "at": "2023-03-01T09:00:00Z",
                "legs": [
                    {
                        "venue": "Exchange vecchio",
                        "network": None,
                        "asset": "BTC",
                        "quantity": "-0.0009",
                        "role": "out",
                    },
                    {
                        "venue": "Exchange vecchio",
                        "network": None,
                        "asset": "PIX",
                        "quantity": "50",
                        "role": "in",
                    },
                ],
                "eur_value": None,
                "relevance": "no",
                "relevance_note": "criterio dell'Excel",
                "reason": None,
                "note": None,
                "source": "excel",
                "source_ref": "Swap#3/sc00002",
                "source_local_time": "2023-03-01T10:00:00",
            },
            {
                "kind": "reward",
                "subtype": "staking",
                "at": _at(2),
                "legs": [
                    {
                        "venue": "Ledger",
                        "network": "bitcoin",
                        "asset": "BTC",
                        "quantity": "0.001",
                        "role": "in",
                    },
                ],
                "eur_value": None,
                "declared": True,
                "valuation": "daily_close",
                "reason": None,
                "note": None,
                "source": "binance",
                "source_ref": "estratto#12",
                "source_local_time": None,
            },
            {
                "kind": "reward",
                "subtype": "airdrop",
                "at": _at(3),
                "legs": [
                    {
                        "venue": "Exchange vecchio",
                        "network": None,
                        "asset": "PIX",
                        "quantity": "10",
                        "role": "in",
                    },
                ],
                "eur_value": None,
                "declared": False,
                "valuation": "daily_close",
                "reason": None,
                "note": None,
                "source": "binance",
                "source_ref": "estratto#13",
                "source_local_time": None,
            },
        ],
        "tax_opening": {
            "start": "2022-12-31T23:00:00Z",
            "start_local": "2023-01-01T00:00:00",
            "lots": [],
        },
        "tax_years": [
            {
                "year": 2023,
                "status": "closed",
                "origin": "excel",
                "income_eur": "12.5",
                "containers": [],
                "note": None,
            },
        ],
    }


class RegistryCase(CryptoApiCase):
    def setUp(self) -> None:
        super().setUp()
        self.enable()
        self.refresh_rates = self.enterContext(
            mock.patch.object(fx, "refresh_rates", return_value=[])
        )

    def upload(self, payload: dict, name: str = "registro.json") -> dict:
        return self.post(
            "/crypto/imports", {"filename": name, "content": json.dumps(payload)}
        )

    def import_all(self, payload: dict) -> dict:
        preview = self.upload(payload)
        batch_id = preview["batch"]["id"]
        for asset in preview["draft"]["assets"]:
            if asset["action"] == "add":
                preview = self.post(
                    f"/crypto/imports/{batch_id}/assets", {"key": asset["key"]}
                )
        self.assertTrue(preview["draft"]["ready"], preview["draft"]["blockers"])
        return self.post(f"/crypto/imports/{batch_id}/commit", {})

    def venue(self, name: str = "Ledger", balances: list | None = None) -> dict:
        return self.post("/crypto/venues", {"name": name, "balances": balances or []})

    def eur(self) -> dict:
        return self.post("/crypto/assets", {"fiat_currency": "EUR"})["asset"]


class OperationTests(RegistryCase):
    def setUp(self) -> None:
        super().setUp()
        self.btc = self.add("bitcoin")
        self.euro = self.eur()
        self.ledger = self.venue("Ledger")
        self.exchange = self.venue("Exchange")

    def leg(self, venue: dict, asset: dict, quantity: str, role: str) -> dict:
        return {
            "venue_id": venue["id"],
            "asset_id": asset["id"],
            "quantity": quantity,
            "role": role,
        }

    def create(self, payload: dict, status: int = 200) -> dict:
        response = self.client.post("/api/crypto/operations", json=payload)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_a_buy_is_recorded_with_signs_from_the_roles(self) -> None:
        operation = self.create(
            {
                "kind": "buy",
                "at": _at(1),
                "legs": [
                    self.leg(self.exchange, self.euro, "500", "out"),
                    self.leg(self.exchange, self.btc, "0,00631", "in"),
                    self.leg(self.exchange, self.euro, "0.5", "fee"),
                ],
                "eur_value": "500",
            }
        )
        quantities = {
            (leg["role"], leg["asset"]["symbol"]): leg["quantity"]
            for leg in operation["legs"]
        }
        self.assertEqual(quantities[("out", "EUR")], "-500")
        self.assertEqual(quantities[("in", "BTC")], "0.00631")
        self.assertEqual(quantities[("fee", "EUR")], "-0.5")
        self.assertEqual(operation["source"], "manual")
        self.assertEqual(operation["eur_value_source"], "manual")

    def test_the_registry_refuses_what_cannot_have_happened(self) -> None:
        cases = [
            (
                {
                    "kind": "transfer",
                    "legs": [
                        self.leg(self.exchange, self.btc, "0.01", "out"),
                        self.leg(self.ledger, self.btc, "0.011", "in"),
                    ],
                },
                "non crea monete",
            ),
            (
                {
                    "kind": "buy",
                    "legs": [
                        self.leg(self.exchange, self.btc, "0.01", "out"),
                        self.leg(self.exchange, self.btc, "0.01", "in"),
                    ],
                },
                "spende euro",
            ),
            (
                {
                    "kind": "adjustment",
                    "legs": [self.leg(self.ledger, self.btc, "1", "in")],
                },
                "motivo",
            ),
            (
                {
                    "kind": "fee",
                    "legs": [self.leg(self.ledger, self.btc, "-0.1", "in")],
                },
                "segno",
            ),
        ]
        for payload, message in cases:
            body = self.create({"at": _at(1), **payload}, status=400)
            self.assertIn(message, body["detail"], payload["kind"])
        future = (datetime.now(UTC) + timedelta(days=2)).isoformat()
        body = self.create(
            {
                "kind": "reward",
                "at": future,
                "legs": [self.leg(self.ledger, self.btc, "1", "in")],
            },
            status=400,
        )
        self.assertIn("futuro", body["detail"])

    def test_list_filters_and_attention(self) -> None:
        self.create(
            {
                "kind": "reward",
                "subtype": "staking",
                "at": _at(5),
                "legs": [self.leg(self.ledger, self.btc, "0.001", "in")],
            }
        )
        self.create(
            {
                "kind": "spend",
                "at": _at(4),
                "reason": "Truffa",
                "legs": [self.leg(self.ledger, self.btc, "0.0005", "out")],
            }
        )
        self.create(
            {
                "kind": "fee",
                "at": _at(3),
                "reason": "gas",
                "legs": [self.leg(self.ledger, self.btc, "0.00001", "fee")],
            }
        )
        listing = self.get("/crypto/operations")
        self.assertEqual(listing["total"], 3)
        self.assertEqual(
            [op["kind"] for op in listing["results"]], ["fee", "spend", "reward"]
        )
        self.assertEqual(listing["summary"]["attention"], 2)
        attention = self.get("/crypto/operations", attention="true")
        self.assertEqual(
            {op["kind"] for op in attention["results"]}, {"reward", "spend"}
        )
        labels = {
            pill["label"] for op in attention["results"] for pill in op["treatment"]
        }
        self.assertIn("minusvalenza: da decidere", labels)
        self.assertIn("da valutare", labels)
        self.assertEqual(self.get("/crypto/operations", q="truffa")["total"], 1)
        self.assertEqual(self.get("/crypto/operations", kind="fee")["total"], 1)

    def test_update_keeps_origin_and_delete_needs_the_permission(self) -> None:
        operation = self.create(
            {
                "kind": "reward",
                "at": _at(5),
                "eur_value": "3",
                "legs": [self.leg(self.ledger, self.btc, "0.001", "in")],
            }
        )
        response = self.client.put(
            f"/api/crypto/operations/{operation['id']}",
            json={
                "kind": "reward",
                "at": _at(5),
                "eur_value": "4",
                "declared": False,
                "legs": [self.leg(self.ledger, self.btc, "0.002", "in")],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()
        self.assertEqual(updated["legs"][0]["quantity"], "0.002")
        self.assertFalse(updated["declared"])
        self.assertEqual(updated["source"], "manual")
        # Una venue nel registro non si cancella: si archivia.
        response = self.client.delete(f"/api/crypto/venues/{self.ledger['id']}")
        self.assertEqual(response.status_code, 409)
        response = self.client.delete(f"/api/crypto/operations/{operation['id']}")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.get("/crypto/operations")["total"], 0)

    def test_operations_stay_with_their_owner(self) -> None:
        operation = self.create(
            {
                "kind": "reward",
                "at": _at(5),
                "legs": [self.leg(self.ledger, self.btc, "0.001", "in")],
            }
        )
        self.switch_to_new_user("secondo", "password-secondo", crypto_enabled=True)
        self.assertEqual(self.get("/crypto/operations")["total"], 0)
        response = self.client.get(f"/api/crypto/operations/{operation['id']}")
        self.assertEqual(response.status_code, 404)
        body = self.create(
            {
                "kind": "reward",
                "at": _at(5),
                "legs": [self.leg(self.ledger, self.btc, "0.001", "in")],
            },
            status=400,
        )
        self.assertIn("non è tua", body["detail"])

    def test_new_routes_answer_403_without_the_section(self) -> None:
        self.enable(on=False)
        for method, path in (
            ("GET", "/api/crypto/operations"),
            ("POST", "/api/crypto/operations"),
            ("GET", "/api/crypto/imports"),
            ("GET", "/api/crypto/export"),
            ("GET", "/api/crypto/reconcile"),
            ("GET", "/api/crypto/tax"),
            ("GET", "/api/crypto/tax/years/2024"),
        ):
            response = self.client.request(method, path, json={})
            self.assertEqual(response.status_code, 403, f"{method} {path}")


class ImportTests(RegistryCase):
    def setUp(self) -> None:
        super().setUp()
        closes = dict.fromkeys(_days(10), 100.0)
        _yahoo("BTC-USD", closes)

    def test_preview_matches_creates_and_values(self) -> None:
        self.venue("ledger")  # stesso nome, maiuscole diverse
        preview = self.upload(sample_file())
        draft = preview["draft"]
        self.assertEqual(draft["counts"]["new"], 5)
        venues = {row["name"]: row for row in draft["venues"]}
        self.assertEqual(venues["Ledger"]["action"], "match")
        self.assertEqual(venues["Exchange vecchio"]["action"], "create")
        assets = {row["key"]: row["action"] for row in draft["assets"]}
        self.assertEqual(assets, {"EUR": "fiat", "BTC": "add", "PIX": "manual"})
        self.assertFalse(draft["ready"])
        self.assertEqual(draft["years"]["2023"], {"buy": 1, "transfer": 1, "swap": 1})

        batch_id = preview["batch"]["id"]
        preview = self.post(f"/crypto/imports/{batch_id}/assets", {"key": "BTC"})
        draft = preview["draft"]
        self.assertTrue(draft["ready"], draft["blockers"])
        # Il provento di BTC si valuta con la chiusura del giorno (100 $ x 0,9).
        self.assertEqual(draft["valuation"]["daily_close"], {"count": 1, "value": 0.09})
        self.assertEqual(len(draft["valuation"]["unpriced"]), 1)
        pixel = draft["valuation"]["unpriced"][0]
        preview = self.client.patch(
            f"/api/crypto/imports/{batch_id}", json={"values": {pixel["ref"]: "2,5"}}
        ).json()
        self.assertEqual(preview["draft"]["valuation"]["manual"]["count"], 1)

        result = self.post(f"/crypto/imports/{batch_id}/commit", {})
        self.assertEqual(result["summary"]["created"], 5)
        self.assertEqual(result["summary"]["venues"], 1)
        listing = self.get("/crypto/operations")
        values = {
            op["source_ref"]: (op["eur_value"], op["eur_value_source"])
            for op in listing["results"]
        }
        self.assertEqual(values["estratto#12"], (0.09, "daily_close"))
        self.assertEqual(values["estratto#13"], (2.5, "manual"))
        self.assertEqual(listing["summary"]["by_source"], {"excel": 3, "binance": 2})
        swap = next(op for op in listing["results"] if op["kind"] == "swap")
        self.assertEqual(
            swap["relevance_effective"],
            {"relevant": False, "forced": True, "why": "criterio dell'Excel"},
        )
        archived = next(
            v
            for v in self.get("/crypto/venues")["results"]
            if v["name"] == "Exchange vecchio"
        )
        self.assertTrue(archived["archived"])

    def test_the_commit_widens_the_dollar_history_past_the_short_brake(self) -> None:
        # «Aggiungi da CoinGecko» chiede il cambio di oggi pochi minuti prima:
        # senza force il freno dei 15 minuti salterebbe la storia del provento.
        preview = self.upload(sample_file())
        batch_id = preview["batch"]["id"]
        self.post(f"/crypto/imports/{batch_id}/assets", {"key": "BTC"})
        self.refresh_rates.reset_mock()
        self.post(f"/crypto/imports/{batch_id}/commit", {})
        calls = [
            c for c in self.refresh_rates.call_args_list if c.kwargs.get("start_date")
        ]
        self.assertTrue(calls)
        self.assertTrue(all(c.kwargs.get("force") for c in calls), calls)

    def test_the_relevance_date_reaches_an_asset_added_from_coingecko(self) -> None:
        # USDC nell'app vera si aggiunge da CoinGecko nella bozza: la data del
        # file deve arrivare anche lì, e l'annullamento la toglie.
        payload = sample_file()
        btc = next(a for a in payload["assets"] if a["symbol"] == "BTC")
        btc["swap_relevant_from"] = "2024-06-30"
        preview = self.upload(payload)
        batch_id = preview["batch"]["id"]
        self.post(f"/crypto/imports/{batch_id}/assets", {"key": "BTC"})
        result = self.post(f"/crypto/imports/{batch_id}/commit", {})
        self.assertEqual(result["summary"]["relevance"], 1)

        def relevant_from() -> str | None:
            return next(
                a for a in self.get("/crypto/assets")["results"] if a["symbol"] == "BTC"
            )["swap_relevant_from"]

        self.assertEqual(relevant_from(), "2024-06-30")
        self.post(f"/crypto/imports/{batch_id}/undo", {})
        self.assertIsNone(relevant_from())

    def test_a_relevance_date_chosen_in_the_app_is_kept(self) -> None:
        mine = self.add("bitcoin")
        self.client.patch(
            f"/api/crypto/assets/{mine['id']}",
            json={"swap_relevant_from": "2025-01-01"},
        )
        payload = sample_file()
        btc = next(a for a in payload["assets"] if a["symbol"] == "BTC")
        btc["swap_relevant_from"] = "2024-06-30"
        result = self.import_all(payload)
        self.assertNotIn("relevance", result["summary"])
        asset = next(
            a for a in self.get("/crypto/assets")["results"] if a["id"] == mine["id"]
        )
        self.assertEqual(asset["swap_relevant_from"], "2025-01-01")

    def test_a_payment_in_crypto_is_valued_like_a_reward(self) -> None:
        payload = sample_file()
        payload["operations"].append(
            {
                "kind": "sell",
                "subtype": "payment",
                "at": _at(2),
                "legs": [
                    {
                        "venue": "Ledger",
                        "network": "bitcoin",
                        "asset": "BTC",
                        "quantity": "-0.0002",
                        "role": "out",
                    }
                ],
                "eur_value": None,
                "valuation": "daily_close",
                "reason": "Bollo trattenuto",
                "note": None,
                "source": "binance",
                "source_ref": "estratto#30",
                "source_local_time": None,
            }
        )
        self.import_all(payload)
        payment = self.get("/crypto/operations", kind="sell")["results"][0]
        # 0,0002 BTC x 101 $ x 0,9: la serie finta dell'aggiunta da CoinGecko.
        self.assertEqual(payment["eur_value"], 0.02)
        self.assertEqual(payment["eur_value_source"], "daily_close")
        self.assertEqual(payment["attention"], [])

    def test_the_same_file_twice_duplicates_nothing(self) -> None:
        self.import_all(sample_file())
        again = self.upload(sample_file())["draft"]
        self.assertEqual(again["counts"]["same"], 5)
        self.assertEqual(again["counts"]["new"], 0)
        self.assertEqual(again["writes"], 0)

    def test_a_changed_row_lets_the_user_choose(self) -> None:
        self.import_all(sample_file())
        changed = sample_file()
        changed["operations"][0]["legs"][1]["quantity"] = "0.0041"
        changed["operations"].append(
            {
                "kind": "fee",
                "subtype": None,
                "at": _at(1),
                "legs": [
                    {
                        "venue": "Ledger",
                        "network": "bitcoin",
                        "asset": "BTC",
                        "quantity": "-0.00001",
                        "role": "fee",
                    }
                ],
                "eur_value": None,
                "reason": "gas",
                "note": None,
                "source": "binance",
                "source_ref": "estratto#20",
                "source_local_time": None,
            }
        )
        preview = self.upload(changed)
        draft = preview["draft"]
        self.assertEqual(
            draft["counts"], {**draft["counts"], "new": 1, "changed": 1, "same": 4}
        )
        row = next(r for r in draft["rows"] if r["status"] == "changed")
        self.assertEqual(row["decision"], "file")
        self.assertEqual(row["changes"][0]["field"], "gambe")
        batch_id = preview["batch"]["id"]
        preview = self.client.patch(
            f"/api/crypto/imports/{batch_id}", json={"changed": {row["ref"]: "app"}}
        ).json()
        self.assertEqual(preview["draft"]["updates"], 0)
        self.post(f"/crypto/imports/{batch_id}/commit", {})
        buy = next(
            op
            for op in self.get("/crypto/operations")["results"]
            if op["kind"] == "buy"
        )
        self.assertEqual(
            next(leg for leg in buy["legs"] if leg["role"] == "in")["quantity"], "0.004"
        )
        # Il file non e' cambiato dall'ultima volta: l'app resta com'e', senza chiedere.
        again = self.upload(changed)["draft"]
        self.assertEqual(again["counts"]["kept"], 1)
        self.assertEqual(again["counts"]["changed"], 0)

    def test_an_operation_edited_in_the_app_shows_as_changed(self) -> None:
        self.import_all(sample_file())
        buy = next(
            op
            for op in self.get("/crypto/operations")["results"]
            if op["kind"] == "buy"
        )
        legs = [
            {
                "venue_id": leg["venue_id"],
                "asset_id": leg["asset"]["id"],
                "quantity": leg["quantity"],
                "role": leg["role"],
            }
            for leg in buy["legs"]
        ]
        response = self.client.put(
            f"/api/crypto/operations/{buy['id']}",
            json={
                "kind": "buy",
                "at": buy["at"],
                "legs": legs,
                "eur_value": "100",
                "note": "controllato sulla mail",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        draft = self.upload(sample_file())["draft"]
        self.assertEqual(draft["counts"]["changed"], 1)
        row = next(r for r in draft["rows"] if r["status"] == "changed")
        self.assertEqual(
            row["changes"],
            [{"field": "nota", "app": "controllato sulla mail", "file": None}],
        )

    def test_undo_removes_the_import_until_its_operations_change(self) -> None:
        result = self.import_all(sample_file())
        batch_id = result["batch"]["id"]
        batches = self.get("/crypto/imports")["results"]
        self.assertIsNone(batches[0]["undo_blocker"])
        undone = self.post(f"/crypto/imports/{batch_id}/undo", {})
        self.assertEqual(undone["batch"]["status"], "undone")
        self.assertEqual(self.get("/crypto/operations")["total"], 0)
        names = {v["name"] for v in self.get("/crypto/venues")["results"]}
        self.assertNotIn("Exchange vecchio", names)
        symbols = {a["symbol"] for a in self.get("/crypto/assets")["results"]}
        self.assertNotIn("PIX", symbols)

        result = self.import_all(sample_file())
        reward = self.get("/crypto/operations", q="estratto#12")["results"][0]
        self.client.delete(f"/api/crypto/operations/{reward['id']}")
        response = self.client.post(f"/api/crypto/imports/{result['batch']['id']}/undo")
        self.assertEqual(response.status_code, 409)
        self.assertIn("tolta", response.json()["detail"]["message"])

    def test_export_then_import_then_export_gives_the_same_file(self) -> None:
        self.import_all(sample_file())
        ledger = next(
            v for v in self.get("/crypto/venues")["results"] if v["name"] == "Ledger"
        )
        btc = next(
            a for a in self.get("/crypto/assets")["results"] if a["symbol"] == "BTC"
        )
        manual = self.post(
            "/crypto/operations",
            {
                "kind": "fee",
                "at": _at(1),
                "reason": "gas",
                "legs": [
                    {
                        "venue_id": ledger["id"],
                        "asset_id": btc["id"],
                        "quantity": "0.00002",
                        "role": "fee",
                    }
                ],
            },
        )
        first = self.client.get("/api/crypto/export").json()
        self.assertIn(
            "attachment",
            self.client.get("/api/crypto/export").headers["content-disposition"],
        )
        self.assertEqual(len(first["operations"]), 6)
        self.assertEqual(first["operations"][-1]["source_ref"], f"app#{manual['id']}")
        valued = next(
            op for op in first["operations"] if op["source_ref"] == "estratto#12"
        )
        self.assertIsNone(valued["eur_value"])
        self.assertEqual(valued["valuation"], "daily_close")
        # Nella stessa installazione: tutto gia' presente.
        self.assertEqual(self.upload(first)["draft"]["counts"]["same"], 6)
        # In un registro vuoto: lo stesso file al ritorno.
        self.switch_to_new_user("altro", "password-altro", crypto_enabled=True)
        self.import_all(copy.deepcopy(first))
        second = self.client.get("/api/crypto/export").json()
        for row in first["operations"] + second["operations"]:
            row.pop("source_ref") if row["source_ref"].startswith("app#") else None
        self.assertEqual(first, second)

    def test_report_and_year_export(self) -> None:
        self.import_all(sample_file())
        year = self.client.get("/api/crypto/export", params={"year": 2023}).json()
        self.assertEqual(len(year["operations"]), 3)
        self.assertNotIn("tax_opening", year)
        report = self.client.get("/api/crypto/export", params={"kind": "report"}).json()
        self.assertEqual(report["format"], "crypto-control/1")
        self.assertEqual(report["operations"]["count"], 5)
        self.assertNotIn("xpub", json.dumps(report))

    def test_a_file_in_another_format_is_refused(self) -> None:
        response = self.client.post(
            "/api/crypto/imports", json={"content": json.dumps({"format": "altro"})}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("crypto-registry/1", response.json()["detail"])


class ReconcileTests(RegistryCase):
    def setUp(self) -> None:
        super().setUp()
        self.btc = self.add("bitcoin")
        self.steth = self.add("wrapped-steth")
        self.nexo = self.venue(
            "Nexo",
            [
                {"asset_id": self.btc["id"], "quantity": "1.5"},
                {"asset_id": self.steth["id"], "quantity": "2"},
            ],
        )

    def reward(self, asset: dict, quantity: str, days_ago: int = 3) -> dict:
        return self.post(
            "/crypto/operations",
            {
                "kind": "reward",
                "at": _at(days_ago),
                "legs": [
                    {
                        "venue_id": self.nexo["id"],
                        "asset_id": asset["id"],
                        "quantity": quantity,
                        "role": "in",
                    }
                ],
            },
        )

    def rows(self) -> dict:
        payload = self.get("/crypto/reconcile")
        return payload, {row["asset"]["symbol"]: row for row in payload["rows"]}

    def test_read_against_expected(self) -> None:
        self.reward(self.btc, "1.5")
        self.reward(self.steth, "2.5")
        payload, rows = self.rows()
        self.assertEqual(rows["BTC"]["status"], "ok")
        self.assertEqual(rows["WSTETH"]["status"], "mismatch")
        self.assertEqual(rows["WSTETH"]["difference"], "-0.5")
        self.assertEqual(rows["WSTETH"]["suggested_kind"], "fee")
        self.assertEqual(payload["summary"]["ok"], 1)
        self.assertEqual(payload["summary"]["mismatch"], 1)

        # Spiegata senza operazione: grigia finche' la differenza resta quella.
        self.post(
            "/crypto/reconcile/explain",
            {
                "venue_id": self.nexo["id"],
                "asset_id": self.steth["id"],
                "note": "unbonding in corso",
            },
        )
        _, rows = self.rows()
        self.assertEqual(rows["WSTETH"]["status"], "explained")
        self.reward(self.steth, "0.1", days_ago=2)
        _, rows = self.rows()
        self.assertEqual(rows["WSTETH"]["status"], "mismatch")
        self.assertTrue(rows["WSTETH"]["explanation"]["stale"])

    def test_an_operation_after_the_reading_waits_for_the_next(self) -> None:
        self.reward(self.btc, "1.5")
        # Due minuti dopo la lettura dei saldi (fatta in setUp): non e' futuro.
        later = (datetime.now(UTC) + timedelta(minutes=2)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        self.post(
            "/crypto/operations",
            {
                "kind": "reward",
                "at": later,
                "legs": [
                    {
                        "venue_id": self.nexo["id"],
                        "asset_id": self.btc["id"],
                        "quantity": "1",
                        "role": "in",
                    }
                ],
            },
        )
        _, rows = self.rows()
        self.assertEqual(rows["BTC"]["status"], "ok")
        self.assertEqual(rows["BTC"]["expected"], "1.5")

    def test_compound_adjustment_closes_the_rows_together(self) -> None:
        self.reward(self.btc, "1.6")
        self.reward(self.steth, "1.9")
        _, rows = self.rows()
        self.assertEqual(
            {rows["BTC"]["status"], rows["WSTETH"]["status"]}, {"mismatch"}
        )
        operation = self.post(
            "/crypto/reconcile/compound",
            {
                "venue_id": self.nexo["id"],
                "at": _at(1),
                "reason": "polvere convertita",
                "rows": [{"asset_id": self.btc["id"]}, {"asset_id": self.steth["id"]}],
            },
        )
        self.assertEqual(operation["kind"], "swap")
        self.assertEqual(operation["subtype"], "compound_adjustment")
        self.assertFalse(operation["relevance_effective"]["relevant"])
        self.assertIn(
            "rettifica composta", {p["label"] for p in operation["treatment"]}
        )
        payload, rows = self.rows()
        self.assertEqual(payload["summary"]["mismatch"], 0)
        self.assertEqual(payload["summary"]["ok"], 2)

    def test_compound_needs_both_directions(self) -> None:
        self.reward(self.btc, "1.6")
        self.reward(self.steth, "2.1")
        response = self.client.post(
            "/api/crypto/reconcile/compound",
            json={
                "venue_id": self.nexo["id"],
                "at": _at(1),
                "reason": "x",
                "rows": [{"asset_id": self.btc["id"]}, {"asset_id": self.steth["id"]}],
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("rettifica libera", response.json()["detail"])


class RegistryHistoryTests(RegistryCase):
    def test_the_curve_starts_from_the_first_operation(self) -> None:
        # Aggiungere l'asset scarica la serie finta di Yahoo: 101 $ ogni giorno.
        btc = self.add("bitcoin")
        venue = self.venue("Ledger")
        self.post(
            "/crypto/operations",
            {
                "kind": "reward",
                "at": _at(6),
                "legs": [
                    {
                        "venue_id": venue["id"],
                        "asset_id": btc["id"],
                        "quantity": "2",
                        "role": "in",
                    }
                ],
            },
        )
        curve = self.get("/crypto/history", source="registry")
        self.assertEqual(curve["source"], "registry")
        self.assertEqual(curve["first_day"], _at(6)[:10])
        self.assertEqual(len(curve["points"]), 7)
        # 2 BTC x 101 $ x 0,9.
        self.assertEqual(curve["points"][1]["value_eur"], 181.8)
        self.assertEqual(self.get("/crypto/history")["source"], "snapshots")


class ExcelPricesTests(RegistryCase):
    """Giro C7: i prezzi dell'Excel nel file riempiono solo i buchi (docs/technical/cripto.md §8.4)."""

    def setUp(self) -> None:
        super().setUp()
        _yahoo("BTC-USD", dict.fromkeys(_days(10), 100.0))
        # Il cambio di tutti i giorni dei prezzi del file: 0,8 euro per dollaro.
        _yahoo("USDEUR=X", dict.fromkeys(_days(40), 0.8))
        self.old = _days(40)[:20]  # da 40 a 21 giorni fa

    def with_prices(self) -> dict:
        payload = sample_file()
        payload["prices"] = [
            {
                "asset": "PIX",
                "currency": "EUR",
                "source": "excel",
                "points": [[day, 2.0] for day in self.old],
            },
            {
                "asset": "BTC",
                "currency": "EUR",
                "source": "excel",
                "points": [[day, 80.0] for day in self.old],
            },
        ]
        return payload

    def asset(self, symbol: str) -> dict:
        return next(
            a for a in self.get("/crypto/assets")["results"] if a["symbol"] == symbol
        )

    def test_preview_says_what_each_series_does(self) -> None:
        preview = self.upload(self.with_prices())
        prices = preview["draft"]["prices"]
        effects = {row["asset"]: row["effect"] for row in prices["assets"]}
        # BTC si aggiunge da CoinGecko: la serie si sceglie allora.
        self.assertEqual(effects, {"PIX": "series", "BTC": "pending"})
        self.assertEqual(prices["points"], 40)
        batch_id = preview["batch"]["id"]
        preview = self.post(f"/crypto/imports/{batch_id}/assets", {"key": "BTC"})
        effects = {
            row["asset"]: row["effect"] for row in preview["draft"]["prices"]["assets"]
        }
        self.assertEqual(effects["BTC"], "unused")

    def test_an_asset_without_series_takes_them_and_yahoo_is_not_touched(self) -> None:
        result = self.import_all(self.with_prices())
        summary = result["summary"]
        self.assertEqual(summary["prices_assets"], 2)
        self.assertEqual(summary["prices_rows"], 40)
        self.assertEqual(summary["prices_series"], 1)
        pixel = self.asset("PIX")
        self.assertEqual(pixel["price_provider"], "manual")
        self.assertEqual(pixel["archive"]["use"], "series")
        # 2 € al cambio di 0,8: 2,5 $ in cache, e di nuovo 2 € alla lettura.
        hint = self.get(
            "/crypto/operations/price",
            asset_id=pixel["id"],
            at=f"{self.old[3]}T12:00:00Z",
        )
        self.assertAlmostEqual(hint["price_eur"], 2.0, places=9)
        btc = self.asset("BTC")
        self.assertEqual(btc["price_provider"], "yahoo")
        self.assertEqual(btc["archive"]["use"], "unused")
        hint = self.get(
            "/crypto/operations/price",
            asset_id=btc["id"],
            at=f"{self.old[3]}T12:00:00Z",
        )
        self.assertIsNone(hint["price_eur"])  # Yahoo comincia dieci giorni fa

    def test_before_a_coingecko_series_the_archive_values_the_day(self) -> None:
        self.import_all(self.with_prices())
        btc = self.asset("BTC")
        self.client.patch(
            f"/api/crypto/assets/{btc['id']}", json={"price_provider": "coingecko"}
        )
        from test_crypto import _coingecko

        _coingecko("bitcoin", dict.fromkeys(_days(10), 110.0))
        btc = self.asset("BTC")
        self.assertEqual(btc["archive"]["use"], "before")
        self.assertEqual(btc["archive"]["until"], _days(10)[0])

        def price(day: str) -> float | None:
            return self.get(
                "/crypto/operations/price", asset_id=btc["id"], at=f"{day}T12:00:00Z"
            )["price_eur"]

        self.assertAlmostEqual(price(self.old[0]), 80.0, places=9)
        self.assertAlmostEqual(price(_days(10)[0]), 88.0, places=9)  # 110 $ x 0,8
        # L'ultimo prezzo dell'Excel vale una settimana, non fino alla serie.
        gap = _days(40)
        self.assertAlmostEqual(price(gap[22]), 80.0, places=9)
        self.assertIsNone(price(gap[28]))

    def test_without_the_administrator_the_prices_are_skipped(self) -> None:
        self.switch_to_new_user("altro", "password-altro", crypto_enabled=True)
        result = self.import_all(self.with_prices())
        self.assertEqual(result["summary"]["prices_skipped"], 2)
        self.assertNotIn("prices_assets", result["summary"])
        self.assertIsNone(self.asset("PIX")["archive"])

    def test_export_carries_the_archive_and_comes_back_the_same(self) -> None:
        self.import_all(self.with_prices())
        first = self.client.get("/api/crypto/export").json()
        prices = {item["asset"]: item for item in first["prices"]}
        self.assertEqual(prices["PIX"]["points"][0], [self.old[0], 2.0])
        self.assertEqual(len(prices["BTC"]["points"]), 20)
        self.switch_to_new_user("altro", "password-altro", crypto_enabled=True)
        self.import_all(copy.deepcopy(first))
        second = self.client.get("/api/crypto/export").json()
        self.assertEqual(first["prices"], second["prices"])

    def test_prices_for_an_asset_outside_the_file_are_refused(self) -> None:
        payload = self.with_prices()
        payload["prices"][0]["asset"] = "ALTRO"
        response = self.client.post(
            "/api/crypto/imports", json={"content": json.dumps(payload)}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("ALTRO", response.json()["detail"])


class TaxTests(RegistryCase):
    """Giro C7: il motore LIFO sul registro importato, dalle rotte."""

    def setUp(self) -> None:
        super().setUp()
        _yahoo("BTC-USD", dict.fromkeys(_days(10), 100.0))

    def test_lots_years_and_the_cost_check(self) -> None:
        self.import_all(sample_file())
        overview = self.get("/crypto/tax")
        self.assertEqual(overview["start"], sample_file()["tax_opening"]["start"])
        self.assertEqual(overview["check"]["difference_eur"], 0)
        rows = {row["asset"]["symbol"]: row for row in overview["assets"]}
        self.assertIn("BTC", rows)
        btc = rows["BTC"]
        lots = self.get(f"/crypto/tax/assets/{btc['asset']['id']}")
        self.assertEqual(len(lots["lots"]), btc["lots"])
        self.assertTrue(all(lot["origin"]["kind"] for lot in lots["lots"]))
        years = [row["year"] for row in overview["years"]]
        self.assertEqual(years, sorted(years))
        detail = self.get(f"/crypto/tax/years/{years[0]}")
        self.assertEqual(detail["summary"]["year"], years[0])
        self.assertEqual(detail["years"], years)
        self.assertIsInstance(detail["warnings"], list)

    def test_value_latent_and_lots_against_the_registry(self) -> None:
        """La vista Strati: valore di oggi, latente, strati contro registro."""
        self.import_all(sample_file())
        overview = self.get("/crypto/tax")
        rows = {row["asset"]["symbol"]: row for row in overview["assets"]}
        btc = rows["BTC"]
        self.assertEqual(btc["match"], "ok")
        self.assertEqual(btc["difference"], "0")
        if btc["value_eur"] is not None:
            self.assertAlmostEqual(
                btc["latent_eur"], btc["value_eur"] - btc["cost_eur"], places=2
            )
        totals = overview["totals"]
        self.assertEqual(totals["lots"], sum(row["lots"] for row in rows.values()))
        self.assertEqual(totals["assets_compared"], len(rows))
        self.assertEqual(
            totals["assets_matching"],
            sum(1 for row in rows.values() if row["match"] == "ok"),
        )
        for warning in overview["warnings"]:
            self.assertTrue(warning["code"].startswith("crypto."))
            self.assertFalse(warning["message"].startswith("crypto."))

    def test_an_operation_is_found_by_its_id(self) -> None:
        """Il Fisco apre il registro su un'operazione: la ricerca trova l'id."""
        self.import_all(sample_file())
        operation = self.get("/crypto/operations")["results"][0]
        found = self.get("/crypto/operations", q=operation["id"])
        self.assertEqual([item["id"] for item in found["results"]], [operation["id"]])

    def test_a_cost_adjustment_from_the_form(self) -> None:
        """M14 dalle rotte: il costo prima, la rettifica, il costo dopo."""
        self.import_all(sample_file())
        overview = self.get("/crypto/tax")
        btc = next(row for row in overview["assets"] if row["asset"]["symbol"] == "BTC")
        venue = self.get("/crypto/operations/options")["venues"][0]
        at = "2099-01-01T00:00:00Z"
        before = self.get("/crypto/tax/cost", asset_id=btc["asset"]["id"], at=at)
        self.assertEqual(before["cost_eur"], btc["cost_eur"])
        payload = {
            "kind": "adjustment",
            "subtype": "cost",
            "at": "2026-01-02T10:00:00Z",
            "reason": "concordato col commercialista",
            "legs": [
                {
                    "venue_id": venue["id"],
                    "asset_id": btc["asset"]["id"],
                    "quantity": "0",
                    "role": "in",
                    "cost_eur": "-10.5",
                }
            ],
        }
        created = self.client.post("/api/crypto/operations", json=payload)
        self.assertEqual(created.status_code, 200, created.text)
        operation = created.json()
        self.assertIn(
            "costo in meno", [pill["label"] for pill in operation["treatment"]]
        )
        after = self.get("/crypto/tax/cost", asset_id=btc["asset"]["id"], at=at)
        self.assertAlmostEqual(after["cost_eur"], btc["cost_eur"] - 10.5, places=2)
        # Il modulo che la modifica vede il costo senza di lei.
        again = self.get(
            "/crypto/tax/cost",
            asset_id=btc["asset"]["id"],
            at=at,
            without=operation["id"],
        )
        self.assertEqual(again["cost_eur"], btc["cost_eur"])
        self.assertEqual(self.get("/crypto/tax")["check"]["difference_eur"], 0)
        # Una rettifica di costo non cambia le quantita' e chiede l'importo.
        for leg in (
            {"quantity": "1", "cost_eur": "5"},
            {"quantity": "0", "cost_eur": None},
        ):
            wrong = {**payload, "legs": [{**payload["legs"][0], **leg}]}
            response = self.client.post("/api/crypto/operations", json=wrong)
            self.assertEqual(response.status_code, 400, response.text)

    def test_an_exclusion_needs_a_reason_and_a_taxable_kind(self) -> None:
        self.import_all(sample_file())
        reward = self.get("/crypto/operations", kind="reward")["results"][0]
        venue = reward["legs"][0]["venue_id"]
        asset = reward["legs"][0]["asset"]["id"]
        base = {
            "kind": "reward",
            "subtype": "airdrop",
            "at": "2026-01-02T10:00:00Z",
            "eur_value": "12",
            "legs": [
                {"venue_id": venue, "asset_id": asset, "quantity": "1", "role": "in"}
            ],
        }
        missing = self.client.post(
            "/api/crypto/operations", json={**base, "tax_exclusion": {"reason": ""}}
        )
        self.assertEqual(missing.status_code, 400, missing.text)
        made = self.client.post(
            "/api/crypto/operations",
            json={**base, "tax_exclusion": {"reason": "airdrop non vendibile"}},
        )
        self.assertEqual(made.status_code, 200, made.text)
        self.assertEqual(
            made.json()["tax_exclusion"],
            {"reason": "airdrop non vendibile", "effect": "zero_cost"},
        )
        fee = self.client.post(
            "/api/crypto/operations",
            json={
                **base,
                "kind": "fee",
                "subtype": None,
                "reason": "gas",
                "legs": [{**base["legs"][0], "quantity": "-0.1", "role": "fee"}],
                "tax_exclusion": {"reason": "no"},
            },
        )
        self.assertEqual(fee.status_code, 400, fee.text)

    def test_the_relevance_date_of_an_asset(self) -> None:
        usdc = self.add("euro-coin")
        response = self.client.patch(
            f"/api/crypto/assets/{usdc['id']}",
            json={"swap_relevant_from": "2024-06-30"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["swap_relevant_from"], "2024-06-30")
        cleared = self.client.patch(
            f"/api/crypto/assets/{usdc['id']}", json={"swap_relevant_from": None}
        ).json()
        self.assertIsNone(cleared["swap_relevant_from"])

    # -------------------------------------------------------------- giro C8

    def test_the_value_tax_by_year_and_container(self) -> None:
        """Anni e dettaglio portano il prospetto per contenitore e lo stato."""
        self.import_all(sample_file())
        overview = self.get("/crypto/tax")
        years = [row["year"] for row in overview["value_tax"]]
        self.assertEqual(years, sorted(years, reverse=True))
        self.assertIn(2024, years)
        detail = self.get("/crypto/tax/years/2024")
        self.assertEqual(detail["state"]["status"], "open")
        self.assertTrue(detail["state"]["closable"])
        ledger = next(
            row for row in detail["prospectus"]["rows"] if row["container"] == "Ledger"
        )
        self.assertTrue(ledger["held_from_start"])
        self.assertEqual(ledger["days"], 366)
        self.assertEqual(ledger["venues"], ["Ledger"])
        declared = self.get("/crypto/tax/years/2023")["state"]
        self.assertEqual(
            (declared["status"], declared["reopenable"]), ("closed", False)
        )

    def test_closing_and_reopening_a_year(self) -> None:
        """Si chiude un anno finito, non quello in corso; si riapre solo se dell'app."""
        self.import_all(sample_file())
        current = datetime.now(UTC).year
        refused = self.client.post(f"/api/crypto/tax/years/{current}/close")
        self.assertEqual(refused.status_code, 400, refused.text)
        closed = self.post("/crypto/tax/years/2024/close", {})
        self.assertEqual(
            (closed["state"]["status"], closed["state"]["reopenable"]), ("closed", True)
        )
        frozen = closed["summary"]["declared"]
        self.assertEqual(frozen["origin"], "app")
        self.assertIsNotNone(frozen["closed_at"])
        again = self.client.post("/api/crypto/tax/years/2024/close")
        self.assertEqual(again.status_code, 409, again.text)
        # Il valore finale chiuso e' il valore iniziale dell'anno dopo.
        after = self.get("/crypto/tax/years/2025")["prospectus"]["rows"]
        ledger = next(row for row in after if row["container"] == "Ledger")
        self.assertEqual(ledger["previous_source"], "declared")
        excel = self.client.post("/api/crypto/tax/years/2023/reopen")
        self.assertEqual(excel.status_code, 409, excel.text)
        reopened = self.post("/crypto/tax/years/2024/reopen", {})
        self.assertEqual(reopened["state"]["status"], "open")

    def test_what_changes_in_a_closed_year(self) -> None:
        """L'anteprima del modulo: solo gli anni chiusi toccati, prima e dopo."""
        self.import_all(sample_file())
        self.post("/crypto/tax/years/2024/close", {})
        reward = self.get("/crypto/operations", kind="reward")["results"][0]
        payload = {
            "kind": "reward",
            "subtype": "staking",
            "at": "2024-06-01T10:00:00Z",
            "eur_value": "50",
            "legs": [
                {
                    "venue_id": reward["legs"][0]["venue_id"],
                    "asset_id": reward["legs"][0]["asset"]["id"],
                    "quantity": "1",
                    "role": "in",
                }
            ],
        }
        result = self.post("/crypto/tax/impact", {"operation": payload})
        [year] = result["years"]
        self.assertEqual(year["year"], 2024)
        self.assertEqual(
            year["income_count"]["after"], year["income_count"]["before"] + 1
        )
        labels = {line["label"]: line for line in year["changes"]}
        self.assertEqual(labels["Proventi"]["after"], labels["Proventi"]["before"] + 50)
        # Un anno aperto non ha niente da avvisare.
        payload["at"] = _at(1)
        self.assertEqual(
            self.post("/crypto/tax/impact", {"operation": payload}), {"years": []}
        )
        # Il registro non e' cambiato.
        self.assertEqual(
            len(self.get("/crypto/operations", kind="reward")["results"]), 2
        )

    def test_the_year_as_csv(self) -> None:
        self.import_all(sample_file())
        response = self.client.get("/api/crypto/tax/years/2024/export")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("cripto-fisco-2024.csv", response.headers["content-disposition"])
        lines = response.text.lstrip("﻿").splitlines()
        self.assertTrue(lines[0].startswith("sezione,data,operazione"))
        self.assertTrue(any(line.startswith("imposta sul valore,") for line in lines))
        self.assertTrue(lines[-1].startswith("totale,"))

    def test_the_container_and_the_withheld_stamp_duty_of_a_venue(self) -> None:
        venue = self.venue("Conto")
        updated = self.client.patch(
            f"/api/crypto/venues/{venue['id']}",
            json={"tax_container": "Ledger", "stamp_duty_paid": True},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(
            (updated.json()["tax_container"], updated.json()["stamp_duty_paid"]),
            ("Ledger", True),
        )
