"""Giro C8: l'imposta sul valore e il prospetto per contenitore, sul calcolo puro.

Una storia per regola (docs/technical/cripto.md §6): contenitore
posseduto dal 1° gennaio, aperto in corso d'anno dalla prima cripto (non dagli
euro), svuotato prima della fine, bollo trattenuto dall'intermediario con il suo
pagamento l'anno dopo, valore iniziale dal dichiarato, euro e quote di pool fuori
dal valore, asset senza prezzo, stima dell'anno in corso.
"""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from app.services.crypto import value_tax

D = Decimal

ASSETS = {
    "eur": {"id": "eur", "symbol": "EUR", "kind": "fiat", "fiat_currency": "EUR"},
    "btc": {"id": "btc", "symbol": "BTC", "kind": "coin"},
    "eth": {"id": "eth", "symbol": "ETH", "kind": "coin"},
    "lp": {"id": "lp", "symbol": "LP", "kind": "token"},
    "dust": {"id": "dust", "symbol": "DUST", "kind": "token"},
}
VENUES = {
    "ledger-btc": {
        "id": "ledger-btc",
        "name": "Ledger · BTC",
        "tax_container": "Ledger",
    },
    "ledger-evm": {
        "id": "ledger-evm",
        "name": "Ledger · EVM",
        "tax_container": "Ledger",
    },
    "ex": {"id": "ex", "name": "Exchange", "tax_container": None},
    "bin": {
        "id": "bin",
        "name": "Binance",
        "tax_container": "Binance",
        "stamp_duty_paid": True,
    },
}
PRICES = {"btc": D(50000), "eth": D(2000), "lp": D(10)}


def leg(venue: str, asset: str, quantity: str, role: str | None = None) -> dict:
    sign = D(quantity)
    return {
        "venue_id": venue,
        "asset_id": asset,
        "quantity": quantity,
        "role": role or ("in" if sign > 0 else "out"),
    }


def op(at: str, kind: str, *legs: dict, **extra) -> dict:
    return {"id": f"{at}-{kind}", "at": at, "kind": kind, "legs": list(legs), **extra}


def run(
    operations,
    *,
    years,
    declared=None,
    today=date(2027, 2, 1),
    prices=None,
    venues=None,
):
    prices = PRICES if prices is None else prices

    def price_on(asset, day):
        return prices.get(asset["id"])

    def price_now(asset):
        return prices.get(asset["id"], None) and prices[asset["id"]] * 2

    return value_tax.compute(
        operations=operations,
        venues=VENUES if venues is None else venues,
        assets=ASSETS,
        years=years,
        declared=declared or {},
        today=today,
        price_on=price_on,
        price_now=price_now,
    )


def rows(result, year):
    return {row["container"]: row for row in result[year]["rows"]}


class ContainerHistoryTests(unittest.TestCase):
    """Il contenitore cambia dal 1° gennaio: gli anni prima restano com'erano."""

    OPERATIONS = (
        op(
            "2024-06-01T10:00:00Z",
            "buy",
            leg("ledger-btc", "eur", "-1000"),
            leg("ledger-btc", "btc", "0.02"),
        ),
        op(
            "2024-07-01T10:00:00Z",
            "transfer",
            leg("ledger-btc", "btc", "-0.01"),
            leg("ledger-evm", "btc", "0.01"),
        ),
    )

    def split(self, container="Ledger EVM"):
        venues = {key: dict(value) for key, value in VENUES.items()}
        venues["ledger-evm"]["container_history"] = [
            {"from_year": 2026, "container": container}
        ]
        return venues

    def test_container_of_follows_the_last_change_up_to_the_year(self):
        venue = self.split()["ledger-evm"]
        self.assertEqual(value_tax.container_of(venue, 2025), "Ledger")
        self.assertEqual(value_tax.container_of(venue, 2026), "Ledger EVM")
        self.assertEqual(value_tax.container_of(venue, 2030), "Ledger EVM")
        self.assertEqual(value_tax.container_of(venue), "Ledger")
        alone = self.split(container=None)["ledger-evm"]
        self.assertEqual(value_tax.container_of(alone, 2026), "Ledger · EVM")

    def test_a_split_leaves_the_years_before_and_opens_two_rows_in_january(self):
        declared = {
            2025: {
                "data": {"containers": [{"container": "Ledger", "final_value": 9999}]}
            }
        }
        before = run(list(self.OPERATIONS), years=[2024, 2025, 2026], declared=declared)
        after = run(
            list(self.OPERATIONS),
            years=[2024, 2025, 2026],
            declared=declared,
            venues=self.split(),
        )
        for year in (2024, 2025):
            self.assertEqual(after[year], before[year])

        split = rows(after, 2026)
        self.assertEqual(set(split), {"Ledger", "Ledger EVM"})
        for name, venue in (("Ledger", "ledger-btc"), ("Ledger EVM", "ledger-evm")):
            row = split[name]
            self.assertTrue(row["held_from_start"], name)
            self.assertEqual(row["days"], 365)
            self.assertEqual(row["final_eur"], 500.0)
            self.assertEqual(row["venue_ids"], [venue])
            # Il dichiarato 2025 era di tutto Ledger: non vale per i pezzi.
            self.assertEqual(row["previous_source"], "regrouped")
            self.assertEqual(row["previous_final_eur"], 500.0)
        # Senza cambi il valore iniziale viene dal dichiarato, come prima.
        self.assertEqual(rows(before, 2026)["Ledger"]["previous_final_eur"], 9999.0)
        self.assertEqual(
            sum(r["tax_eur"] for r in split.values()),
            rows(before, 2026)["Ledger"]["tax_eur"],
        )


