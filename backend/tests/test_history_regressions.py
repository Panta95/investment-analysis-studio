"""Caratterizzazione del vecchio recupero mediante DELETE + POST.

Questi test dimostrano perche' ricreare non equivale a ripristinare. Non sono
test dell'undo server: i cicli fedeli vivono in test_history_transactions.
"""

from _history_support import HistoryPortfolioFixture
from app.db.connection import get_connection


def legacy_toast_payload(row):
    # Campi spediti da useRealPortfolioDetail.handleDeleteTransaction al 3/10/2026.
    return {
        key: getattr(row, key)
        for key in (
            "card_id",
            "type",
            "quantity",
            "price",
            "amount",
            "split_ratio",
            "fees",
            "fees_currency",
            "tax",
            "tax_currency",
            "fx_rate",
            "note",
        )
    }


class RecreationRegressionTests(HistoryPortfolioFixture):
    def test_legacy_payload_loses_accrued_interest_and_changes_cash_balance(self):
        original = self.bond_purchase()
        original_movement = self.movement_for(original.id)
        original_balance = self.accounts.get(self.user_id, self.account_id).balance
        self.assertEqual(original.amount_eur, -994.5)
        self.assertEqual(original_movement.amount, -994.5)

        self.service.delete_transaction(self.user_id, self.portfolio_id, original.id)
        recreated = self.create_at(
            "2026-01-06T10:00:00+00:00", **legacy_toast_payload(original)
        )
        self.assertEqual(recreated.amount_eur, -982)
        self.assertEqual(recreated.accrued_interest, 0)
        self.assertEqual(self.movement_for(recreated.id).amount, -982)
        self.assertEqual(
            self.accounts.get(self.user_id, self.account_id).balance - original_balance,
            12.5,
        )

    def test_even_complete_payload_recreates_transaction_and_movement_identity(self):
        original = self.bond_purchase()
        movement = self.movement_for(original.id)
        self.service.delete_transaction(self.user_id, self.portfolio_id, original.id)
        recreated = self.create_at(
            "2026-01-06T10:00:00+00:00",
            **legacy_toast_payload(original),
            accrued_interest=original.accrued_interest,
        )
        self.assertEqual(recreated.amount_eur, original.amount_eur)
        self.assertNotEqual(recreated.id, original.id)
        self.assertNotEqual(recreated.created_at, original.created_at)
        self.assertNotEqual(self.movement_for(recreated.id).id, movement.id)

    def test_same_day_recreation_changes_order_but_not_the_average_cost(self):
        first, second, sale = self.same_day_trades()
        position = self.service.performance(self.user_id, self.portfolio_id).positions[
            0
        ]
        self.assertEqual(position.quantity, 15)
        self.assertEqual(position.realized_pnl, 250)
        self.assertEqual(position.cost_basis, 2250)
        self.assertEqual(position.avg_cost, 150)

        self.service.delete_transaction(self.user_id, self.portfolio_id, first.id)
        recreated = self.create_at(
            "2026-01-06T10:00:00+00:00", **legacy_toast_payload(first)
        )
        rows = self.service.list_transactions(self.user_id, self.portfolio_id).results
        self.assertEqual(
            [row.id for row in reversed(rows)], [second.id, sale.id, recreated.id]
        )
        # Prima la vendita prendeva il solo acquisto a 200, e il realizzato
        # spariva. Nello stesso giorno gli acquisti vengono ora prima delle
        # vendite, come nel motore fiscale: cambia l'ordine, non il risultato.
        position = self.service.performance(self.user_id, self.portfolio_id).positions[
            0
        ]
        self.assertEqual(position.quantity, 15)
        self.assertEqual(position.realized_pnl, 250)
        self.assertEqual(position.cost_basis, 2250)
        self.assertEqual(position.avg_cost, 150)


class HistoryMigrationTests(HistoryPortfolioFixture):
    def financial_rows(self):
        with get_connection() as connection:
            return {
                table: [
                    dict(row)
                    for row in connection.execute(f"SELECT * FROM {table} ORDER BY id")
                ]
                for table in (
                    "accounts",
                    "portfolios",
                    "portfolio_transactions",
                    "account_movements",
                    "portfolio_positions",
                )
            }
