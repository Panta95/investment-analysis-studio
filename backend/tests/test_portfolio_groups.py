from __future__ import annotations

import datetime as dt
import unittest

import _temp
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_holding_snapshot, insert_instrument_card
from app.db.portfolios import delete_portfolio
from app.db.users import insert_user
from app.schemas.accounts import AccountCreateRequest
from app.schemas.portfolio import PortfolioCreateRequest
from app.schemas.portfolio_group import PortfolioGroupCreate, PortfolioGroupUpdate
from app.schemas.transactions import TransactionCreateRequest
from app.services.accounts import AccountService
from app.services.errors import NotFoundError
from app.services.portfolio_groups import PortfolioGroupError, PortfolioGroupService
from app.services.portfolios import PortfolioService
from app.services.real_portfolios import RealPortfolioService


class PortfolioGroupTestCase(_temp.IsolatedDataTestCase):
    temp_name = "groups"

    def setUp(self) -> None:
        super().setUp()
        self.user_id = str(
            insert_user(username="tester", password_hash="x", role="admin")["id"]
        )
        self.accounts = AccountService()
        self.portfolios = PortfolioService()
        self.transactions = RealPortfolioService()
        self.groups = PortfolioGroupService()

    # -- fixture ------------------------------------------------------

    def _account(self, name: str, opening: float) -> str:
        return self.accounts.create(
            self.user_id, AccountCreateRequest(name=name, opening_balance=opening)
        ).id

    def _real_portfolio(self, name: str, account_id: str | None = None) -> str:
        return self.portfolios.create(
            self.user_id,
            PortfolioCreateRequest(name=name, kind="real", account_id=account_id),
        ).id

    def _etf(self, isin: str, name: str, holdings: list[dict[str, object]]) -> str:
        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": isin,
                    "primary_identifier_type": "isin",
                    "instrument_type": "etf",
                    "isin": isin,
                    "name": name,
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        insert_holding_snapshot(
            card_id,
            {"source_type": "manual_csv", "status": "ok"},
            holdings,
            set_as_selected=True,
        )
        return card_id

    def _buy(
        self, portfolio_id: str, card_id: str, day: int, qty: float, price: float
    ) -> None:
        self.transactions.create_transaction(
            self.user_id,
            portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=dt.date(2026, 1, day),
                quantity=qty,
                price=price,
            ),
        )

    def _price(self, isin: str, price: float, day: str = "2026-01-20") -> None:
        upsert_prices(
            "morningstar",
            isin,
            [{"trade_date": day, "close": price, "fetched_at": "2026-01-21T00:00:00Z"}],
        )


class GroupCrudTests(PortfolioGroupTestCase):
    def test_create_list_get_update_delete(self) -> None:
        a = self._real_portfolio("Broker A")
        b = self._real_portfolio("Broker B")

        created = self.groups.create(
            self.user_id, PortfolioGroupCreate(name="Core", portfolio_ids=[a])
        )
        self.assertEqual(created.name, "Core")
        self.assertEqual(created.member_ids, [a])

        listed = self.groups.list(self.user_id)
        self.assertEqual(listed.total, 1)
        self.assertEqual(listed.results[0].member_count, 1)

        updated = self.groups.update(
            self.user_id,
            created.id,
            PortfolioGroupUpdate(name="Nucleo", portfolio_ids=[a, b]),
        )
        self.assertEqual(updated.name, "Nucleo")
        self.assertEqual(set(updated.member_ids), {a, b})

        self.groups.delete(self.user_id, created.id)
        with self.assertRaises(NotFoundError):
            self.groups.get(self.user_id, created.id)

    def test_only_real_portfolios_can_be_members(self) -> None:
        model = self.portfolios.create(
            self.user_id, PortfolioCreateRequest(name="Modello", kind="portfolio")
        ).id
        with self.assertRaises(PortfolioGroupError):
            self.groups.create(
                self.user_id, PortfolioGroupCreate(name="Misto", portfolio_ids=[model])
            )

    def test_deleting_a_portfolio_removes_it_from_the_group(self) -> None:
        a = self._real_portfolio("Broker A")
        b = self._real_portfolio("Broker B")
        group = self.groups.create(
            self.user_id, PortfolioGroupCreate(name="Due", portfolio_ids=[a, b])
        )

        delete_portfolio(a, user_id=self.user_id)

        # Il CASCADE toglie la membership: resta solo b.
        self.assertEqual(self.groups.get(self.user_id, group.id).member_ids, [b])


