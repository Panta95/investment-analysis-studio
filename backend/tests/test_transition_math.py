import unittest
from datetime import date

from app.services.transition_math import (
    Holding,
    Schedule,
    plan_transition,
    schedule_dates,
    size_trade,
    split_amount,
    split_quantity,
)

START = date(2026, 1, 31)


class ScheduleTests(unittest.TestCase):
    def test_six_months_monthly_are_six_dates_inside_the_horizon(self):
        dates = schedule_dates(START, Schedule(6, "monthly"))
        self.assertEqual(len(dates), 6)
        self.assertEqual(dates[0], START)
        # Si conta dall'inizio: dopo febbraio il 31 torna, non resta al 28.
        self.assertEqual(dates[1], date(2026, 2, 28))
        self.assertEqual(dates[2], date(2026, 3, 31))
        self.assertEqual(dates[-1], date(2026, 6, 30))

    def test_zero_months_is_a_single_date_whatever_the_cadence(self):
        for cadence in ("weekly", "monthly", "quarterly"):
            with self.subTest(cadence=cadence):
                self.assertEqual(schedule_dates(START, Schedule(0, cadence)), [START])

    def test_cadences_that_do_not_divide_the_horizon_round_up(self):
        self.assertEqual(len(schedule_dates(START, Schedule(7, "quarterly"))), 3)
        self.assertEqual(len(schedule_dates(START, Schedule(6, "bimonthly"))), 3)

    def test_weekly_cadences_count_the_weeks_of_the_horizon(self):
        weekly = schedule_dates(date(2026, 1, 1), Schedule(1, "weekly"))
        self.assertEqual(len(weekly), 5)
        self.assertEqual(weekly[1], date(2026, 1, 8))
        self.assertEqual(
            len(schedule_dates(date(2026, 1, 1), Schedule(1, "biweekly"))), 3
        )


class SizingTests(unittest.TestCase):
    def test_buys_round_down_to_whole_units_and_keep_the_rest(self):
        trade = size_trade(Holding("a", "A", 0.0, 0.0, 100.0, 1.0), 1050.0, True)
        self.assertEqual((trade.side, trade.quantity), ("buy", 10))
        self.assertAlmostEqual(trade.amount, 1000)
        self.assertAlmostEqual(trade.residual, 50)

    def test_sells_round_down_and_never_exceed_what_is_held(self):
        trade = size_trade(Holding("a", "A", 1000.0, 10.0, 100.0, 1.0), 450.0, True)
        self.assertEqual((trade.side, trade.quantity), ("sell", 5))
        self.assertAlmostEqual(trade.final_value, 500)
        self.assertEqual(trade.final_quantity, 5)

    def test_bonds_trade_by_lot(self):
        # Al corso 98 un'unita' di nominale vale 0,98 euro; si compra a lotti da 1.000.
        trade = size_trade(Holding("b", "BTP", 0.0, 0.0, 0.98, 1000.0), 4500.0, True)
        self.assertEqual(trade.quantity, 4000)
        self.assertAlmostEqual(trade.amount, 3920)

    def test_an_instrument_out_of_target_is_sold_entirely(self):
        trade = size_trade(Holding("a", "A", 1234.5, 12.345, 100.0, 1.0), 0.0, False)
        self.assertTrue(trade.full_exit)
        self.assertEqual(trade.quantity, 12.345)
        self.assertEqual(trade.amount, 1234.5)
        self.assertEqual(trade.final_quantity, 0)

    def test_without_a_price_or_for_a_placeholder_the_advice_stays_in_euro(self):
        for holding in (
            Holding("a", "A", 0.0, 0.0, None, 1.0),
            Holding("g", "Titoli di stato", 0.0, placeholder=True),
        ):
            with self.subTest(key=holding.key):
                trade = size_trade(holding, 777.0, True)
                self.assertEqual(
                    (trade.side, trade.quantity, trade.amount), ("buy", None, 777.0)
                )

    def test_below_one_unit_there_is_nothing_to_do(self):
        trade = size_trade(Holding("a", "A", 0.0, 0.0, 500.0, 1.0), 300.0, True)
        self.assertEqual(trade.side, "hold")
        self.assertAlmostEqual(trade.residual, 300)


class SplitTests(unittest.TestCase):
    def test_lots_are_spread_with_the_extra_ones_first(self):
        self.assertEqual(split_quantity(14, 1.0, 6), [3, 3, 2, 2, 2, 2])
        self.assertEqual(split_quantity(5000, 1000.0, 3), [2000, 2000, 1000])

    def test_the_fraction_of_a_full_exit_goes_to_the_last_instalment(self):
        parts = split_quantity(10.5, 1.0, 2)
        self.assertEqual(parts, [5, 5.5])

    def test_amounts_add_up_to_the_cent(self):
        parts = split_amount(1000, 3)
        self.assertEqual(parts, [333.33, 333.33, 333.34])
        self.assertEqual(round(sum(parts), 2), 1000)


class PlanTests(unittest.TestCase):
    def setUp(self):
        # 10.000 in A, che il target non vuole piu'; 0 in B, che deve arrivare al 60%.
        self.holdings = [
            Holding("a", "A", 6000.0, 60.0, 100.0, 1.0),
            Holding("b", "B", 0.0, 0.0, 50.0, 1.0),
            Holding("c", "C", 4000.0, 40.0, 100.0, 1.0),
        ]
        self.weights = {"b": 60.0, "c": 40.0}

    def test_sells_now_and_buys_in_six_monthly_instalments(self):
        plan = plan_transition(
            self.holdings,
            0.0,
            0.0,
            self.weights,
            START,
            Schedule(6, "monthly"),
            Schedule(0),
        )
        self.assertEqual(plan.total, 10000)
        self.assertEqual(len(plan.steps), 6)
        first = plan.steps[0]
        self.assertEqual(first.date, START.isoformat())
        self.assertEqual([o.side for o in first.orders], ["sell", "buy"])
        self.assertEqual(first.orders[0].quantity, 60)
        self.assertEqual(
            sum(o.quantity for s in plan.steps for o in s.orders if o.card_id == "b"),
            120,
        )
        self.assertEqual(
            [o.quantity for s in plan.steps for o in s.orders if o.card_id == "b"],
            [20] * 6,
        )
        self.assertAlmostEqual(plan.cash_after, 0)
        self.assertGreaterEqual(plan.min_cash, 0)
        self.assertIsNone(plan.min_cash_date)

    def test_buying_before_selling_shows_the_negative_balance(self):
        plan = plan_transition(
            self.holdings,
            0.0,
            0.0,
            self.weights,
            START,
            Schedule(0),
            Schedule(6, "monthly"),
        )
        self.assertAlmostEqual(plan.min_cash, -5000)
        self.assertEqual(plan.min_cash_date, START)
        self.assertAlmostEqual(plan.cash_after, 0)

    def test_cash_and_contribution_are_part_of_what_is_divided(self):
        plan = plan_transition(
            self.holdings,
            1000.0,
            1000.0,
            {"b": 60.0, "c": 40.0},
            START,
            Schedule(0),
            Schedule(0),
        )
        self.assertEqual(plan.total, 12000)
        trades = {t.holding.key: t for t in plan.trades}
        self.assertEqual(trades["b"].quantity, 144)
        self.assertEqual(trades["c"].quantity, 8)
        self.assertEqual(trades["c"].side, "buy")

    def test_every_weight_needs_its_holding(self):
        with self.assertRaises(ValueError):
            plan_transition([], 0, 0, {"x": 100}, START, Schedule(0), Schedule(0))
