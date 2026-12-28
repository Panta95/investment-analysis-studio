"""Chi ha fatto il risultato, e quanto ha ballato il portafoglio.

L'attribuzione e' in euro perche' cosi' e' esatta: la somma dei contributi delle
posizioni e' il risultato del portafoglio, e questa proprieta' e' cio' che la
rende una misura e non un'impressione. La volatilita' rolling sta sull'indice
TWR e non sul valore, perche' il valore lo muovono anche i versamenti.
"""

from __future__ import annotations

import datetime as dt
import unittest

import _temp
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.db.users import insert_user
from app.schemas.portfolio import PortfolioCreateRequest
from app.schemas.transactions import TransactionCreateRequest
from app.services.portfolio_history import PortfolioHistoryService
from app.services.portfolios import PortfolioService
from app.services.real_portfolios import RealPortfolioService

_END = dt.date(2026, 6, 30)


class AttributionTestCase(_temp.IsolatedDataTestCase):
    temp_name = "attr"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.real = RealPortfolioService()
        self.history = PortfolioHistoryService()
        self.portfolio_id = (
            PortfolioService()
            .create(self.user_id, PortfolioCreateRequest(name="Reale", kind="real"))
            .id
        )

    def _card(self, isin: str, name: str) -> str:
        return str(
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

    def _prices(self, isin: str, prices: dict[str, float]) -> None:
        upsert_prices(
            "morningstar",
            isin,
            [
                {
                    "trade_date": day,
                    "close": value,
                    "adj_close": value,
                    "fetched_at": "2026-06-30T00:00:00Z",
                }
                for day, value in prices.items()
            ],
        )

    def _buy(self, card_id: str, day: dt.date, quantity: float, price: float) -> None:
        self.real.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="buy",
                trade_date=day,
                quantity=quantity,
                price=price,
            ),
        )

    def _sell(self, card_id: str, day: dt.date, quantity: float, price: float) -> None:
        self.real.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="sell",
                trade_date=day,
                quantity=quantity,
                price=price,
            ),
        )

    def _dividend(self, card_id: str, day: dt.date, amount: float) -> None:
        self.real.create_transaction(
            self.user_id,
            self.portfolio_id,
            TransactionCreateRequest(
                card_id=card_id,
                type="dividend",
                trade_date=day,
                amount=amount,
            ),
        )


class AttributionTests(AttributionTestCase):
    def test_the_contributions_add_up_to_the_result(self) -> None:
        """E' la proprieta' che rende l'attribuzione una misura e non un'opinione."""
        vincente = self._card("IE00B4L5Y983", "Vincente")
        perdente = self._card("IE00BKM4GZ66", "Perdente")
        self._prices("IE00B4L5Y983", {"2026-01-05": 100.0, "2026-06-30": 150.0})
        self._prices("IE00BKM4GZ66", {"2026-01-05": 100.0, "2026-06-30": 80.0})

        self._buy(vincente, dt.date(2026, 1, 5), quantity=10, price=100.0)
        self._buy(perdente, dt.date(2026, 1, 5), quantity=10, price=100.0)

        attribution = self.real.attribution(self.user_id, self.portfolio_id)
        by_name = {p.card_name: p for p in attribution.positions}

        # +500 da chi e' salito, -200 da chi e' sceso: risultato +300.
        self.assertAlmostEqual(by_name["Vincente"].total_pnl, 500.0, places=2)
        self.assertAlmostEqual(by_name["Perdente"].total_pnl, -200.0, places=2)
        self.assertAlmostEqual(attribution.total_pnl, 300.0, places=2)
        self.assertAlmostEqual(
            sum(p.total_pnl for p in attribution.positions),
            attribution.total_pnl,
            places=2,
        )

        # Le quote sommano a 100%, e possono uscire dall'intervallo 0-100: chi ha
        # fatto +500 su un risultato di +300 vale il 167%, e chi ha perso il -67%.
        self.assertAlmostEqual(by_name["Vincente"].share_pct, 166.67, places=1)
        self.assertAlmostEqual(by_name["Perdente"].share_pct, -66.67, places=1)
        self.assertAlmostEqual(
            sum(p.share_pct for p in attribution.positions), 100.0, places=1
        )

    def test_the_biggest_contributor_comes_first(self) -> None:
        vincente = self._card("IE00B4L5Y983", "Vincente")
        perdente = self._card("IE00BKM4GZ66", "Perdente")
        self._prices("IE00B4L5Y983", {"2026-01-05": 100.0, "2026-06-30": 150.0})
        self._prices("IE00BKM4GZ66", {"2026-01-05": 100.0, "2026-06-30": 80.0})
        self._buy(vincente, dt.date(2026, 1, 5), quantity=10, price=100.0)
        self._buy(perdente, dt.date(2026, 1, 5), quantity=10, price=100.0)

        attribution = self.real.attribution(self.user_id, self.portfolio_id)

        self.assertEqual(
            [p.card_name for p in attribution.positions], ["Vincente", "Perdente"]
        )

    def test_a_closed_position_still_counts(self) -> None:
        """Non pesa piu' sul controvalore, ma il risultato che ha lasciato conta."""
        card = self._card("IE00B4L5Y983", "Venduta")
        self._prices("IE00B4L5Y983", {"2026-01-05": 100.0, "2026-06-30": 150.0})
        self._buy(card, dt.date(2026, 1, 5), quantity=10, price=100.0)
        self._sell(card, dt.date(2026, 2, 5), quantity=10, price=130.0)

        attribution = self.real.attribution(self.user_id, self.portfolio_id)
        position = attribution.positions[0]

        self.assertFalse(position.is_open)
        self.assertIsNone(position.weight_pct)  # chiusa: non pesa
        self.assertAlmostEqual(position.realized_pnl, 300.0, places=2)
        self.assertAlmostEqual(position.total_pnl, 300.0, places=2)
        self.assertAlmostEqual(attribution.total_pnl, 300.0, places=2)

    def test_dividends_are_part_of_the_contribution(self) -> None:
        card = self._card("IE00B4L5Y983", "Distribuisce")
        self._prices("IE00B4L5Y983", {"2026-01-05": 100.0, "2026-06-30": 100.0})
        self._buy(card, dt.date(2026, 1, 5), quantity=10, price=100.0)
        self._dividend(card, dt.date(2026, 3, 5), amount=40.0)

        attribution = self.real.attribution(self.user_id, self.portfolio_id)
        position = attribution.positions[0]

        # Prezzo fermo: senza i dividendi il contributo sarebbe zero.
        self.assertAlmostEqual(position.unrealized_pnl, 0.0, places=2)
        self.assertAlmostEqual(position.dividends, 40.0, places=2)
        self.assertAlmostEqual(position.total_pnl, 40.0, places=2)

    def test_no_share_when_there_is_no_result_to_share(self) -> None:
        card = self._card("IE00B4L5Y983", "Ferma")
        self._prices("IE00B4L5Y983", {"2026-01-05": 100.0, "2026-06-30": 100.0})
        self._buy(card, dt.date(2026, 1, 5), quantity=10, price=100.0)

        attribution = self.real.attribution(self.user_id, self.portfolio_id)

        self.assertAlmostEqual(attribution.total_pnl, 0.0, places=2)
        self.assertIsNone(attribution.positions[0].share_pct)


