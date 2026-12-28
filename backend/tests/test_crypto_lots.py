"""Il motore LIFO delle cripto (giro C7): una storia per regola di docs/technical/cripto.md §5.2.

Il motore e' puro: anagrafica, operazioni e strati di apertura entrano come
dizionari, i prezzi da una funzione. Nessun database.
"""

from __future__ import annotations

import unittest
from decimal import Decimal

from app.services.crypto import lots, tax

D = Decimal
ASSETS = {
    "eur": {"id": "eur", "symbol": "EUR", "kind": "fiat", "fiat_currency": "EUR"},
    "btc": {"id": "btc", "symbol": "BTC", "kind": "coin"},
    "eth": {"id": "eth", "symbol": "ETH", "kind": "coin"},
    "wst": {"id": "wst", "symbol": "wstETH", "kind": "liquid_staking"},
    "usdc": {
        "id": "usdc",
        "symbol": "USDC",
        "kind": "stablecoin",
        "swap_relevant_from": "2024-06-30",
    },
    "eurc": {
        "id": "eurc",
        "symbol": "EURC",
        "kind": "stablecoin",
        "emt_euro": True,
        "swap_relevant_from": "1970-01-01",
    },
    "air": {"id": "air", "symbol": "AIR", "kind": "token"},
}
PRICES = {"eth": D(2000), "wst": D(2400), "usdc": D("0.9"), "btc": D(50000)}


def leg(asset, quantity, role, venue="v", **extra):
    return {
        "asset_id": asset,
        "quantity": str(quantity),
        "role": role,
        "venue_id": venue,
        **extra,
    }


class Story:
    def __init__(self):
        self.operations = []
        self.opening = []
        self.start = None

    def op(self, kind, at, *legs, **fields):
        self.operations.append(
            {
                "id": f"op{len(self.operations) + 1}",
                "kind": kind,
                "at": at,
                "legs": list(legs),
                **fields,
            }
        )
        return self.operations[-1]["id"]

    def buy(self, at, asset, quantity, euro, fee_eur=None, fee_crypto=None):
        legs = [leg("eur", -euro, "out"), leg(asset, quantity, "in")]
        if fee_eur:
            legs.append(leg("eur", -fee_eur, "fee"))
        if fee_crypto:
            legs.append(leg(asset, -D(str(fee_crypto)), "fee"))
        return self.op("buy", at, *legs)

    def run(self, prices=PRICES):
        from app.services.crypto.operations import swap_relevant_on

        return lots.run(
            assets=ASSETS,
            operations=self.operations,
            opening_lots=self.opening,
            start=self.start,
            price=lambda asset_id, at: prices.get(asset_id),
            relevant_on=lambda asset, at: bool(asset) and swap_relevant_on(asset, at),
        )


def effect(outcome, operation_id):
    return next(e for e in outcome.effects if e.operation_id == operation_id)


def stack(outcome, asset):
    return [(lot.quantity, lot.cost) for lot in outcome.lots.get(asset, [])]


def balanced(test, outcome):
    """Il costo entrato e' negli strati, realizzato, uscito o senza quantita'."""
    open_cost = sum((lot.cost for s in outcome.lots.values() for lot in s), D(0))
    realized = sum(
        (
            e.cost_basis
            for e in outcome.effects
            if e.result is not None and not e.excluded
        ),
        D(0),
    )
    exited = sum((e.cost_exited for e in outcome.effects), D(0))
    orphan = sum(outcome.orphan_cost.values(), D(0))
    test.assertAlmostEqual(
        outcome.cost_entered, open_cost + realized + exited + orphan, places=12
    )