class GroupAggregationTests(PortfolioGroupTestCase):
    def test_group_combines_value_and_cash_of_its_members(self) -> None:
        acc_a = self._account("Conto A", opening=1000.0)
        acc_b = self._account("Conto B", opening=500.0)
        self._account("Conto fuori gruppo", opening=9999.0)  # non collegato ai membri

        world = self._etf(
            "IE00B4L5Y983",
            "World",
            [
                {
                    "name": "Apple",
                    "isin": "US0378331005",
                    "sector": "Technology",
                    "weight_pct": 5.0,
                },
            ],
        )
        emerging = self._etf(
            "IE00BKM4GZ66",
            "EM",
            [
                {
                    "name": "Apple",
                    "isin": "US0378331005",
                    "sector": "Technology",
                    "weight_pct": 1.0,
                },
                {
                    "name": "TSMC",
                    "isin": "TW0002330008",
                    "sector": "Technology",
                    "weight_pct": 13.0,
                },
            ],
        )
        self._price("IE00B4L5Y983", 100.0)
        self._price("IE00BKM4GZ66", 50.0)

        pa = self._real_portfolio("Broker A", account_id=acc_a)
        pb = self._real_portfolio("Broker B", account_id=acc_b)
        self._buy(pa, world, day=10, qty=10, price=90.0)  # market value 10*100 = 1000
        self._buy(pb, emerging, day=10, qty=10, price=45.0)  # market value 10*50 = 500

        group = self.groups.create(
            self.user_id, PortfolioGroupCreate(name="Insieme", portfolio_ids=[pa, pb])
        )
        overview = self.groups.overview(self.user_id, group.id)

        # Investimenti = 1000 + 500. La liquidità è quella dei SOLI conti dei membri,
        # gia' al netto degli acquisti che li hanno addebitati: (1000-900) + (500-450)
        # = 150; il conto fuori gruppo da 9999 non entra.
        self.assertAlmostEqual(overview.portfolios_total_value, 1500.0, places=2)
        self.assertAlmostEqual(overview.accounts_total_balance, 150.0, places=2)
        self.assertAlmostEqual(overview.total_wealth, 1650.0, places=2)

        # Composizione fusa: Apple è nei due ETF dei due broker → overlap.
        assert overview.composition is not None
        apple = next(
            o for o in overview.composition.overlaps if o.isin == "US0378331005"
        )
        self.assertEqual(len(apple.contributions), 2)

    def test_single_member_group_matches_that_portfolio(self) -> None:
        acc = self._account("Conto", opening=0.0)
        card = self._etf(
            "IE00B4L5Y983",
            "World",
            [
                {"name": "Apple", "isin": "US0378331005", "weight_pct": 100.0},
            ],
        )
        self._price("IE00B4L5Y983", 100.0)
        portfolio = self._real_portfolio("Solo", account_id=acc)
        self._buy(portfolio, card, day=10, qty=10, price=90.0)

        group = self.groups.create(
            self.user_id, PortfolioGroupCreate(name="Uno", portfolio_ids=[portfolio])
        )
        overview = self.groups.overview(self.user_id, group.id)
        performance = self.transactions.performance(self.user_id, portfolio)

        self.assertAlmostEqual(
            overview.portfolios_total_value,
            performance.totals.market_value or 0,
            places=2,
        )

    def test_group_history_sums_the_member_curves(self) -> None:
        # Senza conto collegato: la curva e' solo investimenti, cosi' si isola la
        # somma delle curve dei membri dalla liquidita'.
        world = self._etf(
            "IE00B4L5Y983",
            "World",
            [
                {"name": "Apple", "isin": "US0378331005", "weight_pct": 100.0},
            ],
        )
        emerging = self._etf(
            "IE00BKM4GZ66",
            "EM",
            [
                {"name": "TSMC", "isin": "TW0002330008", "weight_pct": 100.0},
            ],
        )
        for isin, price in [("IE00B4L5Y983", 100.0), ("IE00BKM4GZ66", 50.0)]:
            self._price(isin, price, day="2026-01-10")
            self._price(isin, price, day="2026-01-20")

        pa = self._real_portfolio("A")
        pb = self._real_portfolio("B")
        self._buy(pa, world, day=10, qty=10, price=100.0)  # 1000
        self._buy(pb, emerging, day=10, qty=10, price=50.0)  # 500

        group = self.groups.create(
            self.user_id, PortfolioGroupCreate(name="Storia", portfolio_ids=[pa, pb])
        )
        history = self.groups.history(
            self.user_id, group.id, end_date=dt.date(2026, 1, 20)
        )
        last = history.points[-1]
        # Investimenti dei due il 20 gennaio: 1000 + 500 = 1500.
        self.assertAlmostEqual(last.value_eur, 1500.0, places=2)


if __name__ == "__main__":
    unittest.main()
