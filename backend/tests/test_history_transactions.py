"""Cicli reali sui servizi: confronti economici, identita' e relazioni."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from _history_support import HistoryPortfolioFixture
from app.db.connection import transaction
from app.db.history_transactions import transaction_snapshot
from app.db.portfolios import get_portfolio
from app.db.transactions import insert_transaction
from app.schemas.accounts import (
    AccountCreateRequest,
    AccountUpdateRequest,
    MovementCreateRequest,
)
from app.schemas.portfolio import PortfolioCreateRequest, PortfolioUpdateRequest
from app.schemas.transactions import TransactionUpdateRequest
from app.services.errors import ConflictError, ServiceError
from app.services.history import HistoryService
from app.services.transaction_history import (
    TransactionHistoryHandler,
    comparable_snapshot,
)


class TransactionHistoryTests(HistoryPortfolioFixture):
    def setUp(self):
        super().setUp()
        self.history = HistoryService({"transaction": TransactionHistoryHandler()})

    def state(self):
        return self.history.get(self.user_id)

    def command(self, direction):
        state = self.state()
        action = state.undo_action if direction == "undo" else state.redo_action
        self.assertIsNotNone(action)
        return self.history.command(
            self.user_id,
            direction,
            action_id=action.id,
            expected_revision=state.revision,
            idempotency_key=str(uuid4()),
        )

    def clear(self):
        self.history.command(
            self.user_id,
            "clear",
            expected_revision=self.state().revision,
            idempotency_key=str(uuid4()),
        )

    def snapshot(self, transaction_id):
        return comparable_snapshot(transaction_snapshot(transaction_id))

    def economy(self):
        result = self.service.performance(self.user_id, self.portfolio_id)
        return {
            "balance": self.accounts.get(self.user_id, self.account_id).balance,
            "positions": [
                (
                    p.card_id,
                    p.quantity,
                    p.cost_basis,
                    p.avg_cost,
                    p.realized_pnl,
                    p.dividends,
                    p.accrued_interest,
                )
                for p in result.positions + result.closed_positions
            ],
            "invested": result.totals.invested,
            "materialized": [
                (p["card_id"], p["shares"])
                for p in get_portfolio(self.portfolio_id, self.user_id)["positions"]
            ],
        }

    def test_bond_deletion_restores_accrued_flow_and_both_original_ids(self):
        original = self.bond_purchase()
        before, economy = self.snapshot(original.id), self.economy()
        self.assertEqual(before["movements"][0]["amount"], -994.5)
        self.service.delete_transaction(self.user_id, self.portfolio_id, original.id)
        for _ in range(2):
            self.command("undo")
            self.assertEqual(self.snapshot(original.id), before)
            self.assertEqual(self.economy(), economy)
            self.command("redo")
            self.assertIsNone(self.snapshot(original.id))

    def test_deleting_first_same_day_buy_and_restoring_keeps_pnl_and_cost(self):
        first, _, _ = self.same_day_trades()
        before, economy = self.snapshot(first.id), self.economy()
        self.assertEqual(economy["positions"][0][2:5], (2250, 150, 250))
        self.service.delete_transaction(self.user_id, self.portfolio_id, first.id)
        self.command("undo")
        self.assertEqual(self.snapshot(first.id), before)
        self.assertEqual(self.economy(), economy)

    def test_entire_same_day_sequence_can_be_undone_and_repeated(self):
        originals = self.same_day_trades()
        snapshots = [self.snapshot(row.id) for row in originals]
        economy = self.economy()
        for _ in originals:
            self.command("undo")
        self.assertEqual(self.economy()["positions"], [])
        for _ in originals:
            self.command("redo")
        self.assertEqual([self.snapshot(row.id) for row in originals], snapshots)
        self.assertEqual(self.economy(), economy)

    def test_identical_creation_timestamps_keep_database_id_order(self):
        instant = "2026-01-05T10:00:00+00:00"
        with patch(
            "app.db.transactions.uuid4",
            side_effect=["0001", "0002", "0003", "0004", "0005", "0006"],
        ):
            first = self.create_at(
                instant, card_id=self.etf_id, type="buy", quantity=10, price=100
            )
            self.create_at(
                instant, card_id=self.etf_id, type="buy", quantity=10, price=200
            )
            self.create_at(
                instant, card_id=self.etf_id, type="sell", quantity=5, price=200
            )
        before = self.economy()
        self.service.delete_transaction(self.user_id, self.portfolio_id, first.id)
        self.command("undo")
        self.assertEqual(self.economy(), before)

    def test_all_transaction_types_preserve_normalized_rows_and_effects(self):
        self._buy(self.etf_id, 4, 20, 100)
        cases = [
            {"type": "buy", "quantity": 10, "price": 90},
            {"type": "sell", "quantity": 2, "price": 110, "fees": 2, "tax": 1},
            {"type": "redemption", "quantity": 2, "price": 100},
            {"type": "dividend", "amount": 45, "fees": 1, "tax": 5},
            {"type": "split", "split_ratio": 2, "fees": 50},
            {"type": "transfer_in", "quantity": 10, "price": 80},
        ]
        for fields in cases:
            with self.subTest(kind=fields["type"]):
                baseline = self.economy()
                row = self.create_at(
                    "2026-01-06T10:00:00+00:00", card_id=self.etf_id, **fields
                )
                snapshot, result = self.snapshot(row.id), self.economy()
                self.command("undo")
                self.assertIsNone(self.snapshot(row.id))
                self.assertEqual(self.economy(), baseline)
                self.command("redo")
                self.assertEqual(self.snapshot(row.id), snapshot)
                self.assertEqual(self.economy(), result)
                self.service.delete_transaction(self.user_id, self.portfolio_id, row.id)

    def test_dirty_bond_foreign_fees_tax_and_fx_are_not_resolved_again(self):
        with transaction() as connection:
            connection.execute(
                "UPDATE instrument_cards SET quotation_mode = 'dirty', currency = 'USD' WHERE id = ?",
                (self.bond_id,),
            )
        original = self.create_at(
            "2026-01-05T10:00:00+00:00",
            card_id=self.bond_id,
            type="buy",
            quantity=1000,
            price=98,
            accrued_interest=12.5,
            fees=2,
            fees_currency="USD",
            fx_rate=0.9,
        )
        self.create_at(
            "2026-01-06T10:00:00+00:00",
            card_id=self.bond_id,
            type="sell",
            quantity=100,
            price=100,
            tax=3,
            tax_currency="EUR",
            fx_rate=0.9,
        )
        dividend = self.create_at(
            "2026-01-07T10:00:00+00:00",
            card_id=self.bond_id,
            type="dividend",
            amount=20,
            fees=1,
            fees_currency="EUR",
            tax=3,
            tax_currency="USD",
            fx_rate=0.9,
        )
        self.assertEqual(original.amount_eur, -883.8)
        self.assertEqual(dividend.amount_eur, 14.3)
        self.assertEqual(self.snapshot(dividend.id)["movements"][0]["tax"], 2.7)
        economy, before = self.economy(), self.snapshot(original.id)
        with (
            patch(
                "app.services.real_portfolio_transactions._resolve_fx_rate",
                side_effect=AssertionError("FX ricalcolato"),
            ),
            patch.object(
                self.service.__class__,
                "_sync_movement",
                side_effect=AssertionError("Movimento rigenerato"),
            ),
            patch.object(
                self.service.__class__,
                "_prepare_transaction_data",
                side_effect=AssertionError("Importi ricalcolati"),
            ),
        ):
            for _ in range(3):
                self.command("undo")
            for _ in range(3):
                self.command("redo")
        self.assertEqual(self.snapshot(original.id), before)
        self.assertEqual(self.economy(), economy)

    def test_updates_of_type_add_and_remove_the_movement_with_same_identity_on_undo(
        self,
    ):
        original = self._buy(self.etf_id, 5, 10, 100)
        buy = self.snapshot(original.id)
        self.service.update_transaction(
            self.user_id,
            self.portfolio_id,
            original.id,
            TransactionUpdateRequest(type="transfer_in"),
        )
        transfer = self.snapshot(original.id)
        self.assertEqual(transfer["movements"], [])
        self.command("undo")
        self.assertEqual(self.snapshot(original.id), buy)
        self.command("redo")
        self.assertEqual(self.snapshot(original.id), transfer)
        self.service.update_transaction(
            self.user_id,
            self.portfolio_id,
            original.id,
            TransactionUpdateRequest(type="buy"),
        )
        new_buy = self.snapshot(original.id)
        self.assertNotEqual(new_buy["movements"][0]["id"], buy["movements"][0]["id"])
        self.command("undo")
        self.command("redo")
        self.assertEqual(self.snapshot(original.id), new_buy)

    def test_successive_edits_ignore_only_updated_at_during_recovery(self):
        row = self._buy(self.etf_id, 5, 10, 100)
        values = [self.snapshot(row.id)]
        for price in (110, 120):
            self.service.update_transaction(
                self.user_id,
                self.portfolio_id,
                row.id,
                TransactionUpdateRequest(price=price),
            )
            values.append(self.snapshot(row.id))
        self.command("undo")
        self.assertEqual(self.snapshot(row.id), values[1])
        self.command("undo")
        self.assertEqual(self.snapshot(row.id), values[0])
        self.command("redo")
        self.command("redo")
        self.assertEqual(self.snapshot(row.id), values[2])

    def test_noop_does_not_regenerate_positions_or_discard_redo(self):
        row = self._buy(self.etf_id, 5, 10, 100)
        self.service.update_transaction(
            self.user_id, self.portfolio_id, row.id, TransactionUpdateRequest(price=110)
        )
        self.command("undo")
        state, snapshot = self.state(), transaction_snapshot(row.id)
        positions = get_portfolio(self.portfolio_id, self.user_id)["positions"]
        self.service.update_transaction(
            self.user_id, self.portfolio_id, row.id, TransactionUpdateRequest(price=100)
        )
        self.assertEqual(self.state(), state)
        self.assertEqual(transaction_snapshot(row.id), snapshot)
        self.assertEqual(
            get_portfolio(self.portfolio_id, self.user_id)["positions"], positions
        )

    def test_preexisting_record_modified_or_deleted_is_recoverable(self):
        original = self.bond_purchase()
        self.clear()  # simula un record senza azione di inserimento conservata
        before = self.snapshot(original.id)
        self.service.update_transaction(
            self.user_id,
            self.portfolio_id,
            original.id,
            TransactionUpdateRequest(fees=3),
        )
        self.assertEqual(len(self.state().actions), 1)
        self.command("undo")
        self.assertEqual(self.snapshot(original.id), before)
        self.service.delete_transaction(self.user_id, self.portfolio_id, original.id)
        self.command("undo")
        self.assertEqual(self.snapshot(original.id), before)

    def test_external_change_to_derived_movement_blocks_without_partial_undo(self):
        row = self.bond_purchase()
        movement = self.snapshot(row.id)["movements"][0]
        with transaction() as connection:
            connection.execute(
                "UPDATE account_movements SET amount = amount + 1 WHERE id = ?",
                (movement["id"],),
            )
        before = self.snapshot(row.id)
        with self.assertRaises(ConflictError) as error:
            self.command("undo")
        self.assertEqual(error.exception.code, "history_state_conflict")
        self.assertEqual(self.snapshot(row.id), before)

    def test_card_identity_change_after_delete_blocks_restore(self):
        row = self.bond_purchase()
        self.service.delete_transaction(self.user_id, self.portfolio_id, row.id)
        with transaction() as connection:
            connection.execute(
                "UPDATE instrument_cards SET quotation_mode = 'dirty' WHERE id = ?",
                (self.bond_id,),
            )
        with self.assertRaises(ConflictError) as error:
            self.command("undo")
        self.assertEqual(error.exception.code, "history_dependency_conflict")
        self.assertIsNone(self.snapshot(row.id))

    def test_name_and_price_updates_are_not_dependencies(self):
        row = self.bond_purchase()
        before = self.snapshot(row.id)
        self.service.delete_transaction(self.user_id, self.portfolio_id, row.id)
        with transaction() as connection:
            connection.execute(
                "UPDATE instrument_cards SET name = 'Nuovo nome' WHERE id = ?",
                (self.bond_id,),
            )
        self._set_price("IT0005425233", 102)
        self.command("undo")
        self.assertEqual(self.snapshot(row.id), before)

    def test_restoration_cannot_create_overselling(self):
        row = self._buy(self.etf_id, 5, 10, 100)
        # Modifica esterna al servizio, senza voce: forza la validazione del candidato.
        with transaction():
            insert_transaction(
                self.portfolio_id,
                {
                    "card_id": self.etf_id,
                    "type": "sell",
                    "trade_date": "2026-01-06",
                    "quantity": 5,
                    "price": 100,
                    "amount_eur": 500,
                },
            )
        before = self.snapshot(row.id)
        with self.assertRaises(ConflictError) as error:
            self.command("undo")
        self.assertEqual(error.exception.code, "history_state_conflict")
        self.assertEqual(self.snapshot(row.id), before)

    def test_failure_during_materialization_rolls_back_restored_rows(self):
        row = self.bond_purchase()
        self.service.delete_transaction(self.user_id, self.portfolio_id, row.id)
        state = self.state()
        with (
            patch.object(
                self.service.__class__,
                "rebuild_positions",
                side_effect=RuntimeError("posizioni"),
            ),
            self.assertRaises(RuntimeError),
        ):
            self.command("undo")
        self.assertIsNone(self.snapshot(row.id))
        self.assertEqual(self.state(), state)

    def test_failure_in_registry_rolls_back_transaction_movement_and_positions(self):
        before, state = self.economy(), self.state()
        with (
            patch("app.db.history.append_action", side_effect=RuntimeError("registro")),
            self.assertRaises(RuntimeError),
        ):
            self.bond_purchase()
        self.assertEqual(self.economy(), before)
        self.assertEqual(self.state(), state)

    def test_two_concurrent_sales_cannot_use_the_same_available_shares(self):
        self._buy(self.etf_id, 4, 10, 100)
        barrier = Barrier(2)

        def sell():
            barrier.wait(timeout=5)
            try:
                self._sell(self.etf_id, 5, 8, 100)
                return "ok"
            except ServiceError:
                return "rejected"

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(sell) for _ in range(2)]
            outcomes = [future.result(timeout=10) for future in futures]
        self.assertCountEqual(outcomes, ["ok", "rejected"])
        self.assertEqual(self.economy()["positions"][0][1], 2)
        self.assertEqual(len(self.state().actions), 2)

    def test_effective_account_change_invalidates_redo_but_noop_and_failure_do_not(
        self,
    ):
        row = self.bond_purchase()
        self.command("undo")
        before = self.state()
        self.accounts.update(
            self.user_id, self.account_id, AccountUpdateRequest(currency="EUR")
        )
        self.assertEqual(self.state(), before)
        with self.assertRaises(ServiceError):
            self.accounts.delete(self.user_id, self.account_id)
        self.assertEqual(self.state(), before)
        self.accounts.update(
            self.user_id, self.account_id, AccountUpdateRequest(opening_balance=123)
        )
        self.assertFalse(self.state().can_redo)
        self.assertGreater(self.state().revision, before.revision)
        self.assertIsNone(self.snapshot(row.id))

    def test_relink_changes_dependency_and_invalidates_redo(self):
        other = self.accounts.create(
            self.user_id, AccountCreateRequest(name="Altro")
        ).id
        self.bond_purchase()
        self.portfolios.update(
            self.user_id, self.portfolio_id, PortfolioUpdateRequest(account_id=other)
        )
        with self.assertRaises(ConflictError) as error:
            self.command("undo")
        self.assertEqual(error.exception.code, "history_dependency_conflict")
        self.assertFalse(self.state().can_undo)

    def test_unchanged_model_save_preserves_redo_and_position_ids(self):
        model = self.portfolios.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Modello",
                positions=[{"card_id": self.etf_id, "shares": 10}],
            ),
        )
        self.bond_purchase()
        self.command("undo")
        before = self.state()
        updated = self.portfolios.update(
            self.user_id,
            model.id,
            PortfolioUpdateRequest(
                name="Modello",
                positions=[{"card_id": self.etf_id, "shares": 10}],
            ),
        )
        self.assertEqual(self.state(), before)
        self.assertEqual(updated.positions[0].id, model.positions[0].id)
        self.portfolios.update(
            self.user_id, model.id, PortfolioUpdateRequest(name="Nuovo modello")
        )
        self.assertFalse(self.state().can_redo)

    def test_external_write_rolls_back_if_history_invalidation_fails(self):
        self.bond_purchase()
        self.command("undo")
        state = self.state()
        with (
            patch(
                "app.db.history.invalidate_redo", side_effect=RuntimeError("registro")
            ),
            self.assertRaises(RuntimeError),
        ):
            self.accounts.update(
                self.user_id, self.account_id, AccountUpdateRequest(opening_balance=123)
            )
        self.assertNotEqual(
            self.accounts.get(self.user_id, self.account_id).opening_balance, 123
        )
        self.assertEqual(self.state(), state)

    def test_changing_instrument_restores_both_sides_and_checks_old_identity(self):
        original = self._buy(self.etf_id, 5, 10, 100)
        before = self.snapshot(original.id)
        self.service.update_transaction(
            self.user_id,
            self.portfolio_id,
            original.id,
            TransactionUpdateRequest(card_id=self.bond_id, quantity=1000, price=98),
        )
        after = self.snapshot(original.id)
        self.command("undo")
        self.assertEqual(self.snapshot(original.id), before)
        self.command("redo")
        self.assertEqual(self.snapshot(original.id), after)
        with transaction() as connection:
            connection.execute(
                "UPDATE instrument_cards SET currency = 'USD' WHERE id = ?",
                (self.etf_id,),
            )
        with self.assertRaises(ConflictError) as error:
            self.command("undo")
        self.assertEqual(error.exception.code, "history_dependency_conflict")
        self.assertEqual(self.snapshot(original.id), after)

    def test_movement_id_collision_does_not_overwrite_an_unrelated_movement(self):
        original = self.bond_purchase()
        movement_id = self.snapshot(original.id)["movements"][0]["id"]
        self.service.delete_transaction(self.user_id, self.portfolio_id, original.id)
        manual = self.accounts.create_movement(
            self.user_id,
            self.account_id,
            MovementCreateRequest(movement_date="2026-01-05", amount=25),
        )
        with transaction() as connection:
            connection.execute(
                "UPDATE account_movements SET id = ? WHERE id = ?",
                (movement_id, manual.id),
            )
        with self.assertRaises(ConflictError) as error:
            self.command("undo")
        self.assertEqual(error.exception.code, "history_state_conflict")
        self.assertIsNone(self.snapshot(original.id))
        self.assertEqual(
            self.accounts.get(self.user_id, self.account_id).balance, 10025
        )
