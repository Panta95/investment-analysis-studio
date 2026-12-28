from __future__ import annotations

import datetime as dt
import unittest

import _temp
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.db.users import insert_user
from app.schemas.accounts import AccountCreateRequest
from app.schemas.portfolio import PortfolioCreateRequest
from app.schemas.transactions import TransactionCreateRequest
from app.services.accounts import AccountService
from app.services.portfolios import PortfolioService
from app.services.real_portfolios import RealPortfolioService
from app.services.trade_timing import TradeTimingService


class TradeTimingTestCase(_temp.IsolatedDataTestCase):
    temp_name = "timing"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.accounts = AccountService()
        self.portfolios = PortfolioService()
        self.transactions = RealPortfolioService()
        self.service = TradeTimingService()

        account_id = self.accounts.create(
            self.user_id,
            AccountCreateRequest(name="Conto", opening_balance=100000),
        ).id
        self.portfolio_id = self.portfolios.create(
            self.user_id,
            PortfolioCreateRequest(name="Reale", kind="real", account_id=account_id),
        ).id

        self.isin = "IE00B4L5Y983"
        self.card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": self.isin,
                    "primary_identifier_type": "isin",
                    "instrument_type": "etf",
                    "isin": self.isin,
                    "name": "iShares Core MSCI World",
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )

    def _prices(self, quotes: dict[int, float]) -> None:
        """Quotazioni di gennaio 2026, giorno per giorno."""
        upsert_prices(
            "morningstar",
            self.isin,
            [
                {
                    "trade_date": dt.date(2026, 1, day).isoformat(),
                    "close": price,
                    "fetched_at": "2026-02-01T00:00:00Z",
                }
                for day, price in quotes.items()
            ],
        )

    def _operate(self, kind: str, day: int, **fields) -> None:
        self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=self.card_id,
                type=kind,
                trade_date=dt.date(2026, 1, day),
                **fields,
            ),
        )

    def _build(self, **kwargs):
        return self.service.build(self.user_id, self.card_id, **kwargs)

    def test_average_cost_is_a_step_line_untouched_by_sales(self) -> None:
        self._prices({5: 100.0, 10: 90.0, 15: 80.0, 20: 120.0})
        self._operate("buy", 5, quantity=10, price=100)
        self._operate("buy", 15, quantity=10, price=80)
        self._operate("sell", 20, quantity=5, price=120)

        result = self._build()
        steps = {point.date: point.price for point in result.avg_cost}

        self.assertEqual(steps["2026-01-05"], 100.0)
        self.assertEqual(
            steps["2026-01-10"], 100.0
        )  # il gradino tiene fra le operazioni
        self.assertEqual(steps["2026-01-15"], 90.0)  # (10x100 + 10x80) / 20
        self.assertEqual(steps["2026-01-20"], 90.0)  # la vendita non sposta la media

        self.assertEqual(result.summary.quantity, 15.0)
        self.assertEqual(result.summary.avg_cost, 90.0)
        self.assertEqual(result.summary.invested, 1350.0)
        self.assertEqual(result.summary.market_value, 1800.0)  # 15 x 120
        self.assertEqual(result.summary.unrealized_pct, 33.33)

    def test_no_average_before_the_first_purchase(self) -> None:
        self._prices({5: 100.0, 15: 80.0})
        self._operate("buy", 15, quantity=10, price=80)

        result = self._build()
        steps = {point.date: point.price for point in result.avg_cost}
        self.assertIsNone(steps["2026-01-05"])
        self.assertEqual(steps["2026-01-15"], 80.0)

    def test_purchases_land_on_the_split_adjusted_series(self) -> None:
        """Dopo un 4:1 la serie storica e' gia' divisa per quattro: se il pallino
        restasse al prezzo pagato, finirebbe quattro volte sopra la linea."""
        self._prices({5: 100.0, 20: 110.0, 25: 115.0})
        self._operate("buy", 5, quantity=10, price=400)  # prezzo vero dell'epoca
        self._operate("split", 20, split_ratio=4)
        self._operate("buy", 25, quantity=10, price=115)

        result = self._build()
        first = result.trades[0]
        self.assertEqual(first.date, "2026-01-05")
        self.assertEqual(first.quantity, 40.0)  # 10 quote di allora = 40 di oggi
        self.assertEqual(first.price, 100.0)  # 400 / 4, come la serie in cache
        self.assertEqual(first.amount, 4000.0)  # il controvalore non cambia

        self.assertEqual(result.summary.quantity, 50.0)
        self.assertEqual(result.summary.avg_cost, 103.0)  # (4000 + 1150) / 50
        self.assertEqual([split.ratio for split in result.splits], [4.0])

    def test_lot_return_is_measured_on_the_last_price(self) -> None:
        self._prices({5: 100.0, 15: 80.0, 20: 120.0})
        self._operate("buy", 5, quantity=10, price=100)
        self._operate("buy", 15, quantity=10, price=80)

        result = self._build()
        returns = {trade.date: trade.lot_return_pct for trade in result.trades}
        self.assertEqual(returns["2026-01-05"], 20.0)  # 120 / 100 - 1
        self.assertEqual(returns["2026-01-15"], 50.0)  # 120 / 80 - 1

    def test_timing_edge_compares_own_average_with_the_period_average(self) -> None:
        # Media semplice delle quotazioni fra il primo e l'ultimo acquisto: 100.
        self._prices({5: 120.0, 10: 100.0, 15: 80.0})
        self._operate("buy", 5, quantity=10, price=120)
        self._operate("buy", 15, quantity=10, price=80)

        result = self._build()
        self.assertEqual(result.summary.period_avg_price, 100.0)
        # Il proprio medio e' 100: identico al periodo, nessun vantaggio.
        self.assertEqual(result.summary.timing_edge_pct, 0.0)

    def test_timing_edge_is_positive_when_buying_the_dips(self) -> None:
        self._prices({5: 120.0, 10: 100.0, 15: 80.0})
        self._operate("buy", 5, quantity=1, price=120)
        self._operate("buy", 15, quantity=9, price=80)

        result = self._build()
        # Proprio medio: (1x120 + 9x80) / 10 = 84, contro un periodo a 100.
        self.assertEqual(result.summary.timing_edge_pct, 16.0)

    def test_timing_edge_needs_at_least_two_purchases(self) -> None:
        self._prices({5: 100.0, 10: 90.0})
        self._operate("buy", 5, quantity=10, price=100)

        result = self._build()
        self.assertIsNone(result.summary.timing_edge_pct)
        self.assertIsNone(result.summary.period_avg_price)

    def test_card_without_prices_warns_instead_of_failing(self) -> None:
        self._operate("buy", 5, quantity=10, price=100)

        result = self._build()
        self.assertEqual(result.prices, [])
        self.assertEqual(result.avg_cost, [])
        self.assertIsNone(result.last_price)
        self.assertIsNone(result.summary.market_value)
        self.assertTrue(result.warnings)

    def test_window_keeps_the_carried_average_of_older_purchases(self) -> None:
        """Chi guarda l'ultimo tratto di storia deve comunque vedere il carico che
        si porta dietro: le operazioni fuori finestra non compaiono come pallini,
        ma la media resta la loro."""
        self._prices({5: 100.0, 15: 80.0, 20: 120.0})
        self._operate("buy", 5, quantity=10, price=100)

        result = self._build(start=dt.date(2026, 1, 10))
        self.assertEqual(result.trades, [])  # l'acquisto e' prima della finestra
        self.assertEqual(result.avg_cost[0].price, 100.0)  # ma il carico c'e'
        self.assertEqual(result.prices[0].date, "2026-01-15")

    def _old_prices(self, days: list[dt.date]) -> None:
        upsert_prices(
            "morningstar",
            self.isin,
            [
                {
                    "trade_date": day.isoformat(),
                    "close": 100.0,
                    "fetched_at": "2026-02-01T00:00:00Z",
                }
                for day in days
            ],
        )

    def test_all_history_starts_at_the_first_price_without_trades(self) -> None:
        """Max non e' piu' corto di 5A: senza operazioni la finestra
        predefinita e' di tre anni, tutta la storia parte dal primo prezzo."""
        self._old_prices([dt.date(2015, 3, 2), dt.date(2026, 1, 5)])

        default = self._build()
        full = self._build(all_history=True)
        self.assertEqual(default.prices[0].date, "2026-01-05")
        self.assertEqual(full.prices[0].date, "2015-03-02")

    def test_all_history_ignores_a_recent_first_trade(self) -> None:
        self._old_prices([dt.date(2019, 6, 3), dt.date(2026, 1, 5)])
        self._prices({20: 100.0})
        self._operate("buy", 20, quantity=10, price=100)

        default = self._build()
        full = self._build(all_history=True)
        self.assertEqual(default.prices[0].date, "2026-01-05")
        self.assertEqual(full.prices[0].date, "2019-06-03")
        self.assertEqual(len(full.trades), 1)

    def test_first_trade_date_ignores_the_window(self) -> None:
        """Il periodo "Operazioni" si offre anche guardando un mese senza acquisti."""
        self._prices({5: 100.0, 20: 110.0})
        self.assertIsNone(self._build().first_trade_date)
        self._operate("buy", 5, quantity=10, price=100)

        result = self._build(start=dt.date(2026, 1, 10))
        self.assertEqual(result.trades, [])
        self.assertEqual(result.first_trade_date, "2026-01-05")

    def test_the_euro_view_uses_the_rate_paid_for_the_dots(self) -> None:
        """Il pallino deve stare dove l'acquisto ti e' costato, non dove sarebbe
        costato al cambio di oggi: si usa il cambio registrato sull'operazione. La
        serie storica invece si converte al cambio del giorno, che e' quanto vale in
        euro quella quotazione."""
        usd_card = str(
            insert_instrument_card(
                {
                    "primary_identifier": "MSFT",
                    "primary_identifier_type": "ticker",
                    "instrument_type": "stock",
                    "yahoo_symbol": "MSFT",
                    "name": "Microsoft",
                    "currency": "USD",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        upsert_prices(
            "yahoo",
            "MSFT",
            [
                {
                    "trade_date": "2026-01-10",
                    "close": 200.0,
                    "adj_close": 200.0,
                    "fetched_at": "2026-02-01T00:00:00Z",
                }
            ],
        )
        # 0,75 euro per dollaro il giorno della quotazione.
        upsert_prices(
            "yahoo",
            "USDEUR=X",
            [
                {
                    "trade_date": "2026-01-10",
                    "close": 0.75,
                    "adj_close": 0.75,
                    "fetched_at": "2026-02-01T00:00:00Z",
                }
            ],
        )
        self.transactions.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=usd_card,
                type="buy",
                trade_date=dt.date(2026, 1, 10),
                quantity=10,
                price=200,
                fx_rate=0.8,  # il cambio davvero pagato quel giorno
            ),
        )

        native = self.service.build(self.user_id, usd_card)
        self.assertEqual(native.currency, "USD")
        self.assertEqual(native.native_currency, "USD")
        self.assertEqual(native.prices[0].price, 200.0)
        self.assertEqual(native.trades[0].price, 200.0)

        in_eur = self.service.build(self.user_id, usd_card, in_eur=True)
        self.assertEqual(in_eur.currency, "EUR")
        self.assertEqual(in_eur.native_currency, "USD")
        self.assertEqual(
            in_eur.prices[0].price, 150.0
        )  # 200 x 0,75 (cambio del giorno)
        self.assertEqual(in_eur.trades[0].price, 160.0)  # 200 x 0,8 (cambio pagato)
        self.assertEqual(in_eur.summary.avg_cost, 160.0)

    def test_the_euro_view_is_ignored_for_a_card_already_in_euro(self) -> None:
        self._prices({5: 100.0})
        self._operate("buy", 5, quantity=10, price=100)

        result = self._build(in_eur=True)
        self.assertEqual(result.currency, "EUR")
        self.assertEqual(result.prices[0].price, 100.0)

    def test_dividends_are_marked(self) -> None:
        self._prices({5: 100.0, 20: 110.0})
        self._operate("buy", 5, quantity=10, price=100)
        self._operate("dividend", 20, amount=25)

        result = self._build()
        self.assertEqual(len(result.dividends), 1)
        self.assertEqual(result.dividends[0].date, "2026-01-20")
        self.assertEqual(result.dividends[0].amount_eur, 25.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
