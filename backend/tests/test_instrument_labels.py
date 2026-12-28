"""Etichette brevi per la legenda: ticker dove esiste, nome accorciato altrove."""

from __future__ import annotations

import unittest

from app.services.instrument_labels import abbreviate_name, legend_label


class AbbreviateNameTests(unittest.TestCase):
    def test_strips_issuer_and_wrapper(self) -> None:
        self.assertEqual(
            abbreviate_name("iShares Core MSCI World UCITS ETF USD (Acc)"),
            "Core MSCI World",
        )

    def test_strips_vanguard_and_class(self) -> None:
        self.assertEqual(
            abbreviate_name("Vanguard S&P 500 UCITS ETF (USD) Accumulating"),
            "S&P 500",
        )

    def test_a_generic_name_is_left_alone(self) -> None:
        self.assertEqual(
            abbreviate_name("Portafoglio Pensione"), "Portafoglio Pensione"
        )

    def test_a_long_name_is_truncated_with_ellipsis(self) -> None:
        result = abbreviate_name("Fondo Azionario Internazionale Molto Lungo Davvero")
        self.assertLessEqual(len(result), 25)
        self.assertTrue(result.endswith("…"))

    def test_empty_stays_empty(self) -> None:
        self.assertEqual(abbreviate_name(None), "")
        self.assertEqual(abbreviate_name("   "), "")


class LegendLabelTests(unittest.TestCase):
    def test_an_etf_uses_its_ticker(self) -> None:
        self.assertEqual(
            legend_label(
                provider="morningstar",
                symbol="IE00B4L5Y983",
                category="etf",
                ticker="SWDA",
                name="iShares Core MSCI World UCITS ETF",
            ),
            "SWDA",
        )

    def test_an_active_fund_uses_the_short_name(self) -> None:
        name = "Amundi Funds Global Equity ABC"
        label = legend_label(
            provider="morningstar",
            symbol="LU0123456789",
            category="fund",
            ticker=None,
            name=name,
        )
        self.assertEqual(label, abbreviate_name(name))
        self.assertNotEqual(label, "LU0123456789")

    def test_an_etf_without_a_ticker_falls_back_to_the_short_name(self) -> None:
        self.assertEqual(
            legend_label(
                provider="morningstar",
                symbol="IE00XXXXXXXX",
                category="etf",
                ticker=None,
                name="Xtrackers MSCI Europe UCITS ETF",
            ),
            "MSCI Europe",
        )

    def test_an_index_keeps_its_symbol(self) -> None:
        self.assertEqual(
            legend_label(
                provider="yahoo",
                symbol="^GSPC",
                category="index",
                ticker="^GSPC",
                name="S&P 500",
            ),
            "^GSPC",
        )


if __name__ == "__main__":
    unittest.main()
