import unittest
from datetime import date

from pydantic import ValidationError

from _factor_support import FIXTURES, french_zip, metadata
from app.schemas.factors import FactorImportRequest
from app.services.errors import ServiceError
from app.services.factors.data import (
    parse_csv,
    parse_ecb,
    parse_french,
    validate_observations,
)
from app.services.factors.sources import builtin_series


class FactorParserTests(unittest.TestCase):
    def test_french_real_headers_and_annual_section(self):
        data = parse_french(french_zip())
        self.assertEqual(set(data), {"Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"})
        self.assertEqual(len(data["Mkt-RF"]), 3)
        self.assertEqual(data["Mkt-RF"][0].date, date(1990, 7, 31))
        self.assertAlmostEqual(data["Mkt-RF"][0].value, 0.0125)
        self.assertAlmostEqual(data["RF"][0].value, 0.0010)
        momentum = parse_french(french_zip("french-momentum.csv"), momentum=True)
        self.assertAlmostEqual(momentum["WML"][0].value, 0.0075)

    def test_french_missing_sentinels_are_not_losses(self):
        content = ",Mkt-RF,SMB,HML,RMW,CMA,RF\n202501,-99.99,-999,0,1,2,0.3\n"
        data = parse_french(french_zip(text=content))
        self.assertIsNone(data["Mkt-RF"][0].value)
        self.assertIsNone(data["SMB"][0].value)
        self.assertEqual(data["HML"][0].value, 0)

    def test_provider_html_malformed_rows_and_wrong_units_fail(self):
        for blob in [
            b"<html>maintenance</html>",
            french_zip(text=",Mkt-RF,SMB,HML,RMW,CMA,RF\n202501,1,2\n"),
        ]:
            with self.assertRaises(ServiceError):
                parse_french(blob)
        payload = (FIXTURES / "ecb-estr.csv").read_bytes()
        with self.assertRaises(ServiceError):
            parse_ecb(payload.replace(b",IX,0", b",PC,0"))
        with self.assertRaises(ServiceError):
            parse_ecb(payload.replace(b"2019-10-01", b"2018-10-01"))

    def test_ecb_index_handles_negative_interest_without_percent_conversion(self):
        points = validate_observations(
            builtin_series()[0].metadata,
            parse_ecb((FIXTURES / "ecb-estr.csv").read_bytes()),
        )
        self.assertEqual(points[0].value, 100)
        self.assertLess(points[1].value, 100)
        self.assertAlmostEqual(points[1].value / points[0].value - 1, -0.000025)

    def test_csv_percent_decimal_comma_missing_and_sorted(self):
        request = FactorImportRequest(
            metadata=metadata(),
            delimiter=";",
            decimal_separator=",",
            csv_text="\ufeffdate;value\n2025-03;NA\n2025-01;1,5\n2025-02;-2\n",
        )
        points = parse_csv(request)
        self.assertEqual(points[0].date.isoformat(), "2025-01-31")
        self.assertEqual([p.value for p in points], [0.015, -0.02, None])

    def test_csv_invalid_and_ambiguous_data_rejected(self):
        for text in [
            "date,value\n2025-01,1\n2025-01-31,2",
            "date,value\n2025-02-31,1",
            "date,value\n2025-01,NaN",
            "date,value\n2025-01,1e999",
            "date,value\n2025-01,1.000,00",
            "date,value\n2025-01,1,5",
            "date,value\n2025-01,",
            "date,value\n2025-01-15,1",
            "date,value\n2999-01,1",
            "date,price\n2025-01,1",
        ]:
            with self.subTest(text=text), self.assertRaises(ServiceError):
                parse_csv(FactorImportRequest(metadata=metadata(), csv_text=text))

    def test_metadata_rejects_misleading_units_and_hedging(self):
        for changes in [
            {"kind": "risk_free_index"},
            {"unit": "basis_points"},
            {"currency": "euro"},
            {"hedging": "hedged"},
            {"hedge_currency": "EUR"},
            {"source": " "},
            {"source_url": "javascript:alert(1)"},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                metadata(**changes)