class ValueTaxTests(unittest.TestCase):
    def test_a_container_held_since_january_pays_the_whole_year(self):
        result = run(
            [
                op(
                    "2024-06-01T10:00:00Z",
                    "buy",
                    leg("ledger-btc", "eur", "-1000"),
                    leg("ledger-btc", "btc", "0.02"),
                ),
                op(
                    "2024-07-01T10:00:00Z",
                    "transfer",
                    leg("ledger-btc", "btc", "-0.01"),
                    leg("ledger-evm", "btc", "0.01"),
                ),
            ],
            years=[2024, 2025],
        )
        ledger = rows(result, 2025)["Ledger"]
        self.assertTrue(ledger["held_from_start"])
        self.assertEqual((ledger["days"], ledger["year_days"]), (365, 365))
        self.assertEqual(ledger["final_eur"], 1000.0)
        self.assertEqual(ledger["tax_eur"], 2.0)
        self.assertEqual(ledger["due_eur"], 2.0)
        self.assertEqual(sorted(ledger["venue_ids"]), ["ledger-btc", "ledger-evm"])

    def test_a_new_container_counts_from_the_first_crypto_not_from_the_euros(self):
        result = run(
            [
                op("2024-03-01T10:00:00Z", "transfer", leg("ex", "eur", "500")),
                op(
                    "2024-11-01T10:00:00Z",
                    "buy",
                    leg("ex", "eur", "-500"),
                    leg("ex", "btc", "0.01"),
                ),
            ],
            years=[2024],
        )
        exchange = rows(result, 2024)["Exchange"]
        self.assertEqual(exchange["start_day"], "2024-11-01")
        self.assertEqual(exchange["days"], 61)  # 1/11-31/12, anno bisestile
        self.assertEqual(exchange["final_eur"], 500.0)
        self.assertEqual(exchange["tax_eur"], round(500 * 0.002 * 61 / 366, 2))
        self.assertEqual(exchange["invested_eur"], 500.0)
        self.assertEqual(exchange["initial_eur"], 500.0)

    def test_an_emptied_container_stops_on_its_last_day_with_that_value(self):
        result = run(
            [
                op(
                    "2023-05-01T10:00:00Z",
                    "buy",
                    leg("ex", "eur", "-300"),
                    leg("ex", "eth", "0.5"),
                ),
                op(
                    "2024-04-10T10:00:00Z",
                    "transfer",
                    leg("ex", "eth", "-0.5"),
                    leg("ledger-evm", "eth", "0.5"),
                ),
            ],
            years=[2023, 2024],
        )
        exchange = rows(result, 2024)["Exchange"]
        self.assertTrue(exchange["emptied"])
        self.assertEqual(exchange["end_day"], "2024-04-10")
        self.assertEqual(exchange["days"], 101)
        self.assertEqual(exchange["final_eur"], 1000.0)  # 0,5 ETH quel giorno
        # Il Ledger si apre il giorno in cui arriva l'ETH.
        self.assertEqual(rows(result, 2024)["Ledger"]["start_day"], "2024-04-10")

    def test_the_withheld_stamp_duty_and_its_payment_the_year_after(self):
        result = run(
            [
                op(
                    "2024-01-10T10:00:00Z",
                    "buy",
                    leg("bin", "eur", "-2000"),
                    leg("bin", "btc", "0.04"),
                ),
                op(
                    "2025-01-07T10:00:00Z",
                    "fee",
                    leg("bin", "eur", "-4", "fee"),
                    reason="imposta di bollo trattenuta",
                ),
                op(
                    "2025-01-08T10:00:00Z",
                    "fee",
                    leg("bin", "eur", "-1", "fee"),
                    reason="recupero",
                ),
            ],
            years=[2024, 2025],
        )
        binance = rows(result, 2024)["Binance"]
        self.assertTrue(binance["withheld"])
        self.assertEqual(binance["withheld_eur"], binance["tax_eur"])
        self.assertEqual(binance["due_eur"], 0.0)
        self.assertEqual([p["eur"] for p in binance["payments"]], [4.0])
        self.assertEqual(result[2024]["totals"]["due_eur"], 0.0)

    def test_the_initial_value_starts_from_the_declared_final_value(self):
        declared = {
            2024: {
                "status": "closed",
                "origin": "excel",
                "data": {
                    "containers": [
                        {
                            "container": "Ledger",
                            "final_value": "1234.6",
                            "stamp_duty": "2.47",
                        }
                    ]
                },
            }
        }
        result = run(
            [
                op(
                    "2024-02-01T10:00:00Z",
                    "buy",
                    leg("ledger-btc", "eur", "-1000"),
                    leg("ledger-btc", "btc", "0.02"),
                ),
                op(
                    "2025-02-01T10:00:00Z",
                    "buy",
                    leg("ledger-btc", "eur", "-300"),
                    leg("ledger-btc", "btc", "0.006"),
                ),
            ],
            years=[2024, 2025],
            declared=declared,
        )
        ledger = rows(result, 2025)["Ledger"]
        self.assertEqual(
            (ledger["previous_final_eur"], ledger["previous_source"]),
            (1235.0, "declared"),
        )
        self.assertEqual(ledger["initial_eur"], 1535.0)
        self.assertEqual(rows(result, 2024)["Ledger"]["declared"]["final_eur"], 1235.0)
        self.assertEqual(result[2024]["declared_totals"]["tax_eur"], 2.47)

    def test_euros_pool_shares_and_unpriced_assets_stay_out_of_the_value(self):
        result = run(
            [
                op(
                    "2024-02-01T10:00:00Z",
                    "buy",
                    leg("ex", "eur", "-1000"),
                    leg("ex", "eth", "0.5"),
                    leg("ex", "dust", "7"),
                ),
                op(
                    "2024-03-01T10:00:00Z",
                    "swap",
                    leg("ex", "eth", "-0.25"),
                    leg("ex", "lp", "3"),
                    subtype="pool_deposit",
                ),
            ],
            years=[2024],
        )
        exchange = rows(result, 2024)["Exchange"]
        self.assertEqual(exchange["final_eur"], 500.0)  # 0,25 ETH, senza LP ne' euro
        self.assertEqual(exchange["unpriced"], ["DUST"])
        self.assertIn("DUST", result[2024]["warnings"][0])

    def test_the_current_year_is_an_estimate_at_todays_prices(self):
        result = run(
            [
                op(
                    "2026-02-01T10:00:00Z",
                    "buy",
                    leg("ex", "eur", "-1000"),
                    leg("ex", "btc", "0.01"),
                ),
            ],
            years=[2026],
            today=date(2026, 11, 15),
        )
        self.assertTrue(result[2026]["estimate"])
        exchange = rows(result, 2026)["Exchange"]
        self.assertEqual(exchange["final_eur"], 1000.0)  # prezzo di oggi, il doppio
        self.assertEqual(exchange["end_day"], "2026-12-31")

    def test_rounding_to_the_euro_before_the_rate(self):
        self.assertEqual(value_tax.round_euro(D("1234.5")), D(1235))
        self.assertEqual(value_tax.round_euro(D("1234.49")), D(1234))


if __name__ == "__main__":
    unittest.main()
