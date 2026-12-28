"""Le due panoramiche condividono gli investimenti, mai i flussi del conto."""

from unittest.mock import patch

from _api_support import ApiTestCase
from app.db.accounts import insert_account
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.db.portfolio_groups import insert_group
from app.db.users import insert_user
from app.services.fx import fx_symbol


class WealthModeApiTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.setup_and_login()
        self.account = self.post("/accounts", {"name": "Broker", "opening_balance": 0})
        self.portfolio = self.post(
            "/portfolios",
            {"name": "Investimenti", "kind": "real", "account_id": self.account["id"]},
        )
        self.group = self.post(
            "/portfolio-groups",
            {"name": "Gruppo", "portfolio_ids": [self.portfolio["id"]]},
        )
        self.card = insert_instrument_card(
            {
                "primary_identifier": "IE00B4L5Y983",
                "primary_identifier_type": "isin",
                "instrument_type": "etf",
                "isin": "IE00B4L5Y983",
                "name": "Strumento",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        upsert_prices(
            "morningstar",
            "IE00B4L5Y983",
            [
                {
                    "trade_date": day,
                    "close": price,
                    "adj_close": price,
                    "fetched_at": "2026-01-31T00:00:00Z",
                }
                for day, price in [
                    ("2026-01-05", 100),
                    ("2026-01-20", 120),
                    ("2026-01-31", 120),
                ]
            ],
        )
        self.trade("buy", "2026-01-05", quantity=10, price=100)
        self.scopes = [
            "/wealth",
            f"/portfolio-groups/{self.group['id']}",
            f"/accounts/{self.account['id']}",
        ]

    def trade(self, kind, day, **kwargs):
        return self.post(
            f"/portfolios/{self.portfolio['id']}/transactions",
            {"card_id": self.card["id"], "type": kind, "trade_date": day, **kwargs},
        )

    def history(self, scope, include):
        return self.get(f"{scope}/history", include_accounts=include, end="2026-01-31")

    def test_unfunded_purchase_and_compatible_defaults_in_all_scopes(self):
        before = self.get(f"/accounts/{self.account['id']}/movements")
        for scope in self.scopes:
            with self.subTest(scope=scope):
                full = self.get(f"{scope}/overview")
                investments = self.get(f"{scope}/overview", include_accounts=False)
                self.assertEqual(full["accounts_total_balance"], -1000)
                self.assertEqual(full["total_wealth"], 200)
                self.assertTrue(full["includes_accounts"])
                self.assertEqual(investments["total_wealth"], 1200)
                self.assertEqual(investments["accounts_total_balance"], 0)
                self.assertEqual(investments["accounts"], [])
                self.assertFalse(investments["includes_accounts"])
                self.assertEqual(investments["totals"]["total_pnl"], 200)
                self.assertEqual(full["totals"], investments["totals"])
                self.assertEqual(full["xirr_pct"], investments["xirr_pct"])
                hist = self.history(scope, False)
                last = hist["points"][-1]
                self.assertEqual(last["value_eur"], 1200)
                self.assertEqual(last["net_invested_eur"], 1000)
                self.assertEqual(last["dividends_eur"], 0)
                self.assertFalse(hist["includes_accounts"])
                full_hist = self.history(scope, True)
                self.assertEqual(full_hist["points"][-1]["value_eur"], 200)
                self.assertEqual(hist["twr_pct"], full_hist["twr_pct"])
                self.assertEqual(
                    hist["max_drawdown_pct"], full_hist["max_drawdown_pct"]
                )
        self.assertEqual(before, self.get(f"/accounts/{self.account['id']}/movements"))

    def test_sales_fees_taxes_and_dividends_ignore_manual_movements(self):
        self.trade("sell", "2026-01-20", quantity=2, price=120, fees=2, tax=3)
        self.trade("dividend", "2026-01-20", amount=10, tax=2)
        before = self.history("/wealth", False)
        point = before["points"][-1]
        self.assertEqual(point["value_eur"], 960)
        self.assertEqual(point["net_invested_eur"], 765)
        self.assertEqual(point["dividends_eur"], 8)
        self.assertEqual(
            point["value_eur"] - point["net_invested_eur"] + point["dividends_eur"], 203
        )
        full_before = self.history("/wealth", True)["points"][-1]["value_eur"]
        self.post(
            f"/accounts/{self.account['id']}/movements",
            {"movement_date": "2026-01-20", "amount": 500, "description": "Versamento"},
        )
        self.assertEqual(before, self.history("/wealth", False))
        self.assertEqual(
            full_before + 500, self.history("/wealth", True)["points"][-1]["value_eur"]
        )

    def test_excluded_accounts_are_not_valued_or_reconstructed(self):
        # Un conto in valuta senza cambi non deve produrre avvisi o calcoli
        # nella vista investimenti, nemmeno nell'overview.
        self.post(
            "/accounts",
            {"name": "Conto estero", "currency": "USD", "opening_balance": 500},
        )
        with (
            patch(
                "app.services.real_portfolios.AccountService.list",
                side_effect=AssertionError("cash lookup"),
            ),
            patch(
                "app.services.real_portfolios.AccountService.get",
                side_effect=AssertionError("cash valuation"),
            ),
            patch(
                "app.services.portfolio_history.PortfolioHistoryService._accounts_curve",
                side_effect=AssertionError("cash history"),
            ),
        ):
            for scope in self.scopes:
                self.get(f"{scope}/overview", include_accounts=False)
                history = self.history(scope, False)
                self.assertFalse(
                    any(
                        "Conto estero" in warning or "saldo storico" in warning
                        for warning in history["warnings"]
                    )
                )

    def test_foreign_cash_and_benchmark_do_not_change_investment_results(self):
        upsert_prices(
            "yahoo",
            fx_symbol("USD"),
            [
                {
                    "trade_date": day,
                    "close": rate,
                    "adj_close": rate,
                    "fetched_at": "2026-01-31T00:00:00Z",
                }
                for day, rate in [("2026-01-05", 0.8), ("2026-01-31", 0.9)]
            ],
        )
        self.post(
            "/accounts", {"name": "Dollari", "currency": "USD", "opening_balance": 500}
        )
        self.assertEqual(self.history("/wealth", True)["points"][-1]["value_eur"], 650)
        self.assertEqual(
            self.history("/wealth", False)["points"][-1]["value_eur"], 1200
        )
        default = self.get("/wealth/history", end="2026-01-31")
        self.assertEqual(default, self.history("/wealth", True))
        params = {"end": "2026-01-31", "benchmark_card_id": self.card["id"]}
        full = self.get("/wealth/history", include_accounts=True, **params)
        investments = self.get("/wealth/history", include_accounts=False, **params)
        self.assertIsNotNone(investments["benchmark"])
        self.assertEqual(full["benchmark"], investments["benchmark"])
        self.assertEqual(full["volatility_pct"], investments["volatility_pct"])

    def test_shared_account_empty_scopes_and_missing_prices(self):
        second = self.post(
            "/portfolios",
            {"name": "Altro", "kind": "real", "account_id": self.account["id"]},
        )
        group = self.post(
            "/portfolio-groups",
            {
                "name": "Condiviso",
                "portfolio_ids": [self.portfolio["id"], second["id"]],
            },
        )
        full = self.get(f"/portfolio-groups/{group['id']}/overview")
        self.assertEqual(len(full["accounts"]), 1)
        self.assertEqual(full["total_wealth"], 200)
        empty_group = self.post(
            "/portfolio-groups", {"name": "Vuoto", "portfolio_ids": []}
        )
        empty_account = self.post(
            "/accounts", {"name": "Solo cassa", "opening_balance": 500}
        )
        for scope in [
            f"/portfolio-groups/{empty_group['id']}",
            f"/accounts/{empty_account['id']}",
        ]:
            self.assertEqual(
                self.get(f"{scope}/overview", include_accounts=False)["total_wealth"], 0
            )
            self.assertEqual(self.history(scope, False)["points"], [])
        missing = insert_instrument_card(
            {
                "primary_identifier": "IE00B5BMR087",
                "primary_identifier_type": "isin",
                "instrument_type": "etf",
                "isin": "IE00B5BMR087",
                "name": "Senza prezzi",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        self.post(
            f"/portfolios/{second['id']}/transactions",
            {
                "card_id": missing["id"],
                "type": "buy",
                "trade_date": "2026-01-05",
                "quantity": 1,
                "price": 100,
            },
        )
        history = self.history("/wealth", False)
        self.assertFalse(history["value_complete"])
        self.assertIsNone(history["twr_pct"])
        self.assertTrue(history["warnings"])

    def test_mode_does_not_bypass_account_or_group_permissions(self):
        user = insert_user(username="other", password_hash="x", role="member")
        account = insert_account(
            str(user["id"]), {"name": "Other account", "opening_balance": 999}
        )
        group = insert_group(str(user["id"]), "Other group", None)
        for include in [False, True]:
            for scope in [f"/accounts/{account['id']}", f"/portfolio-groups/{group}"]:
                for endpoint in ["overview", "history"]:
                    response = self.client.get(
                        f"/api{scope}/{endpoint}", params={"include_accounts": include}
                    )
                    self.assertEqual(response.status_code, 404, response.text)
