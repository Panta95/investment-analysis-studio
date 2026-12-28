"""The overview reconciles with investment cash flows and historical valuations."""

from datetime import UTC, date, datetime

from _api_support import ApiTestCase
from app.db.cache import upsert_current_quote, upsert_prices
from app.db.instrument_cards import insert_instrument_card


class WealthReconciliationTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.account = self.post(
            "/accounts", {"name": "Intermediario", "opening_balance": 20000}
        )
        self.portfolio = self.post(
            "/portfolios",
            {"name": "Reale", "kind": "real", "account_id": self.account["id"]},
        )
        self.group = self.post(
            "/portfolio-groups",
            {"name": "Gruppo", "portfolio_ids": [self.portfolio["id"]]},
        )
        self.scopes = [
            "/wealth",
            f"/accounts/{self.account['id']}",
            f"/portfolio-groups/{self.group['id']}",
        ]

    def card(self, kind="etf", currency="EUR", mode=None):
        return insert_instrument_card(
            {
                "primary_identifier": "IE00B4L5Y983"
                if kind == "etf"
                else "IT0005611741",
                "primary_identifier_type": "isin",
                "instrument_type": kind,
                "isin": "IE00B4L5Y983" if kind == "etf" else "IT0005611741",
                "name": "Strumento di prova",
                "currency": currency,
                "quotation_mode": mode,
                "yahoo_symbol": "AUDIT.MI" if kind == "etf" else None,
                "morningstar_item_range": 0,
                "status": "active",
            }
        )

    def prices(self, card, price=120, day="2026-01-31"):
        upsert_prices(
            "morningstar" if card["instrument_type"] == "etf" else "borsaitaliana",
            card["isin"],
            [
                {
                    "trade_date": date,
                    "close": value,
                    "adj_close": value,
                    "fetched_at": "2026-01-31T00:00:00Z",
                }
                for date, value in [("2026-01-05", 100), (day, price)]
            ],
        )

    def trade(self, card, kind="buy", day="2026-01-05", portfolio=None, **fields):
        return self.post(
            f"/portfolios/{(portfolio or self.portfolio)['id']}/transactions",
            {
                "card_id": card["id"],
                "type": kind,
                "trade_date": day,
                **fields,
            },
        )

    def assert_reconciled(self, expected_gain, *, expected_value=None):
        for scope in self.scopes:
            for include in [False, True]:
                with self.subTest(scope=scope, include_accounts=include):
                    overview = self.get(scope + "/overview", include_accounts=include)
                    history = self.get(scope + "/history", include_accounts=False)
                    last = history["points"][-1]
                    gain = round(
                        last["value_eur"]
                        - last["net_invested_eur"]
                        + last["dividends_eur"],
                        2,
                    )
                    self.assertEqual(gain, expected_gain)
                    self.assertEqual(overview["totals"]["total_pnl"], gain)
                    self.assertEqual(
                        overview["portfolios_total_value"], last["value_eur"]
                    )
                    if expected_value is not None:
                        self.assertEqual(last["value_eur"], expected_value)
                    self.assertEqual(
                        overview["total_wealth"],
                        round(
                            overview["accounts_total_balance"] + last["value_eur"], 2
                        ),
                    )

    def test_bond_accrued_interest_and_sale_taxes(self):
        card = self.card(kind="bond")
        self.prices(card, 102)
        self.trade(card, quantity=1000, price=100, accrued_interest=20)
        self.trade(
            card,
            "sell",
            "2026-01-20",
            quantity=200,
            price=102,
            fees=2,
            tax=3,
            accrued_interest=5,
        )
        self.trade(card, "dividend", "2026-01-25", amount=25, tax=5)
        # Remaining value 816; net invested 816; net coupon 20.
        self.assert_reconciled(20, expected_value=816)
        overview = self.get("/wealth/overview", include_accounts=False)
        self.assertEqual(overview["totals"]["accrued_interest"], 15)
        self.assertEqual(overview["totals"]["realized_pnl"], -1)

    def test_fully_closed_bond_preserves_net_result(self):
        card = self.card(kind="bond")
        self.prices(card, 102)
        self.trade(card, quantity=1000, price=100, accrued_interest=20)
        self.trade(
            card,
            "sell",
            "2026-01-20",
            quantity=1000,
            price=102,
            fees=2,
            tax=3,
            accrued_interest=5,
        )
        self.trade(card, "dividend", "2026-01-25", amount=25, tax=5)
        self.assert_reconciled(20, expected_value=0)

    def test_dirty_bond_does_not_count_accrued_twice(self):
        card = self.card(kind="bond", mode="dirty")
        self.prices(card, 102)
        self.trade(card, quantity=1000, price=100, accrued_interest=20)
        self.trade(
            card,
            "sell",
            "2026-01-20",
            quantity=200,
            price=102,
            fees=2,
            tax=3,
            accrued_interest=5,
        )
        self.assert_reconciled(15, expected_value=816)

    def test_partial_valuation_does_not_publish_a_misleading_irr(self):
        priced = self.card()
        missing = self.card(kind="bond")
        self.prices(priced)
        self.trade(priced, quantity=10, price=100)
        self.trade(missing, quantity=1000, price=100)
        for scope in self.scopes:
            overview = self.get(scope + "/overview", include_accounts=False)
            self.assertIsNone(overview["totals"]["total_pnl"])
            self.assertIsNone(overview["xirr_pct"])
            self.assertTrue(overview["warnings"])

    def test_multiple_portfolios_sum_once_with_shared_account(self):
        card = self.card()
        self.prices(card)
        self.trade(card, quantity=10, price=100)
        second = self.post(
            "/portfolios",
            {"name": "Secondo", "kind": "real", "account_id": self.account["id"]},
        )
        self.trade(card, portfolio=second, quantity=5, price=100)
        self.scopes = ["/wealth", f"/accounts/{self.account['id']}"]
        self.assert_reconciled(300, expected_value=1800)

    def test_same_day_current_quote_values_every_view_alike(self):
        card = self.card()
        self.prices(card)
        self.trade(card, quantity=10, price=100)
        now = datetime.now(UTC).isoformat()
        upsert_current_quote(
            "yahoo",
            "AUDIT.MI",
            {"price": 150, "currency": "EUR", "quoted_at": now, "fetched_at": now},
        )
        self.assert_reconciled(500, expected_value=1500)

    def test_last_close_before_the_purchase_still_values_the_position(self):
        # An illiquid bond whose last close predates the purchase: the page used
        # to value it while Patrimonio and the curve dropped it.
        card = self.card(kind="bond")
        upsert_prices(
            "borsaitaliana",
            card["isin"],
            [
                {
                    "trade_date": "2025-12-01",
                    "close": 102,
                    "adj_close": 102,
                    "fetched_at": "2025-12-01T20:00:00Z",
                }
            ],
        )
        self.trade(card, quantity=1000, price=100)
        detail = self.get(f"/portfolios/{self.portfolio['id']}/performance")
        self.assertEqual(detail["totals"]["market_value"], 1020)
        self.assert_reconciled(20, expected_value=1020)

    def test_older_primary_source_does_not_override_the_curve_source(self):
        card = self.card()
        upsert_prices(
            "morningstar",
            card["isin"],
            [
                {
                    "trade_date": "2025-01-01",
                    "close": 200,
                    "fetched_at": "2025-01-01T20:00:00Z",
                }
            ],
        )
        upsert_prices(
            "yahoo",
            "AUDIT.MI",
            [
                {
                    "trade_date": "2026-01-05",
                    "close": 120,
                    "adj_close": 120,
                    "fetched_at": "2026-01-05T20:00:00Z",
                }
            ],
        )
        self.trade(card, quantity=10, price=100)
        self.assert_reconciled(200, expected_value=1200)

    def test_tax_on_a_purchase_is_a_cost(self):
        card = self.card()
        self.prices(card, 100)
        buy = self.trade(card, quantity=10, price=100, fees=5, tax=2)
        self.assertEqual(buy["amount_eur"], -1007)
        performance = self.get(f"/portfolios/{self.portfolio['id']}/performance")
        self.assertEqual(performance["positions"][0]["cost_basis"], 1007)
        self.assertEqual(performance["totals"]["unrealized_pnl"], -7)
        balance = self.get(f"/accounts/{self.account['id']}")["balance"]
        self.assertEqual(balance, 20000 - 1007)
        self.assert_reconciled(-7, expected_value=1000)

    def test_portfolios_debit_only_euro_accounts(self):
        # Trades post amount_eur: on a USD account the balance would mix currencies.
        usd = self.post(
            "/accounts", {"name": "Conto USD", "currency": "USD", "opening_balance": 0}
        )
        response = self.client.post(
            "/api/portfolios",
            json={"name": "Dollari", "kind": "real", "account_id": usd["id"]},
        )
        self.assertEqual(response.status_code, 400, response.text)
        response = self.client.patch(
            f"/api/accounts/{self.account['id']}", json={"currency": "USD"}
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self.get(f"/accounts/{self.account['id']}")["currency"], "EUR")

    def test_pending_tax_is_deducted_as_on_the_portfolio_page(self):
        yesterday = date.fromordinal(date.today().toordinal() - 1).isoformat()
        # Sold long enough ago to be settled (T+2), not so long that the tax due
        # at the end of the following month is already paid.
        sold = date.fromordinal(date.today().toordinal() - 7).isoformat()
        card = self.card()
        # Redditi diversi: l'imposta si paga a fine mese successivo.
        response = self.client.put(
            f"/api/cards/{card['id']}/tax-profile",
            json={
                "kind": "diverse",
                "mode": "fixed",
                "periods": [{"start": "1900-01-01", "rate": 26}],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.prices(card, 150, day=yesterday)
        self.trade(card, quantity=20, price=100)
        self.trade(card, "sell", sold, quantity=10, price=150)
        wallet = self.post(
            "/tax-wallets",
            {
                "name": "Fiscale",
                "portfolio_ids": [self.portfolio["id"]],
                "confirmed_zero": True,
            },
        )
        values = {
            "account_id": self.account["id"],
            "from_origin": True,
            "confirmed_zero": True,
        }
        preview = self.post(f"/tax-wallets/{wallet['id']}/activation-preview", values)
        self.post(
            f"/tax-wallets/{wallet['id']}/activate",
            {**values, "source_fingerprint": preview["source_fingerprint"]},
        )
        detail = self.get(f"/portfolios/{self.portfolio['id']}/performance")["totals"]
        self.assertEqual(detail["taxes_pending"], 130)
        self.assertEqual(
            (detail["total_pnl"], detail["unrealized_pnl"], detail["realized_pnl"]),
            (870, 500, 370),
        )
        for scope in self.scopes:
            with self.subTest(scope=scope):
                totals = self.get(scope + "/overview", include_accounts=False)["totals"]
                self.assertEqual(totals["taxes_pending"], 130)
                self.assertEqual(totals["total_pnl"], detail["total_pnl"])
                self.assertEqual(
                    totals["total_pnl"],
                    totals["unrealized_pnl"] + totals["realized_pnl"],
                )
                # The curve is cash based: the tax is not paid yet.
                last = self.get(scope + "/history", include_accounts=False)["points"][
                    -1
                ]
                gain = last["value_eur"] - last["net_invested_eur"]
                self.assertEqual(round(gain - totals["taxes_pending"], 2), 870)

    def test_foreign_investments_use_the_same_historical_exchange_rate(self):
        card = self.card(currency="USD")
        self.prices(card)
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": day,
                    "close": rate,
                    "adj_close": rate,
                    "fetched_at": "2026-01-31T20:00:00Z",
                }
                for day, rate in [("2026-01-05", 0.8), ("2026-01-31", 0.9)]
            ],
        )
        self.trade(card, quantity=10, price=100, fx_rate=0.8)
        self.assert_reconciled(280, expected_value=1080)

    def test_history_composition_and_portfolio_share_one_valuation(self):
        card = self.card()
        self.prices(card)
        self.trade(card, quantity=10, price=100)
        now = datetime.now(UTC).isoformat()
        upsert_current_quote(
            "yahoo",
            "AUDIT.MI",
            {"price": 150, "currency": "EUR", "quoted_at": now, "fetched_at": now},
        )
        detail = self.get(f"/portfolios/{self.portfolio['id']}/performance")
        self.assertEqual(detail["totals"]["market_value"], 1500)
        self.assertTrue(detail["positions"][0]["price_is_live"])
        for scope in self.scopes:
            overview = self.get(scope + "/overview", include_accounts=False)
            expected_irr = round(
                ((1500 / 1000) ** (365.25 / (date.today() - date(2026, 1, 5)).days) - 1)
                * 100,
                2,
            )
            self.assertEqual(overview["xirr_pct"], expected_irr)
            self.assertEqual(overview["xirr_pct"], detail["xirr_pct"])
            self.assertEqual(overview["composition"]["total_market_value"], 1500)
            self.assertEqual(overview["portfolios"][0]["market_value"], 1500)
            historical = self.get(scope + "/history", include_accounts=False)
            self.assertEqual(historical["points"][-1]["value_eur"], 1500)

    def test_small_positions_round_after_summing_as_in_the_curve(self):
        etf, bond = self.card(), self.card(kind="bond")
        for card, quantity in [(etf, 1), (bond, 100)]:
            self.prices(card, 1.235)
            self.trade(card, quantity=quantity, price=1.235)
        self.assert_reconciled(-0.01, expected_value=2.47)
