"""Rendimenti a scadenza confrontati con quelli pubblicati da simpletoolsforinvestors.

Prezzi del file di fine giornata del 27/10/2026, regolamento 29/10/2026. Il sito
arrotonda al centesimo di punto: la tolleranza è quella.
"""

import unittest
from datetime import date

from app.services.bond_math import cash_flows, issue_discount, yields

TRADE = date(2026, 10, 27)

#: ISIN: (scheda, prezzo, lordo, netto, netto senza imposta sulla plus, duration)
BONDS = {
    "IT0005668238": (
        {
            "coupon_rate": 4.65,
            "coupon_frequency": "semiannual",
            "maturity_date": "2055-10-01",
            "issue_date": "2025-09-09",
            "issue_price": 99.56,
        },
        94.84,
        5.05,
        4.42,
        4.43,
        15.02,
    ),
    "IT0005657330": (
        {
            "coupon_rate": 2.1,
            "coupon_frequency": "semiannual",
            "maturity_date": "2027-08-26",
            "issue_date": "2025-06-27",
            "issue_price": 99.99,
        },
        99.178,
        3.14,
        2.75,
        2.87,
        0.79,
    ),
    "XS2434895558": (
        {
            "coupon_rate": 2.125,
            "coupon_frequency": "annual",
            "maturity_date": "2028-03-07",
            "issue_date": "2022-02-07",
            "issue_price": 99.942,
        },
        97.76,
        3.84,
        3.36,
        3.57,
        1.29,
    ),
    "FR001400XLW2": (
        {
            "coupon_rate": 2.4,
            "coupon_frequency": "annual",
            "maturity_date": "2028-09-24",
            "issue_date": "2025-02-25",
            "issue_price": 99.41,
        },
        97.64,
        3.70,
        3.24,
        3.38,
        1.81,
    ),
    "ES0000012J15": (
        {
            "coupon_rate": 0,
            "coupon_frequency": "annual",
            "maturity_date": "2027-01-31",
            "issue_date": "2021-10-26",
            "issue_price": 100.475,
        },
        99.284,
        2.83,
        2.47,
        2.83,
        0.25,
    ),
}


def bond(terms: dict) -> dict:
    return {"instrument_type": "bond", "day_count_convention": "ACT/ACT", **terms}


class YieldTests(unittest.TestCase):
    def test_the_published_yields_of_five_bonds(self) -> None:
        for isin, (terms, price, gross, net, no_gain, duration) in BONDS.items():
            with self.subTest(isin=isin):
                result = yields(bond(terms), price, TRADE, tax_rate=12.5)
                self.assertEqual(result.settlement_date, "2026-10-29")
                self.assertAlmostEqual(result.gross * 100, gross, delta=0.011)
                self.assertAlmostEqual(result.net * 100, net, delta=0.011)
                self.assertAlmostEqual(
                    result.net_without_gain_tax * 100, no_gain, delta=0.011
                )
                self.assertAlmostEqual(result.modified_duration, duration, delta=0.011)

    def test_without_a_tax_rate_only_the_gross(self) -> None:
        terms = BONDS["IT0005657330"][0]
        result = yields(bond(terms), 99.178, TRADE, tax_rate=None)
        self.assertIsNone(result.net)
        self.assertAlmostEqual(result.gross * 100, 3.14, delta=0.011)

    def test_not_enough_terms_no_yield(self) -> None:
        terms = dict(BONDS["IT0005657330"][0], coupon_frequency=None)
        self.assertIsNone(yields(bond(terms), 99, TRADE, tax_rate=12.5))
        self.assertIsNone(
            yields(
                bond({"coupon_rate": 2, "coupon_frequency": "annual"}), 99, TRADE, 12.5
            )
        )
        # Un titolo che scade prima del regolamento non ha più flussi.
        expired = dict(BONDS["IT0005657330"][0], maturity_date="2026-10-28")
        self.assertIsNone(yields(bond(expired), 99, TRADE, tax_rate=12.5))


class IssueDiscountTests(unittest.TestCase):
    def test_linear_between_issue_and_maturity(self) -> None:
        # Il sito accredita 3,45 € di ritenuta su 10.000 di nominale al
        # 29/10/2026: 12,5% di 27,6 €, cioè 0,276 per 100.
        terms = bond(BONDS["FR001400XLW2"][0])
        self.assertAlmostEqual(
            issue_discount(terms, date(2026, 10, 29)) * 100 * 0.125, 3.45, delta=0.01
        )
        self.assertAlmostEqual(issue_discount(terms, date(2030, 1, 1)), 0.59)
        self.assertEqual(issue_discount(terms, date(2020, 1, 1)), 0)

    def test_none_above_par_and_unknown_without_issue_terms(self) -> None:
        self.assertEqual(
            issue_discount(bond(BONDS["ES0000012J15"][0]), date(2026, 10, 29)), 0
        )
        unknown = dict(BONDS["FR001400XLW2"][0], issue_price=None)
        self.assertIsNone(issue_discount(bond(unknown), date(2026, 10, 29)))

    def test_net_flows_return_the_withholding_on_accrued_and_discount(self) -> None:
        terms = bond(BONDS["IT0005668238"][0])
        gross = cash_flows(terms, 94.84, date(2026, 10, 29))
        net = cash_flows(terms, 94.84, date(2026, 10, 29), tax_rate=12.5)
        # Su 10.000: rateo lordo 35,77, ritenuta restituita 4,47 e credito
        # sullo scarto 0,21, come nei flussi del sito.
        self.assertAlmostEqual((gross[0][1] + 94.84) * -100, 35.77, delta=0.01)
        self.assertAlmostEqual((net[0][1] - gross[0][1]) * 100, 4.47 + 0.21, delta=0.02)
        self.assertEqual(len(gross), 60)


if __name__ == "__main__":
    unittest.main()