class EngineTests(unittest.TestCase):
    def test_two_buys_and_a_sale_take_the_newest_first(self):
        s = Story()
        s.buy("2024-01-10T10:00:00Z", "btc", "1", 30000, fee_eur=10)
        s.buy("2024-02-10T10:00:00Z", "btc", "1", 40000)
        sale = s.op(
            "sell",
            "2024-03-10T10:00:00Z",
            leg("btc", "-1.5", "out"),
            leg("eur", 75000, "in"),
        )
        out = s.run()
        e = effect(out, sale)
        # LIFO: tutto il secondo (40.000) e meta' del primo (15.005).
        self.assertEqual(e.cost_basis, D(55005))
        self.assertEqual(e.result, D(19995))
        self.assertEqual(stack(out, "btc"), [(D("0.5"), D(15005))])
        balanced(self, out)

    def test_a_swap_not_relevant_moves_the_cost_and_dates_the_lot(self):
        s = Story()
        s.buy("2024-01-10T10:00:00Z", "eth", "2", 3000)
        swap = s.op(
            "swap",
            "2024-05-01T10:00:00Z",
            leg("eth", "-2", "out"),
            leg("wst", "1.6", "in"),
            leg("eth", "-0.01", "fee"),
        )
        out = s.run()
        e = effect(out, swap)
        self.assertFalse(e.relevant)
        self.assertIsNone(e.result)
        lot = out.lots["wst"][0]
        self.assertEqual(
            (lot.quantity, lot.cost, lot.acquired_at),
            (D("1.6"), D(3000), "2024-05-01T10:00:00Z"),
        )
        # La commissione nello stesso asset ceduto e' consumata con lui: ETH oltre gli strati.
        self.assertEqual(out.short, {"eth": D("0.01")})
        balanced(self, out)

    def test_a_fee_in_crypto_keeps_the_cost_on_the_newest_lot(self):
        s = Story()
        s.buy("2024-01-10T10:00:00Z", "eth", "1", 1000)
        s.buy("2024-01-11T10:00:00Z", "eth", "1", 2000, fee_crypto="0.1")
        s.op(
            "transfer",
            "2024-01-12T10:00:00Z",
            leg("eth", "-1", "out", "a"),
            leg("eth", "1", "in", "b"),
            leg("eth", "-0.01", "fee", "a"),
        )
        out = s.run()
        # Strato pieno di costo, quantita' netta (R5); la commissione del trasferimento
        # consuma 0,01 e il suo costo torna sullo stesso strato.
        self.assertEqual(stack(out, "eth"), [(D(1), D(1000)), (D("0.89"), D(2000))])
        balanced(self, out)

    def test_an_asset_emptied_by_fees_keeps_its_cost_aside(self):
        s = Story()
        s.buy("2024-01-10T10:00:00Z", "eth", "0.01", 20)
        s.op("fee", "2024-01-12T10:00:00Z", leg("eth", "-0.01", "fee"))
        out = s.run()
        self.assertEqual(out.lots, {})
        self.assertEqual(out.orphan_cost, {"eth": D(20)})
        balanced(self, out)

    def test_opening_lots_have_their_date_and_earlier_operations_do_not_count(self):
        s = Story()
        s.start = "2022-12-31T23:00:00Z"
        s.opening = [
            {
                "asset_id": "btc",
                "quantity": "1",
                "cost_eur": "20000",
                "acquired_at": "2022-12-30T23:00:00Z",
                "source_ref": "UT1",
            }
        ]
        s.buy(
            "2022-06-01T10:00:00Z", "btc", "1", 30000
        )  # gia' nello strato di apertura
        s.buy("2023-02-01T10:00:00Z", "btc", "1", 22000)
        sale = s.op(
            "sell",
            "2023-03-01T10:00:00Z",
            leg("btc", "-1.5", "out"),
            leg("eur", 36000, "in"),
        )
        out = s.run()
        self.assertEqual(effect(out, sale).cost_basis, D(32000))
        self.assertEqual(stack(out, "btc"), [(D("0.5"), D(10000))])
        self.assertEqual(len(out.effects), 2)
        balanced(self, out)

    def test_rewards_declared_not_declared_and_excluded(self):
        s = Story()
        declared = s.op(
            "reward",
            "2023-04-01T10:00:00Z",
            leg("eth", "0.1", "in"),
            eur_value=150,
            declared=True,
        )
        silent = s.op(
            "reward",
            "2025-04-01T10:00:00Z",
            leg("eth", "0.1", "in"),
            eur_value=200,
            declared=False,
        )
        excluded = s.op(
            "reward",
            "2026-04-01T10:00:00Z",
            leg("eth", "0.1", "in"),
            eur_value=250,
            declared=True,
            tax_exclusion={"reason": "airdrop di poco"},
        )
        missing = s.op(
            "reward", "2026-05-01T10:00:00Z", leg("eth", "0.1", "in"), declared=True
        )
        out = s.run()
        self.assertEqual(effect(out, declared).income, D(150))
        self.assertIsNone(effect(out, silent).income)
        self.assertIsNone(effect(out, excluded).income)
        self.assertEqual(
            [lot.cost for lot in out.lots["eth"]], [D(150), D(0), D(0), D(0)]
        )
        self.assertTrue(
            any("value_missing" in w for w in effect(out, missing).warnings)
        )
        balanced(self, out)

    def test_adjustments_with_cost_and_the_two_ways_out(self):
        s = Story()
        s.buy("2024-01-10T10:00:00Z", "eth", "1", 1000)
        s.op(
            "adjustment",
            "2024-02-01T10:00:00Z",
            leg("eth", "0.5", "in", cost_eur="300"),
            reason="trovato",
        )
        keep = s.op(
            "adjustment",
            "2024-03-01T10:00:00Z",
            leg("eth", "-0.25", "out"),
            reason="polvere",
        )
        exits = s.op(
            "adjustment",
            "2024-04-01T10:00:00Z",
            leg("eth", "-0.25", "out"),
            adjustment_cost="exits",
            reason="perso",
        )
        out = s.run()
        self.assertEqual(effect(out, keep).cost_exited, D(0))
        # La seconda consuma l'ultimo strato (0,25 rimasti, tutto il suo costo).
        self.assertEqual(effect(out, exits).cost_exited, D(300))
        self.assertEqual(stack(out, "eth"), [(D(1), D(1000))])
        balanced(self, out)

    def test_a_cost_adjustment_spreads_by_quantity_and_never_below_zero(self):
        """M14: stessa quota per unita'; in meno uno strato si ferma a zero."""
        s = Story()
        s.buy("2024-01-10T10:00:00Z", "eth", "1", 1000)
        s.buy("2024-02-10T10:00:00Z", "eth", "3", 300)
        up = s.op(
            "adjustment",
            "2024-03-01T10:00:00Z",
            leg("eth", "0", "in", cost_eur="400"),
            subtype="cost",
            reason="concordato col commercialista",
        )
        out = s.run()
        self.assertEqual(stack(out, "eth"), [(D(1), D(1100)), (D(3), D(600))])
        self.assertEqual(effect(out, up).cost_shift[0]["eur"], D(400))
        balanced(self, out)
        # In meno: 1.200 su 4 unita' sono 300 a testa, ma il secondo strato ne ha
        # 600 per 3 unita' e scende a zero; il resto lo da' il primo.
        down = s.op(
            "adjustment",
            "2024-04-01T10:00:00Z",
            leg("eth", "0", "in", cost_eur="-1200"),
            subtype="cost",
            reason="riallineamento",
        )
        out = s.run()
        self.assertEqual(stack(out, "eth"), [(D(1), D(500)), (D(3), D(0))])
        self.assertEqual(effect(out, down).cost_exited, D(1200))
        balanced(self, out)
        # Oltre il costo di tutti gli strati si ferma, con un avviso.
        beyond = s.op(
            "adjustment",
            "2024-05-01T10:00:00Z",
            leg("eth", "0", "in", cost_eur="-900"),
            subtype="cost",
            reason="troppo",
        )
        out = s.run()
        self.assertEqual(effect(out, beyond).cost_exited, D(500))
        self.assertTrue(
            any(
                w.startswith("crypto.cost_beyond_lots")
                for w in effect(out, beyond).warnings
            )
        )
        balanced(self, out)

    def test_a_cost_adjustment_moves_cost_between_assets(self):
        s = Story()
        s.buy("2024-01-10T10:00:00Z", "eth", "1", 1000)
        s.buy("2024-01-10T11:00:00Z", "btc", "1", 500)
        s.op(
            "adjustment",
            "2024-03-01T10:00:00Z",
            leg("eth", "0", "in", cost_eur="-200"),
            leg("btc", "0", "in", cost_eur="200"),
            subtype="cost",
            reason="costo attribuito all'asset sbagliato",
        )
        out = s.run()
        self.assertEqual(stack(out, "eth"), [(D(1), D(800))])
        self.assertEqual(stack(out, "btc"), [(D(1), D(700))])
        self.assertEqual(effect(out, out.effects[-1].operation_id).cost_exited, D(0))
        balanced(self, out)

    def test_a_scam_exits_with_its_cost_or_counts_as_a_loss(self):
        s = Story()
        s.buy("2024-04-01T10:00:00Z", "usdc", "100", 93)
        plain = s.op(
            "spend", "2024-04-05T20:51:00Z", leg("usdc", "-35", "out"), reason="truffa"
        )
        loss = s.op(
            "spend",
            "2024-04-06T07:53:00Z",
            leg("usdc", "-40", "out"),
            reason="truffa",
            as_loss=True,
        )
        out = s.run()
        self.assertEqual(effect(out, plain).cost_exited, D("32.55"))
        self.assertIsNone(effect(out, plain).result)
        self.assertEqual(effect(out, loss).result, D("-37.2"))
        balanced(self, out)

    def test_selling_beyond_the_lots_costs_zero_but_rounding_is_tolerated(self):
        s = Story()
        s.buy("2024-01-10T10:00:00Z", "eth", "1", 1000)
        over = s.op(
            "sell",
            "2024-02-01T10:00:00Z",
            leg("eth", "-1.5", "out"),
            leg("eur", 3000, "in"),
        )
        s.buy("2024-03-10T10:00:00Z", "btc", "0.3", 9000)
        dust = s.op(
            "sell",
            "2024-04-01T10:00:00Z",
            leg("btc", "-0.30000000000001", "out"),
            leg("eur", 12000, "in"),
        )
        out = s.run()
        e = effect(out, over)
        self.assertEqual((e.cost_basis, e.result), (D(1000), D(2000)))
        self.assertTrue(any("lots_short" in w for w in e.warnings))
        self.assertEqual(effect(out, dust).warnings, [])
        self.assertEqual(out.short, {"eth": D("0.5")})

    def test_a_swap_to_usdc_is_relevant_only_from_june_2024(self):
        s = Story()
        s.op(
            "reward",
            "2024-01-01T10:00:00Z",
            leg("air", "1000", "in"),
            eur_value=0,
            declared=False,
        )
        before = s.op(
            "swap",
            "2024-06-29T10:00:00Z",
            leg("air", "-400", "out"),
            leg("usdc", "40", "in"),
        )
        after = s.op(
            "swap",
            "2024-06-30T10:00:00Z",
            leg("air", "-600", "out"),
            leg("usdc", "60", "in"),
        )
        forced = s.op(
            "swap",
            "2024-07-01T10:00:00Z",
            leg("usdc", "-10", "out"),
            leg("eth", "0.005", "in"),
            relevance="yes",
            relevance_note="scelta",
        )
        out = s.run()
        self.assertFalse(effect(out, before).relevant)
        e = effect(out, after)
        self.assertTrue(e.relevant)
        # Corrispettivo al prezzo del giorno dell'asset ricevuto: 60 x 0,9.
        self.assertEqual((e.proceeds, e.result), (D(54), D(54)))
        self.assertEqual(
            out.lots["usdc"][-1].cost, D(45)
        )  # nato al corrispettivo, poi 10 ceduti
        self.assertTrue(effect(out, forced).relevant)
        balanced(self, out)

    def test_a_payment_in_crypto_is_a_disposal_at_its_value(self):
        s = Story()
        s.buy("2026-01-10T10:00:00Z", "eth", "1", 2000)
        pay = s.op(
            "sell",
            "2026-07-14T10:00:00Z",
            leg("eth", "-0.01", "out"),
            subtype="payment",
            eur_value=25,
        )
        out = s.run()
        e = effect(out, pay)
        self.assertEqual((e.proceeds, e.cost_basis, e.result), (D(25), D(20), D(5)))

    def test_an_excluded_sale_has_no_result_and_its_cost_leaves(self):
        s = Story()
        s.buy("2026-01-10T10:00:00Z", "eth", "1", 2000)
        sale = s.op(
            "sell",
            "2026-02-10T10:00:00Z",
            leg("eth", "-0.5", "out"),
            leg("eur", 1500, "in"),
            tax_exclusion={"reason": "piccola"},
        )
        out = s.run()
        e = effect(out, sale)
        self.assertIsNone(e.result)
        self.assertEqual(e.cost_exited, D(1000))
        self.assertEqual(stack(out, "eth"), [(D("0.5"), D(1000))])
        balanced(self, out)

    def test_several_received_assets_share_the_cost(self):
        s = Story()
        s.buy("2023-01-10T10:00:00Z", "eth", "1", 1000)
        s.buy("2023-01-10T11:00:00Z", "usdc", "10", 9)
        given = s.op(
            "swap",
            "2023-03-11T10:00:00Z",
            leg("eth", "-1", "out"),
            leg("wst", "0.5", "in", cost_eur="700"),
            leg("btc", "0.001", "in", cost_eur="300"),
        )
        by_value = s.op(
            "swap",
            "2023-04-11T10:00:00Z",
            leg("usdc", "-10", "out"),
            leg("eth", "0.001", "in"),
            leg("wst", "0.001", "in"),
        )
        out = s.run()
        self.assertEqual(
            [c["cost"] for c in effect(out, given).created], [D(700), D(300)]
        )
        # Per controvalore: 2 € e 2,40 € del giorno, su 9 € di costo.
        costs = [c["cost"] for c in effect(out, by_value).created]
        self.assertAlmostEqual(costs[0], D(9) * 2 / D("4.4"), places=12)
        balanced(self, out)


