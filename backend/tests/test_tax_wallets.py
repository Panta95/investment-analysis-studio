import json
import shutil
import sqlite3
import unittest
from copy import deepcopy
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import _temp
from _api_support import ApiTestCase
from app.core.config import settings
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.db.schema import init_db
from app.services.backups import BackupService
from app.services.tax.engine import LossLedger, default_profile, evaluate, replay_tax
from app.services.tax.wallets import estimated_fiscal_date, latent_results


def event(amount, rate=26, day="2026-10-19", capital=0):
    return {
        "id": "sale",
        "fiscal_date": day,
        "economic_result": Decimal(str(amount)),
        "diverse_result": Decimal(str(amount)),
        "capital_result": Decimal(str(capital)),
        "rate": rate,
    }


def trade(id, kind, qty, price, day, **extra):
    return {
        "id": id,
        "type": kind,
        "quantity": qty,
        "price": price,
        "fiscal_date": day,
        "portfolio_id": "p",
        "account_id": "a",
        "card_id": "c",
        "card_name": "Titolo",
        "instrument_type": "stock",
        "profile": {"kind": "diverse", "rate": 26},
        **extra,
    }


class TaxEngineTests(unittest.TestCase):
    def test_standard_and_reduced_rates(self):
        ledger = LossLedger([{"year": 2023, "amount": 600}])
        result = ledger.apply(event(1000))
        self.assertEqual(
            (result["used"], result["taxable_26"], result["tax"]), (600, 400, 104)
        )
        # The statutory 48.08%, as on the bank's statement, not 12.5/26.
        ledger = LossLedger([{"year": 2023, "amount": 1000}])
        self.assertEqual(ledger.apply(event(1000, 12.5))["used"], 480.80)
        self.assertEqual(ledger.apply(event(-1000, 12.5))["generated"], 480.80)
        self.assertEqual(LossLedger().apply(event(1000, 12.5))["tax"], 125)
        # 100 of losses offset 100 / 0.4808 = 207.99 of a government-bond gain.
        partial = LossLedger([{"year": 2023, "amount": 100}]).apply(event(1000, 12.5))
        self.assertEqual((partial["used"], partial["tax"]), (100, 99))

    def test_expiration_priority_and_unknown(self):
        ledger = LossLedger(
            [
                {"year": None, "amount": 100},
                {"year": 2023, "amount": 100},
                {"year": 2022, "amount": 100},
                {"year": 2021, "amount": 10},
            ]
        )
        out = ledger.apply(event(150, day="2026-12-31"))
        self.assertEqual(
            out["allocations"],
            [{"year": 2022, "amount": 100}, {"year": 2023, "amount": 50}],
        )
        self.assertEqual(ledger.expired[0]["amount"], 10)
        # The balance right after the expiry, before the event of that day.
        self.assertEqual(ledger.expired[0]["balance_after"], 300)
        ledger.expire("2028-01-01")
        self.assertEqual(ledger.total(), 100)

    def test_latent_result_sells_each_position_at_its_price(self):
        fund = {"kind": "fund", "rate": 26, "government_share": 0}
        rows = [
            trade("b", "buy", 10, 100, "2025-01-01", fees=10),
            trade("f", "buy", 5, 50, "2025-01-01", card_id="e", profile=fund),
            trade("s", "sell", 4, 120, "2025-06-01"),
        ]
        _, holdings, *_ = replay_tax(rows)
        positions = [
            {
                "portfolio_id": "p",
                "card_id": "c",
                "quantity": 6.0,
                "price": 90,
                "fx_rate": 1,
                "currency": "EUR",
            },
            {
                "portfolio_id": "p",
                "card_id": "e",
                "quantity": 5.0,
                "price": 60,
                "fx_rate": 1,
                "currency": "EUR",
            },
            {
                "portfolio_id": "p",
                "card_id": "x",
                "quantity": 1.0,
                "price": None,
                "fx_rate": 1,
                "currency": "EUR",
            },
        ]
        holdings[("p", "x")] = holdings[("p", "c")]
        latent_results(rows, holdings, positions, "2026-01-01")
        # 6 × 90 − 6 × 100 − 6 fees of purchase.
        self.assertEqual(positions[0]["latent_result_eur"], -66)
        self.assertEqual(positions[0]["latent_capital_eur"], 0)
        # A fund's gain is capital income: it does not offset losses.
        self.assertEqual(positions[1]["latent_capital_eur"], 50)
        self.assertIsNone(positions[2]["latent_result_eur"])
        # Nothing was sold for real.
        self.assertEqual(holdings[("p", "c")]["quantity"], 6)

    def test_order_does_not_recover_earlier_tax(self):
        first = LossLedger()
        self.assertEqual(first.apply(event(100))["tax"], 26)
        first.apply(event(-100))
        second = LossLedger()
        second.apply(event(-100))
        self.assertEqual(second.apply(event(100))["tax"], 0)
        self.assertEqual(first.total(), 100)
        self.assertEqual(second.total(), 0)

    def test_fund_capital_and_fees_separate(self):
        profile = {"kind": "fund", "rate": 26, "government_share": 40}
        rows = [
            trade("b", "buy", 10, 100, "2025-01-01", profile=profile, fees=10),
            trade("s", "sell", 10, 200, "2026-01-01", profile=profile, fees=5),
        ]
        events, *_ = replay_tax(rows)
        ledger = LossLedger([{"year": 2023, "amount": 600}])
        out = ledger.apply(events[0])
        self.assertEqual(out["used"], 0)
        self.assertEqual(out["capital_income"], 1000)
        self.assertEqual(out["tax"], 206)
        # 40% government share: loss and fees count at 60% + 40% x 48.08%.
        self.assertEqual(out["generated"], 11.88)
        rows[1]["price"] = 50
        events, *_ = replay_tax(rows)
        self.assertEqual(ledger.apply(events[0])["generated"], 408.04)
        for row in rows:
            row["profile"] = {"kind": "diverse", "rate": 26}
        rows[1]["price"] = 200
        events, *_ = replay_tax(rows)
        self.assertGreater(ledger.apply(events[0])["used"], 0)

    def test_loss_breakdown_partial_fund_sales_and_unicredit_example(self):
        profile = {"kind": "fund", "rate": 12.5}
        rows = [
            trade("b", "buy", 20, 100, "2025-01-01", profile=profile, fees=10),
            trade("s1", "sell", 5, 112.032, "2025-02-01", profile=profile, fees=6.95),
            trade("s2", "sell", 15, 90, "2025-03-01", profile=profile, fees=6.95),
        ]
        events, *_ = replay_tax(rows)
        first = LossLedger().apply(events[0])
        second = LossLedger().apply(events[1])
        # A fully governmental fund: fees are weighted at 48.08% like its loss.
        self.assertEqual(first["loss_components"], {"result": 0, "fees": 4.54})
        self.assertEqual(second["loss_components"], {"result": 72.12, "fees": 6.95})
        self.assertEqual(second["generated"], 79.07)
        rows[0]["fees"] = 0
        events, *_ = replay_tax(rows)
        self.assertEqual(LossLedger().apply(events[0])["generated"], 3.34)
        rows = [
            trade("b", "buy", 41, 47.91512, "2025-02-24", fees=2.95),
            trade("s", "sell", 41, 54.6, "2025-03-27", fees=2.95),
        ]
        events, *_ = replay_tax(rows)
        result = LossLedger().apply(events[0])
        self.assertEqual(result["tax"], 69.73)
        self.assertEqual(result["generated"], 0)

    def test_fund_fees_as_on_the_fineco_statement(self):
        """Come nello zainetto Fineco del 2026, con importi di fantasia.

        Il carico di un fondo esclude le commissioni, che diventano una minus a
        parte alla vendita: quota di quelle d'acquisto più quelle di vendita,
        anche quando il fondo guadagna. Sui monetari la minus da commissioni è
        ponderata come la perdita, per la quota di titoli di Stato.
        """
        equity = {"kind": "fund", "rate": 26}
        rows = [
            trade("b", "buy", 50, 20, "2026-01-16", profile=equity, fees=3),
            trade("s", "sell", 50, 16, "2026-09-23", profile=equity, fees=7),
        ]
        loss = LossLedger().apply(replay_tax(rows)[0][0])
        self.assertEqual(loss["loss_components"], {"result": 200, "fees": 10})
        # Copying the bank's book cost into the adjustment keeps the fees.
        for adjustment in ({"fiscal_cost_eur": "1000"}, {"fiscal_result_eur": "-200"}):
            rows[1]["adjustment"] = adjustment
            self.assertEqual(
                LossLedger().apply(replay_tax(rows)[0][0])["generated"], 210
            )
        money_market = {"kind": "fund", "rate": 26, "government_share": "80"}
        rows = [
            trade("b", "buy", 10, 100, "2026-08-05", profile=money_market),
            trade("s", "sell", 10, 101, "2026-08-12", profile=money_market, fees=10),
        ]
        gain = LossLedger().apply(replay_tax(rows)[0][0])
        # 10 x (20% + 80% x 48.08%).
        self.assertEqual(gain["generated"], 5.85)
        self.assertEqual(gain["capital_income"], 10)

    def test_fund_redemption_uses_the_bank_document(self):
        """Le contabili dei fondi Fineco, con importi di fantasia.

        La ritenuta è il 26% del guadagno per il LIE; la perdita entra pesata
        dal LIE, le commissioni del fondo intere. Il LIE della contabile vale per
        quel rimborso al posto del profilo, e la minus stampata prevale.
        """
        equity = {"kind": "fund", "rate": 26}
        fund = {"instrument_type": "fund", "profile": equity}
        rows = [
            trade("b", "buy", 100, 10, "2025-01-10", fees=8, **fund),
            trade("s", "sell", 10, 11, "2025-05-05", taxable_share=97.512, **fund),
        ]
        gain = LossLedger().apply(replay_tax(rows)[0][0])
        # 10 di guadagno x 26% x 97,512%; 0,80 di commissioni d'acquisto intere.
        self.assertEqual(gain["tax"], 2.54)
        self.assertEqual(gain["generated"], 0.80)
        self.assertEqual(gain["source"], "documento")
        self.assertEqual(gain["taxable_share"], 97.512)
        # Su un ETF le commissioni restano pesate come la perdita.
        etf = [{**r, "instrument_type": "etf"} for r in rows]
        self.assertEqual(LossLedger().apply(replay_tax(etf)[0][0])["generated"], 0.78)

        rows = [
            trade("b", "buy", 100, 10, "2025-01-10", fees=16, **fund),
            trade("s", "sell", 100, 9.5, "2025-05-05", taxable_share=52.4, **fund),
        ]
        loss = LossLedger().apply(replay_tax(rows)[0][0])
        # 50 di perdita x 52,4% + 16 di commissioni.
        self.assertEqual(loss["generated"], 42.20)
        self.assertEqual(loss["loss_components"], {"result": 26.20, "fees": 16})
        self.assertEqual(loss["tax"], 0)
        # La minus della banca prevale sul calcolo, anche se differisce.
        rows[1]["generated_loss"] = 42.18
        printed = LossLedger().apply(replay_tax(rows)[0][0])
        self.assertEqual(printed["generated"], 42.18)
        self.assertEqual(printed["loss_components"], {"result": 26.18, "fees": 16})
        # Un risultato rettificato a mano prevale sulla contabile.
        rows[1]["adjustment"] = {"fiscal_result_eur": "-40"}
        adjusted = LossLedger().apply(replay_tax(rows)[0][0])
        self.assertEqual(adjusted["generated"], 36.96)  # 40 x 52,4% + 16

    def test_fund_income_with_the_document_share(self):
        fund = {"kind": "fund", "rate": 26, "income_kind": "capital"}
        row = {
            **trade("d", "dividend", None, None, "2025-11-26", profile=fund),
            "amount": 1000,
            "instrument_type": "fund",
            "taxable_share": 61.25,
        }
        income = LossLedger().apply(replay_tax([row])[0][0])
        self.assertEqual(income["tax"], 159.25)  # 1000 x 26% x 61,25%
        del row["taxable_share"]
        self.assertEqual(LossLedger().apply(replay_tax([row])[0][0])["tax"], 260)

    def test_snapshot_end_of_day_and_simulation_same_day(self):
        rows = [
            trade("b", "buy", 20, 100, "2025-01-01"),
            trade("s", "sell", 10, 200, "2026-10-19"),
        ]
        snapshot = [{"as_of": "2026-10-19", "buckets": [{"year": 2023, "amount": 600}]}]
        state, *_ = evaluate(rows, snapshot, "2026-10-19")
        self.assertEqual(state["balance"], 600)
        self.assertEqual(state["events"], [])
        rows.append(
            trade(
                "simulation-0",
                "sell",
                10,
                200,
                "2026-10-19",
                simulated=True,
                created_at="z",
            )
        )
        state, *_ = evaluate(rows, snapshot, "2026-10-19")
        self.assertEqual(state["balance"], 0)
        self.assertEqual(state["events"][0]["tax"], 104)

    def test_manual_trades_settle_two_business_days_later(self):
        # A loss sold on 30 December settles in January: it belongs to the new
        # year and expires a year later than the trade date would suggest.
        # 1 January is a TARGET2 holiday: the value date is the 2nd.
        day, source = estimated_fiscal_date(
            {"type": "sell", "trade_date": "2024-12-30"}
        )
        self.assertEqual((day, source), ("2025-01-02", "regolamento (stima)"))
        self.assertEqual(
            estimated_fiscal_date({"type": "dividend", "trade_date": "2024-12-30"}),
            ("2024-12-30", "operazione"),
        )
        rows = [
            trade("b", "buy", 10, 100, "2024-06-05"),
            trade("s", "sell", 10, 50, day),
        ]
        state, *_ = evaluate(rows, [], "2029-12-31", confirmed_zero=True)
        self.assertEqual(
            state["buckets"],
            [{"year": 2025, "amount": 500, "expires_on": "2029-12-31"}],
        )

    def test_foreign_currency_without_exchange_rate_is_incomplete(self):
        rows = [
            trade("b", "buy", 10, 100, "2025-01-01", currency="USD"),
            trade("s", "sell", 10, 120, "2026-01-01", currency="USD", fx_rate="0.9"),
        ]
        _events, _, _, warnings, incomplete = replay_tax(rows)
        self.assertTrue(incomplete)
        self.assertIn("USD registrata con cambio 1", warnings[0])
        rows[0]["fx_rate"] = "0.92"
        self.assertFalse(replay_tax(rows)[4])

    def test_fund_capital_income_adjustment_is_part_of_the_result(self):
        profile = {"kind": "fund", "rate": 26}
        rows = [
            trade("b", "buy", 10, 100, "2025-01-01", profile=profile),
            trade(
                "s",
                "sell",
                10,
                90,
                "2026-01-01",
                profile=profile,
                adjustment={"capital_income_eur": "10"},
            ),
        ]
        event = replay_tax(rows)[0][0]
        self.assertEqual((event["diverse_result"], event["capital_result"]), (-110, 10))

    def test_etc_and_etn_default_to_diverse_income(self):
        # A gold ETC's gain absorbs losses; an ETF's does not.
        for name in ("Invesco Physical Gold ETC", "WisdomTree Copper ETN"):
            self.assertEqual(
                default_profile({"instrument_type": "etf", "name": name})["kind"],
                "diverse",
            )
        self.assertEqual(
            default_profile(
                {"instrument_type": "etf", "name": "Vanguard FTSE All-World"}
            )["kind"],
            "fund",
        )
        self.assertEqual(
            default_profile(
                {"instrument_type": "etf", "name": "Retco", "quote_type": "ETC"}
            )["kind"],
            "diverse",
        )
        # ETP nel nome, o emesse da Jersey, Regno Unito, Svizzera senza dirlo.
        for card in (
            {"name": "21Shares Bitcoin ETP", "isin": "CH0454664001"},
            {"name": "WisdomTree Copper", "isin": "GB00B15KXQ89"},
            {"name": "WisdomTree Physical Bitcoin", "isin": "GB00BJYDH287"},
        ):
            self.assertEqual(
                default_profile({"instrument_type": "etf", **card})["kind"],
                "diverse",
                card,
            )
        for card in (
            {"name": "VanEck Gold Miners UCITS ETF", "isin": "IE00BQQP9F84"},
            {"name": "VanEck Defense ETF A USD Acc", "isin": "IE000YYE6WK5"},
        ):
            self.assertEqual(
                default_profile({"instrument_type": "etf", **card})["kind"], "fund"
            )

    def test_account_pool_and_separate_accounts(self):
        rows = [
            trade("b1", "buy", 10, 100, "2025-01-01"),
            trade("b2", "buy", 10, 200, "2025-01-01", portfolio_id="p2"),
            trade("s", "sell", 10, 200, "2026-01-01"),
        ]
        self.assertEqual(replay_tax(rows)[0][0]["diverse_result"], 500)
        rows[1]["account_id"] = "other"
        self.assertEqual(replay_tax(rows)[0][0]["diverse_result"], 1000)

    def test_fx_split_transfer_and_bond_dirty(self):
        rows = [
            trade("b", "transfer_in", 10, 100, "2025-01-01", fx_rate="0.9"),
            trade("split", "split", None, None, "2025-02-01", split_ratio=2),
            trade("s", "sell", 10, 60, "2026-01-01", fx_rate="0.8", fees=2),
        ]
        self.assertEqual(replay_tax(rows)[0][0]["diverse_result"], 28)
        bond = dict(instrument_type="bond", quotation_mode="dirty")
        rows = [
            trade("b", "buy", 1000, 101, "2025-01-01", accrued_interest=10, **bond),
            trade("s", "sell", 1000, 105, "2026-01-01", accrued_interest=20, **bond),
        ]
        self.assertEqual(replay_tax(rows)[0][0]["diverse_result"], 30)
        rows[1]["adjustment"] = {"fiscal_result_eur": "12.34"}
        self.assertEqual(replay_tax(rows)[0][0]["diverse_result"], Decimal("12.34"))

    def test_adjusted_result_excludes_the_declared_capital_income(self):
        """Il risultato rettificato e' la sola plus/minus, come la separa la banca.

        BTP comprato a 9.700 e rimborsato a 10.000: 300 di guadagno, di cui 100 di
        scarto di emissione (capitale). Si scrive 200 nel risultato e 100 nel
        reddito di capitale; i 100 non si tolgono di nuovo dai 200.
        """
        rows = [
            trade("b", "buy", 100, 97, "2025-01-01"),
            trade("s", "sell", 100, 100, "2026-01-01"),
        ]
        rows[1]["adjustment"] = {"capital_income_eur": "100"}
        automatic = replay_tax(rows)[0][0]
        rows[1]["adjustment"] = {
            "fiscal_result_eur": "200",
            "capital_income_eur": "100",
        }
        adjusted = replay_tax(rows)[0][0]
        for event in (automatic, adjusted):
            self.assertEqual(event["diverse_result"], 200)
            self.assertEqual(event["capital_result"], 100)

    def test_issue_discount_follows_the_lots_sold(self):
        bond = dict(instrument_type="bond", profile={"kind": "diverse", "rate": 12.5})
        rows = [
            trade(
                "b1", "buy", 1000, 99, "2025-01-01", issue_discount_eur="0.40", **bond
            ),
            trade(
                "b2", "buy", 1000, 99, "2025-06-01", issue_discount_eur="0.80", **bond
            ),
            trade(
                "s", "sell", 1000, 100, "2026-01-01", issue_discount_eur="1.50", **bond
            ),
        ]
        event = replay_tax(rows)[0][0]
        # Half of the 1.20 bought: 1.50 - 0.60.
        self.assertEqual(
            (event["capital_result"], event["source"]), (Decimal("0.90"), "documento")
        )
        self.assertEqual(event["diverse_result"], Decimal("9.10"))
        del rows[0]["issue_discount_eur"]
        event = replay_tax(rows)[0][0]
        self.assertEqual((event["capital_result"], event["source"]), (0, "stimato"))
        self.assertIn("acquisto non viene da una contabile", event["warnings"][-1])


class TaxWalletApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.card = insert_instrument_card(
            {
                "primary_identifier": "TAX",
                "primary_identifier_type": "ticker",
                "instrument_type": "stock",
                "name": "Tax stock",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )["id"]
        self.portfolio = self.client.post(
            "/api/portfolios", json={"name": "Reale fiscale", "kind": "real"}
        ).json()["id"]
        r = self.client.post(
            f"/api/portfolios/{self.portfolio}/transactions",
            json={
                "card_id": self.card,
                "type": "buy",
                "trade_date": "2025-01-01",
                "quantity": 20,
                "price": 100,
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.buy = r.json()
        self.values = {
            "name": "Fineco",
            "portfolio_ids": [self.portfolio],
            "snapshots": [
                {"as_of": "2026-10-19", "buckets": [{"year": 2023, "amount": "600.00"}]}
            ],
        }
        r = self.client.post("/api/tax-wallets", json=self.values)
        self.assertEqual(r.status_code, 200, r.text)
        self.wallet = r.json()
        self.url = f"/api/tax-wallets/{self.wallet['id']}"
        self.inputs = {
            "as_of": "2026-10-19",
            "sales": [
                {
                    "portfolio_id": self.portfolio,
                    "card_id": self.card,
                    "quantity": 10,
                    "price": 200,
                    "fiscal_date": "2026-10-19",
                }
            ],
        }

    def test_every_loss_needs_its_year_of_origin(self):
        values = {
            **self.values,
            "snapshots": [
                {"as_of": "2026-10-19", "buckets": [{"year": None, "amount": "600"}]}
            ],
        }
        r = self.client.put(self.url, json={**values, "expected_revision": 1})
        self.assertEqual(r.status_code, 422)
        self.assertIn("anno di origine", r.text)
        self.assertIn("19/10/2026", r.text)

    def test_a_legacy_reading_without_year_is_computed_until_fixed(self):
        legacy = {
            **self.values,
            "snapshots": [
                {"as_of": "2026-10-19", "buckets": [{"year": None, "amount": "600"}]}
            ],
        }
        with get_connection() as c:
            stored = json.loads(
                c.execute("SELECT values_json FROM tax_wallets").fetchone()[0]
            )
            stored["snapshots"] = legacy["snapshots"]
            c.execute("UPDATE tax_wallets SET values_json=?", (json.dumps(stored),))
            c.commit()
        r = self.client.get(self.url + "?as_of=2026-10-19")
        self.assertEqual(r.status_code, 200, r.text)
        state = r.json()["state"]
        self.assertEqual(state["balance"], 600)
        self.assertTrue(any("senza anno" in w for w in state["warnings"]))
        unchanged = self.client.put(self.url, json={**legacy, "expected_revision": 1})
        self.assertEqual(unchanged.status_code, 422)
        fixed = self.client.put(self.url, json={**self.values, "expected_revision": 1})
        self.assertEqual(fixed.status_code, 200, fixed.text)
        self.assertEqual(fixed.json()["revision"], 2)

    def simulate(self, inputs=None):
        r = self.client.post(self.url + "/simulate", json=inputs or self.inputs)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_simulation_readonly_and_scenario_staleness(self):
        with get_connection() as c:
            original = list(c.iterdump())
        out = self.simulate()
        self.assertEqual(out["totals"]["tax"], 104)
        with get_connection() as c:
            self.assertEqual(list(c.iterdump()), original)
        payload = {
            "name": "Vendita",
            "inputs": self.inputs,
            "source_fingerprint": out["source_fingerprint"],
        }
        r = self.client.post(self.url + "/scenarios", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        self.assertEqual(r.json()["result"]["totals"]["tax"], 104)
        self.client.patch(
            f"/api/portfolios/{self.portfolio}/transactions/{self.buy['id']}",
            json={"price": 110},
        )
        scenarios = self.client.get(self.url + "/scenarios").json()
        self.assertTrue(scenarios[0]["stale"])
        self.assertEqual(scenarios[0]["result"]["totals"]["tax"], 104)
        self.assertEqual(
            self.client.post(self.url + "/scenarios", json=payload).status_code, 409
        )
        self.assertEqual(
            self.client.delete(
                self.url + f"/scenarios/{sid}?expected_revision=99"
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.delete(
                self.url + f"/scenarios/{sid}?expected_revision=1"
            ).status_code,
            204,
        )

    def test_validation_ownership_and_conflicts(self):
        self.assertEqual(
            self.client.post("/api/tax-wallets", json=self.values).status_code, 409
        )
        bad = deepcopy(self.inputs)
        bad["sales"] *= 3
        self.assertEqual(
            self.client.post(self.url + "/simulate", json=bad).status_code, 400
        )
        bad = deepcopy(self.inputs)
        bad["sales"][0]["portfolio_id"] = "other"
        self.assertEqual(
            self.client.post(self.url + "/simulate", json=bad).status_code, 400
        )
        for field, value in [
            ("quantity", 0),
            ("price", "NaN"),
            ("fx_rate", 0),
            ("fees_eur", -1),
        ]:
            bad = deepcopy(self.inputs)
            bad["sales"][0][field] = value
            self.assertEqual(
                self.client.post(self.url + "/simulate", json=bad).status_code, 422
            )
        r = self.client.put(
            self.url, json={**self.values, "name": "Changed", "expected_revision": 1}
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            self.client.put(
                self.url, json={**self.values, "expected_revision": 1}
            ).status_code,
            409,
        )
        with get_connection() as c:
            c.execute("UPDATE tax_wallets SET user_id='nonexistent' WHERE 0")
        self.assertEqual(
            self.client.get("/api/tax-wallets/nonexistent").status_code, 404
        )

    def test_reconstruction_and_manual_checkpoint(self):
        self.values["snapshots"][0]["as_of"] = "2026-10-18"
        self.client.put(self.url, json={**self.values, "expected_revision": 1})
        r = self.client.post(
            f"/api/portfolios/{self.portfolio}/transactions",
            json={
                "card_id": self.card,
                "type": "sell",
                "trade_date": "2026-10-19",
                "quantity": 10,
                "price": 200,
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        # Sold on Monday 19, settled on Wednesday 21: the loss is used then.
        r = self.client.post(self.url + "/reconstruct", json={"as_of": "2026-10-20"})
        self.assertEqual(r.json()["balance"], 600)
        r = self.client.post(self.url + "/reconstruct", json={"as_of": "2026-10-21"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["balance"], 0)
        read = self.client.get(self.url + "?as_of=2026-10-18")
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.json()["state"]["balance"], 600)
        self.assertEqual(read.json()["positions"][0]["quantity"], 20)
        r = self.client.post(self.url + "/reconstruct", json={"as_of": "2026-01-01"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post(
            self.url + "/reconstruct",
            json={"as_of": "2026-01-01", "confirmed_zero": True},
        )
        self.assertEqual(r.status_code, 200, r.text)

    def test_actual_user_isolation_and_delete_permissions(self):
        self.switch_to_new_user("other", "password-sicura", role="member")
        self.assertEqual(self.client.get("/api/tax-wallets").json(), [])
        for method, path, body in [
            ("GET", self.url, None),
            ("GET", self.url + "/scenarios", None),
            ("POST", self.url + "/simulate", self.inputs),
            ("PUT", self.url, {**self.values, "expected_revision": 1}),
            ("POST", "/api/tax-wallets", self.values),
        ]:
            r = self.client.request(method, path, json=body)
            self.assertEqual(r.status_code, 404, r.text)
        own = self.client.post("/api/tax-wallets", json={"name": "Personale"}).json()
        self.assertEqual(
            self.client.delete(
                f"/api/tax-wallets/{own['id']}?expected_revision=1"
            ).status_code,
            403,
        )

    def test_adjustments_follow_undo_and_redo_without_touching_checkpoint(self):
        sale = self.client.post(
            f"/api/portfolios/{self.portfolio}/transactions",
            json={
                "card_id": self.card,
                "type": "sell",
                "trade_date": "2026-10-19",
                "quantity": 10,
                "price": 200,
            },
        ).json()
        values = deepcopy(self.values)
        values["snapshots"][0]["as_of"] = "2026-10-18"
        values["adjustments"] = {
            sale["id"]: {"fiscal_result_eur": "800", "sequence": 2}
        }
        r = self.client.put(self.url, json={**values, "expected_revision": 1})
        self.assertEqual(r.status_code, 200, r.text)

        def state():
            # The sale of Monday 19 settles on Wednesday 21.
            return self.client.get(self.url + "?as_of=2026-10-21").json()

        self.assertEqual(state()["state"]["events"][0]["tax"], 52)
        # Fiscal settings now have their own undo action. Delete the sale after
        # saving its adjustment to exercise transaction undo/redo independently.
        removed = self.client.delete(
            f"/api/portfolios/{self.portfolio}/transactions/{sale['id']}"
        )
        self.assertEqual(removed.status_code, 204, removed.text)
        for direction, balance, events in [("undo", 0, 1), ("redo", 600, 0)]:
            history = self.client.get("/api/history").json()
            r = self.client.post(
                f"/api/history/{direction}",
                json={
                    "expected_revision": history["revision"],
                    "action_id": history[f"{direction}_action"]["id"],
                },
                headers={"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(r.status_code, 200, r.text)
            current = state()
            self.assertEqual(current["state"]["balance"], balance)
            self.assertEqual(len(current["state"]["events"]), events)
            self.assertEqual(
                current["wallet"]["snapshots"][0]["buckets"][0]["amount"], "600.00"
            )
            self.assertIn(sale["id"], current["wallet"]["adjustments"])

    def test_imported_settlement_date_and_override_precedence(self):
        with patch(
            "app.services.tax.wallets.imported_value_dates",
            return_value={self.buy["id"]: {"2025-01-03"}},
        ):
            result = self.client.get(self.url).json()
            self.assertEqual(result["transactions"][0]["fiscal_date"], "2025-01-03")
            self.assertEqual(result["transactions"][0]["date_source"], "documento")
            r = self.client.put(
                self.url,
                json={
                    **self.values,
                    "expected_revision": 1,
                    "adjustments": {self.buy["id"]: {"fiscal_date": "2025-01-04"}},
                },
            )
            self.assertEqual(r.status_code, 200, r.text)
            result = self.client.get(self.url).json()
            self.assertEqual(result["transactions"][0]["fiscal_date"], "2025-01-04")
            self.assertEqual(result["transactions"][0]["date_source"], "rettificata")

    def test_unknown_profile_is_partial_and_new_loss_expires(self):
        r = self.client.put(
            self.url,
            json={
                **self.values,
                "expected_revision": 1,
                "profiles": {self.card: {"kind": "unsupported"}},
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        result = self.simulate()
        self.assertTrue(result["incomplete"])
        self.assertEqual(result["sales"], [])
        self.assertTrue(result["after"]["warnings"])
        self.client.put(
            self.url,
            json={
                **self.values,
                "expected_revision": 2,
                "profiles": {self.card: {"kind": "diverse", "rate": "12.5"}},
            },
        )
        inputs = deepcopy(self.inputs)
        inputs["sales"][0]["price"] = 50
        result = self.simulate(inputs)
        bucket = next(b for b in result["after"]["buckets"] if b["year"] == 2026)
        self.assertEqual(bucket["amount"], 240.40)  # 500 x 48.08%
        self.assertEqual(bucket["expires_on"], "2030-12-31")

    def test_backup_restore(self):
        out = self.simulate()
        self.client.post(
            self.url + "/scenarios",
            json={
                "name": "Conservato",
                "inputs": self.inputs,
                "source_fingerprint": out["source_fingerprint"],
            },
        )
        backup = BackupService().create()
        with sqlite3.connect(settings.data_dir / "backups" / backup.filename) as c:
            self.assertEqual(
                c.execute("SELECT count(*) FROM tax_wallets").fetchone()[0], 1
            )
            self.assertEqual(
                c.execute("SELECT count(*) FROM tax_scenarios").fetchone()[0], 1
            )
            self.assertEqual(
                json.loads(
                    c.execute("SELECT values_json FROM tax_wallets").fetchone()[0]
                )["snapshots"],
                self.wallet["snapshots"],
            )
        restored_db = self.test_dir / "restored.sqlite3"
        shutil.copy2(settings.data_dir / "backups" / backup.filename, restored_db)
        with _temp.overridden_settings(db_path=restored_db):
            init_db()
            restored = self.client.get(self.url + "?as_of=2026-10-19")
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertEqual(restored.json()["state"]["balance"], 600)
            saved = self.client.get(self.url + "/scenarios").json()
            self.assertEqual(saved[0]["result"]["totals"]["tax"], 104)
