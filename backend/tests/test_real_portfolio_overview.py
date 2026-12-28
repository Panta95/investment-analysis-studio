"""L'elenco dei portafogli reali come card di lavoro: valore, un anno e le cose
da fare di ciascun portafoglio, con gli stessi numeri delle pagine."""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta

from _api_support import ApiTestCase
from _data_support import daily_prices, stock_card


class RealPortfolioOverviewTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.setup_and_login()
        today = date.today()
        days = 500
        start = today - timedelta(days=days - 1)
        self.equity = stock_card("EQTY.MI", default_category="equity")
        daily_prices("EQTY.MI", start, [100 + i * 0.1 for i in range(days)])
        account = self.client.post(
            "/api/accounts", json={"name": "Conto", "opening_balance": 50000}
        ).json()["id"]
        self.account = account
        target = self.client.post(
            "/api/target-models",
            json={
                "name": "Crescita",
                "categories": [
                    {"category_id": "equity", "weight_pct": 50, "tolerance_pp": 5},
                    {"category_id": "bonds", "weight_pct": 50, "tolerance_pp": 5},
                ],
            },
        )
        self.assertEqual(target.status_code, 200, target.text)
        self.target = target.json()["id"]
        self.followed = self._portfolio("Crescita reale")
        self.client.patch(
            f"/api/portfolios/{self.followed}", json={"target_model_id": self.target}
        )
        self._buy(self.followed, (start + timedelta(days=10)).isoformat(), 10)
        self._buy(self.followed, (today - timedelta(days=30)).isoformat(), 5)
        self.empty = self._portfolio("Appena aperto")

    def _portfolio(self, name: str) -> str:
        response = self.client.post(
            "/api/portfolios",
            json={"name": name, "kind": "real", "account_id": self.account},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    def _buy(self, portfolio: str, day: str, quantity: float) -> None:
        response = self.client.post(
            f"/api/portfolios/{portfolio}/transactions",
            json={
                "card_id": self.equity,
                "type": "buy",
                "trade_date": day,
                "quantity": quantity,
                "price": 100,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_cards_have_value_year_and_todo(self) -> None:
        response = self.client.get("/api/real-portfolios/overview")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        cards = {item["id"]: item for item in payload["portfolios"]}
        self.assertEqual(payload["account_count"], 1)
        self.assertEqual(payload["euro_account_count"], 1)

        followed = cards[self.followed]
        performance = self.client.get(
            f"/api/portfolios/{self.followed}/performance"
        ).json()
        self.assertAlmostEqual(
            followed["market_value"], performance["totals"]["market_value"]
        )
        self.assertAlmostEqual(
            followed["unrealized_pnl"], performance["totals"]["unrealized_pnl"]
        )
        self.assertEqual(followed["transaction_count"], 2)
        self.assertEqual(followed["last_transaction"]["type"], "buy")
        self.assertEqual(followed["target"]["kind"], "categories")
        self.assertEqual(followed["target"]["name"], "Crescita")
        self.assertGreater(followed["one_year"]["return_pct"], 0)
        self.assertIsNone(followed["one_year"]["since"])
        self.assertEqual(len(followed["one_year"]["spark"]), 52)
        # Tutto azionario contro un obiettivo 50/50: azionario sopra, obbligazioni sotto.
        out = [t for t in followed["todo"] if t["kind"] == "out_of_band"]
        self.assertEqual(
            {(t["label"], t["direction"]) for t in out},
            {("Azionario", "sopra"), ("Obbligazionario", "sotto")},
        )

        empty = cards[self.empty]
        self.assertEqual(empty["transaction_count"], 0)
        self.assertIsNone(empty["one_year"]["return_pct"])
        self.assertEqual([t["kind"] for t in empty["todo"]], ["no_target"])
        self.assertIsNotNone(payload["prices_as_of"])

    def test_export_of_every_portfolio_has_the_portfolio_column(self) -> None:
        self._buy(self.empty, date.today().isoformat(), 1)
        response = self.client.get("/api/real-portfolios/transactions/export")
        self.assertEqual(response.status_code, 200, response.text)
        rows = list(csv.reader(io.StringIO(response.text.lstrip("﻿"))))
        self.assertEqual(rows[0][:2], ["portafoglio", "data"])
        self.assertEqual(
            sorted(row[0] for row in rows[1:]),
            ["Appena aperto", "Crescita reale", "Crescita reale"],
        )

    def test_other_users_do_not_see_the_cards(self) -> None:
        response = self.client.post(
            "/api/users", json={"username": "ospite", "password": "password-ospite"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.client.post("/api/auth/logout")
        response = self.client.post(
            "/api/auth/login",
            json={"username": "ospite", "password": "password-ospite"},
        )
        self.assertEqual(response.status_code, 200)
        payload = self.client.get("/api/real-portfolios/overview").json()
        self.assertEqual(payload["portfolios"], [])
        self.assertEqual(payload["euro_account_count"], 0)

    def test_order_and_colors_follow_creation_not_last_change(self) -> None:
        # Il piu' vecchio resta primo anche se si modifica il piu' recente.
        self.client.patch(f"/api/portfolios/{self.empty}", json={"name": "Rinominato"})
        self.client.patch(f"/api/portfolios/{self.followed}", json={"description": "x"})
        cards = self.client.get("/api/real-portfolios/overview").json()["portfolios"]
        self.assertEqual(
            [(c["id"], c["color_index"]) for c in cards],
            [(self.followed, 0), (self.empty, 1)],
        )
        wealth = self.client.get("/api/wealth/overview").json()["portfolios"]
        self.assertEqual(
            [(p["portfolio_id"], p["color_index"]) for p in wealth],
            [(self.followed, 0), (self.empty, 1)],
        )
        listed = self.client.get("/api/portfolios", params={"kind": "real"}).json()
        self.assertEqual(
            [p["id"] for p in listed["results"]], [self.followed, self.empty]
        )
        # Una vista parziale (il conto, un gruppo) conserva il colore di ciascuno.
        group = self.client.post(
            "/api/portfolio-groups",
            json={"name": "Solo il secondo", "portfolio_ids": [self.empty]},
        )
        self.assertEqual(group.status_code, 200, group.text)
        members = self.client.get(
            f"/api/portfolio-groups/{group.json()['id']}/overview"
        ).json()["portfolios"]
        self.assertEqual([p["color_index"] for p in members], [1])

    def test_wealth_without_composition_keeps_the_numbers(self) -> None:
        # Conti e Gruppi chiedono il Patrimonio senza la composizione, la parte lenta.
        full = self.client.get("/api/wealth/overview").json()
        light = self.client.get(
            "/api/wealth/overview", params={"include_composition": "false"}
        ).json()
        self.assertIsNone(light["composition"])
        self.assertIsNotNone(full["composition"])
        for key in ("total_wealth", "portfolios_total_value", "accounts_total_balance"):
            self.assertEqual(light[key], full[key], key)
        self.assertEqual(light["portfolios"], full["portfolios"])
        self.assertEqual(light["totals"], full["totals"])