class YearTests(unittest.TestCase):
    def years(self, story):
        return {row["year"]: row for row in tax._years(story.run(), {})}

    def test_lots_against_the_registry(self):
        """Strati e registro: tornano entro i decimali dell'Excel, o il perche'."""
        self.assertEqual(tax._match(D("1"), D("1.0000000000001"), D(0)), "ok")
        self.assertEqual(tax._match(D("0.5"), D(0), D("0.5")), "short")
        self.assertEqual(tax._match(D(0), D("0.03"), D(0)), "unbacked")
        self.assertEqual(tax._match(D("0.2"), D(0), D(0)), "differs")
        # Prelievi da una pool oltre il deposito, prima dell'inizio del calcolo.
        self.assertEqual(tax._match(D(0), D("-0.276516"), D(0)), "negative")

    def test_pool_shares_come_from_the_deposits(self):
        operations = {
            "d": {
                "subtype": "pool_deposit",
                "legs": [leg("eth", -1, "out"), leg("lp", 5, "in")],
            },
            "w": {
                "subtype": "pool_withdrawal",
                "legs": [leg("lp", -5, "out"), leg("eth", 1, "in")],
            },
        }
        self.assertEqual(tax._pool_shares({"operations": operations}), {"lp"})

    def test_the_2024_threshold_and_none_in_2025(self):
        s = Story()
        s.buy("2024-01-10T10:00:00Z", "btc", "1", 30000)
        s.op(
            "sell",
            "2024-05-10T10:00:00Z",
            leg("btc", "-0.1", "out"),
            leg("eur", 4500, "in"),
        )
        s.op(
            "sell",
            "2025-05-10T10:00:00Z",
            leg("btc", "-0.1", "out"),
            leg("eur", 4500, "in"),
        )
        years = self.years(s)
        self.assertFalse(years[2024]["threshold_passed"])  # 1.500 € sotto i 2.000
        self.assertEqual(years[2024]["tax_estimate_eur"], 0)
        self.assertTrue(years[2025]["threshold_passed"])
        self.assertEqual(years[2025]["tax_estimate_eur"], 390.0)  # 1.500 x 26%

    def test_a_loss_is_carried_four_years_and_used(self):
        s = Story()
        s.buy("2025-01-10T10:00:00Z", "btc", "1", 50000)
        s.op(
            "sell",
            "2025-05-10T10:00:00Z",
            leg("btc", "-0.5", "out"),
            leg("eur", 20000, "in"),
        )
        s.op(
            "sell",
            "2028-05-10T10:00:00Z",
            leg("btc", "-0.5", "out"),
            leg("eur", 26000, "in"),
        )
        years = self.years(s)
        self.assertEqual(
            years[2025]["carried_left"],
            [{"from_year": 2025, "until_year": 2029, "eur": 5000.0}],
        )
        self.assertEqual(years[2028]["carried_used_eur"], 1000.0)
        self.assertEqual(years[2028]["tax_estimate_eur"], 0)
        self.assertEqual(years[2028]["carried_left"][0]["eur"], 4000.0)

    def test_from_2026_the_rate_is_33_and_euro_tokens_26(self):
        s = Story()
        s.buy("2026-01-10T10:00:00Z", "btc", "1", 50000)
        s.buy("2026-01-10T11:00:00Z", "eurc", "1000", 1000)
        s.op(
            "sell",
            "2026-05-10T10:00:00Z",
            leg("btc", "-0.1", "out"),
            leg("eur", 6000, "in"),
        )
        s.op(
            "sell",
            "2026-06-10T10:00:00Z",
            leg("eurc", "-1000", "out"),
            leg("eur", 1100, "in"),
        )
        s.op("reward", "2026-07-01T10:00:00Z", leg("eth", "0.1", "in"), eur_value=100)
        years = self.years(s)
        # 1.000 x 33% + 100 x 26% (EURC) + 100 di proventi x 33%.
        self.assertEqual(years[2026]["tax_estimate_eur"], 389.0)


if __name__ == "__main__":
    unittest.main()
