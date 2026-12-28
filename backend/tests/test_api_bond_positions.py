"""Rendimento di un'obbligazione in portafoglio e vendita simulata, via HTTP."""

from datetime import date

from _api_support import ApiTestCase
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.services.accrued import settlement_date
from app.services.bond_math import issue_discount

#: La OAT 2,4% 2028 come la dà simpletoolsforinvestors.
OAT = {
    "primary_identifier": "FR001400XLW2",
    "primary_identifier_type": "isin",
    "instrument_type": "bond",
    "isin": "FR001400XLW2",
    "name": "OAT 2,4% 2028",
    "currency": "EUR",
    "morningstar_item_range": 0,
    "quotation_mode": "clean",
    "status": "active",
    "issuer_type": "government",
    "coupon_rate": 2.4,
    "coupon_frequency": "annual",
    "maturity_date": "2028-09-24",
    "issue_date": "2025-02-25",
    "issue_price": 99.41,
    "redemption_price": 100,
    "day_count_convention": "ACT/ACT",
}


class _BondInPortfolio(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.card_id = insert_instrument_card(OAT)["id"]
        account = self.client.post(
            "/api/accounts", json={"name": "Conto", "opening_balance": 20000}
        ).json()["id"]
        self.portfolio = self.client.post(
            "/api/portfolios",
            json={"name": "Reale", "kind": "real", "account_id": account},
        ).json()["id"]
        bought = self.client.post(
            f"/api/portfolios/{self.portfolio}/transactions",
            json={
                "card_id": self.card_id,
                "type": "buy",
                "trade_date": "2026-10-27",
                "quantity": 10000,
                "price": 97.64,
                "accrued_interest": 23.01,
                "fees": 0,
            },
        )
        self.assertEqual(bought.status_code, 200, bought.text)
        upsert_prices(
            "borsaitaliana",
            "FR001400XLW2",
            [
                {
                    "trade_date": "2026-10-27",
                    "close": 97.64,
                    "adj_close": 97.64,
                    "fetched_at": "2026-10-27T18:00:00Z",
                }
            ],
        )
        self.base = f"/api/portfolios/{self.portfolio}/bonds/{self.card_id}"

    def sale(self, **values):
        body = {"quantity": 10000, "price": 98.5, "trade_date": "2027-10-27"}
        return self.client.post(f"{self.base}/sale-preview", json={**body, **values})


class BondPositionApiTests(_BondInPortfolio):
    def test_the_yield_of_the_purchase_is_the_published_one(self):
        response = self.client.get(self.base)
        self.assertEqual(response.status_code, 200, response.text)
        analysis = response.json()
        purchase = analysis["purchases"][0]
        self.assertEqual(purchase["yields"]["settlement_date"], "2026-10-29")
        self.assertAlmostEqual(purchase["yields"]["gross"] * 100, 3.70, delta=0.011)
        self.assertAlmostEqual(purchase["yields"]["net"] * 100, 3.24, delta=0.011)
        self.assertAlmostEqual(analysis["position_net_yield"] * 100, 3.24, delta=0.011)
        self.assertEqual(analysis["tax_rate"], 12.5)
        self.assertEqual(analysis["warnings"], [])

    def test_a_sale_above_cost_is_a_gain_net_of_the_issue_discount(self):
        preview = self.sale().json()
        held = issue_discount(OAT, settlement_date(date(2027, 10, 27))) - (
            issue_discount(OAT, date(2026, 10, 29))
        )
        self.assertAlmostEqual(preview["issue_discount"], held * 100, places=6)
        self.assertAlmostEqual(preview["cost_basis"], 9764, places=2)
        self.assertAlmostEqual(
            preview["fiscal_result"], 9850 - 9764 - held * 100, places=6
        )
        self.assertAlmostEqual(preview["gain_tax"], preview["fiscal_result"] * 0.125)
        self.assertEqual(preview["loss_carried"], 0)
        self.assertAlmostEqual(preview["break_even_price"], 97.64 + held, places=6)
        # Senza zainetto nessuna simulazione fiscale completa.
        self.assertIsNone(preview["wallet"])
        hold = preview["hold"]
        self.assertEqual(hold["maturity_date"], "2028-09-24")
        self.assertEqual(hold["coupons"], 1)
        self.assertAlmostEqual(hold["coupons_net"], 240 * 0.875)

    def test_a_sale_below_cost_is_a_loss_weighted_for_government_bonds(self):
        preview = self.sale(price=96).json()
        self.assertLess(preview["fiscal_result"], 0)
        self.assertEqual(preview["gain_tax"], 0)
        self.assertAlmostEqual(
            preview["loss_carried"], -preview["fiscal_result"] * 0.4808, places=4
        )

    def test_selling_more_than_held_or_after_maturity_is_refused(self):
        self.assertEqual(self.sale(quantity=20000).status_code, 400)
        self.assertEqual(self.sale(trade_date="2028-09-24").status_code, 400)

    def test_not_a_bond_in_the_portfolio(self):
        other = insert_instrument_card(
            {**OAT, "primary_identifier": "IT0005657330", "isin": "IT0005657330"}
        )["id"]
        response = self.client.get(f"/api/portfolios/{self.portfolio}/bonds/{other}")
        self.assertEqual(response.status_code, 400)


class BondSaleWithWalletTests(_BondInPortfolio):
    """Con uno zainetto la vendita passa anche dalla simulazione fiscale vera.

    Il suo fiscal_result somma redditi diversi e di capitale: la plus/minus del
    calcolatore è quel numero meno lo scarto di emissione.
    """

    def setUp(self):
        super().setUp()
        created = self.client.post(
            "/api/tax-wallets",
            json={
                "name": "Banca",
                "portfolio_ids": [self.portfolio],
                "confirmed_zero": True,
            },
        )
        self.assertEqual(created.status_code, 200, created.text)

    def test_the_wallet_agrees_on_the_loss_and_its_weight(self):
        preview = self.sale(price=96).json()
        totals = preview["wallet"]["totals"]
        self.assertAlmostEqual(
            totals["fiscal_result"] - totals["capital_income"],
            preview["fiscal_result"],
            delta=0.01,
        )
        self.assertAlmostEqual(
            totals["capital_income"], preview["issue_discount"], delta=0.01
        )
        self.assertAlmostEqual(totals["generated"], preview["loss_carried"], delta=0.01)
        self.assertEqual(totals["tax"], round(preview["issue_discount"] * 0.125, 2))

    def test_the_wallet_agrees_on_the_gain(self):
        preview = self.sale().json()
        totals = preview["wallet"]["totals"]
        self.assertAlmostEqual(
            totals["fiscal_result"] - totals["capital_income"],
            preview["fiscal_result"],
            delta=0.01,
        )
        self.assertAlmostEqual(
            totals["tax"],
            preview["gain_tax"] + preview["issue_discount_tax"],
            delta=0.02,
        )
