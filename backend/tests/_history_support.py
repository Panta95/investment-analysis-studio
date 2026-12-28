"""Fixture deterministica condivisa dalle regressioni e dai cicli undo/redo."""

from unittest.mock import patch

from _portfolio_support import RealPortfolioTestCase
from app.schemas.transactions import TransactionCreateRequest


class HistoryPortfolioFixture(RealPortfolioTestCase):
    def create_at(self, created_at: str, **fields):
        with patch("app.db.transactions.utc_now_iso", return_value=created_at):
            return self.service.create_transaction(
                self.user_id,
                self.portfolio_id,
                TransactionCreateRequest(trade_date="2026-01-05", **fields),
            )

    def same_day_trades(self):
        return [
            self.create_at(
                f"2026-01-05T10:0{index}:00+00:00",
                card_id=self.etf_id,
                type=kind,
                quantity=quantity,
                price=price,
            )
            for index, (kind, quantity, price) in enumerate(
                [("buy", 10, 100), ("buy", 10, 200), ("sell", 5, 200)]
            )
        ]

    def bond_purchase(self):
        return self.create_at(
            "2026-01-05T10:00:00+00:00",
            card_id=self.bond_id,
            type="buy",
            quantity=1000,
            price=98,
            fees=2,
            accrued_interest=12.5,
        )

    def movement_for(self, transaction_id):
        movements = self.accounts.list_movements(self.user_id, self.account_id).results
        return next(row for row in movements if row.transaction_id == transaction_id)