class RollingVolatilityTests(AttributionTestCase):
    def _seed_daily(self, isin: str, prices: list[float], start: dt.date) -> None:
        self._prices(
            isin,
            {
                (start + dt.timedelta(days=offset)).isoformat(): price
                for offset, price in enumerate(prices)
            },
        )

    def test_a_deposit_is_not_volatility(self) -> None:
        """Il valore lo muovono i versamenti; l'indice TWR no. La misura sta li'."""
        card = self._card("IE00B4L5Y983", "Stabile")
        start = dt.date(2026, 1, 5)
        # Prezzo perfettamente piatto per 120 giorni: volatilita' vera = zero.
        self._seed_daily("IE00B4L5Y983", [100.0] * 120, start)
        self._buy(card, start, quantity=10, price=100.0)
        # Un secondo acquisto a meta' strada: raddoppia il valore del portafoglio.
        self._buy(card, start + dt.timedelta(days=60), quantity=10, price=100.0)

        history = self.history.build(self.user_id, self.portfolio_id, None, _END)

        # Il valore fa un gradino (da 1.000 a 2.000), ma non e' un rendimento:
        # la volatilita' deve restare zero, non registrare il bonifico.
        self.assertIsNotNone(history.volatility_pct)
        self.assertAlmostEqual(history.volatility_pct, 0.0, places=6)
        rolling = [
            p.rolling_volatility_pct
            for p in history.points
            if p.rolling_volatility_pct is not None
        ]
        self.assertTrue(rolling)
        self.assertTrue(all(abs(value) < 1e-6 for value in rolling))

    def test_a_moving_price_produces_volatility(self) -> None:
        card = self._card("IE00B4L5Y983", "Ballerina")
        start = dt.date(2026, 1, 5)
        # Zig-zag +1%/-1% al giorno: volatilita' chiaramente positiva.
        prices = [100.0 * (1.01 if offset % 2 else 1.0) for offset in range(120)]
        self._seed_daily("IE00B4L5Y983", prices, start)
        self._buy(card, start, quantity=10, price=100.0)

        history = self.history.build(self.user_id, self.portfolio_id, None, _END)

        self.assertIsNotNone(history.volatility_pct)
        self.assertGreater(history.volatility_pct, 1.0)

    def test_too_few_observations_say_nothing(self) -> None:
        """Sotto una ventina di rendimenti la deviazione standard e' rumore."""
        card = self._card("IE00B4L5Y983", "Corta")
        start = dt.date(2026, 1, 5)
        self._seed_daily("IE00B4L5Y983", [100.0, 101.0, 102.0], start)
        self._buy(card, start, quantity=10, price=100.0)

        history = self.history.build(self.user_id, self.portfolio_id, None, _END)

        self.assertIsNone(history.volatility_pct)
        self.assertTrue(
            all(point.rolling_volatility_pct is None for point in history.points)
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
