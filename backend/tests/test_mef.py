import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from app.services.mef import DOCUMENTS, MefDataError, MefDataService, parse_document

TEXT = (Path(__file__).parent / "fixtures/mef-20240131.txt").read_text()


class MefTests(unittest.TestCase):
    def test_sample_rows_and_footnotes(self):
        index = parse_document(TEXT, DOCUMENTS[0])
        self.assertEqual(len(index), 8)
        btp = index["IT0005514473"]
        self.assertEqual(btp["maturity_date"], "2026-01-15")
        self.assertEqual(btp["coupon_rate"], 3.5)
        self.assertEqual(btp["coupon_frequency"], "semiannual")
        self.assertEqual(btp["currency"], "EUR")
        self.assertEqual(btp["issuer_type"], "government")
        self.assertEqual(btp["raw_sources"]["mef"]["as_of"], "2024-01-31")
        self.assertNotIn("IT0005332835", index)
        for isin in ("IT0005332827", "IT0005428617", "XS0253994809"):
            self.assertNotIn("coupon_rate", index[isin])
            self.assertTrue(index[isin]["raw_sources"]["mef"]["warnings"])
        self.assertEqual(index["IT0005529752"]["coupon_rate"], 0)
        self.assertEqual(index["IT0000366804"]["coupon_rate"], 0)

    def test_invalid_and_conflicting_rows_are_not_indexed(self):
        original = TEXT.splitlines()[1]
        for altered in (
            original.replace("5514473", "5514474"),
            original.replace("15/01/2026", "31/02/2026"),
        ):
            self.assertEqual(parse_document(altered, DOCUMENTS[0]), {})
        self.assertEqual(
            parse_document(
                original + "\n" + original.replace("3,500", "4,500"), DOCUMENTS[0]
            ),
            {},
        )

    def test_index_reused_and_returned_profiles_do_not_mutate_cache(self):
        service = MefDataService()
        with patch.object(
            service, "_download", return_value=parse_document(TEXT, DOCUMENTS[0])
        ) as download:
            first = service.fetch_profile("it0005514473")
            first["raw_sources"].clear()
            second = service.fetch_profile("IT0005514473")
            self.assertIn("mef", second["raw_sources"])
            self.assertEqual(service.fetch_profile("IT0005425233"), {})
            download.assert_called_once()

    def test_failed_download_is_retryable_and_distinct_from_not_found(self):
        service = MefDataService()
        with patch(
            "app.services.mef.requests.get", side_effect=requests.ConnectionError
        ):
            with self.assertRaises(MefDataError):
                service.fetch_profile("IT0005514473")
        page = Mock()
        page.extract_text.return_value = TEXT
        with (
            patch("app.services.mef.requests.get", return_value=Mock(content=b"pdf")),
            patch("app.services.mef.PdfReader", return_value=Mock(pages=[page])),
        ):
            self.assertEqual(service.fetch_profile("IT0005514473")["coupon_rate"], 3.5)

    def test_unrecognizable_document_is_not_a_successful_empty_index(self):
        page = Mock()
        page.extract_text.return_value = "pagina di errore"
        with (
            patch("app.services.mef.requests.get", return_value=Mock(content=b"pdf")),
            patch("app.services.mef.PdfReader", return_value=Mock(pages=[page])),
        ):
            with self.assertRaises(MefDataError):
                MefDataService().fetch_profile("IT0005514473")
