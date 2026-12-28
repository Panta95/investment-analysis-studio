"""Anagrafica delle obbligazioni da simpletoolsforinvestors, senza rete.

Le tabelle HTML e i flussi sono costruiti per il test. Mantengono ISIN e
caratteristiche utili a distinguere i due titoli.
"""

import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

import requests

from app.services.simpletools import (
    SimpleToolsDataError,
    SimpleToolsDataService,
    SimpleToolsNotFoundError,
    cashflow_index,
)

FIXTURES = Path(__file__).parent / "fixtures/simpletools"
CASHFLOWS = """securityid;isincode;description;eventtype;eventdescription;eventdate;eventamount;
1844174;FR001400XLW2;Demo A;Taxes;Rettifica;01/01/2026;5;
1844174;FR001400XLW2;Demo A;Capital;Rimborso;24/09/2028;10000;
7999;ES0000012J15;Demo B;Capital;Commissioni;01/01/2026;5;
7999;ES0000012J15;Demo B;Capital;Rimborso;31/01/2027;10000;
"""
DOWNLOADS = (
    "<a style='color: tomato' href='./data/export/0C79.csv'>Unlisted bonds</a>"
    "<a style='color: tomato' href='./data/export/ABCDEF12.csv.zip'>Cashflow</a>"
)


def zipped(text: str) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("ABCDEF12.csv", text)
    return buffer.getvalue()


def response(text: str = "", content: bytes = b"", status: int = 200) -> Mock:
    return Mock(status_code=status, text=text, content=content or text.encode())


class SiteDouble:
    """Il sito: pagina dei download, zip dei flussi, pagine di dettaglio."""

    def __init__(self, pages: dict[str, str] | None = None) -> None:
        self.calls: list[str] = []
        self.pages = pages or {
            "1844174": (FIXTURES / "details-FR001400XLW2.html").read_text(),
            "7999": (FIXTURES / "details-ES0000012J15.html").read_text(),
        }

    def __call__(self, url: str, **_kwargs) -> Mock:
        self.calls.append(url)
        if url.endswith("documentivari.php"):
            return response(DOWNLOADS)
        if url.endswith("data/export/ABCDEF12.csv.zip"):
            return response(content=zipped(CASHFLOWS))
        bond_id = url.split("bondid=")[1].split("&")[0]
        return response(self.pages[bond_id])


class SimpleToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.site = SiteDouble()
        self.enterContext(
            patch("app.services.simpletools.requests.get", side_effect=self.site)
        )
        self.service = SimpleToolsDataService()

    def test_the_issue_date_is_the_first_auction_not_the_accrual_start(self) -> None:
        # L'elenco CSV del sito dà 24/09/2024, la data da cui matura la cedola;
        # per lo scarto conta l'emissione vera, quella della pagina.
        profile = self.service.fetch_profile("FR001400XLW2")
        self.assertEqual(profile["issue_date"], "2025-02-25")
        self.assertEqual(profile["issue_price"], 99.41)
        self.assertEqual(profile["redemption_price"], 100.0)
        self.assertEqual(profile["maturity_date"], "2028-09-24")
        self.assertEqual(profile["coupon_rate"], 2.4)
        self.assertEqual(profile["coupon_frequency"], "annual")
        self.assertEqual(profile["min_lot"], 1.0)
        self.assertEqual(profile["currency"], "EUR")
        self.assertEqual(profile["day_count_convention"], "ACT/ACT")
        self.assertEqual(profile["issuer_type"], "government")
        raw = profile["raw_sources"]["simpletools"]
        self.assertEqual(raw["bond_id"], "1844174")
        self.assertIsNone(raw["discount_convention"])
        self.assertEqual(raw["tax_rate"], 12.5)
        self.assertEqual(raw["bond_type"], "Titolo con piano cedolare standard")

    def test_a_zero_coupon_issued_above_par(self) -> None:
        profile = self.service.fetch_profile("ES0000012J15")
        self.assertEqual(profile["issue_price"], 100.475)
        self.assertEqual(profile["coupon_rate"], 0.0)
        self.assertEqual(profile["issue_date"], "2021-10-26")

    def test_the_index_is_downloaded_once_for_many_bonds(self) -> None:
        self.service.fetch_profile("FR001400XLW2")
        self.service.fetch_profile("ES0000012J15")
        with self.assertRaises(SimpleToolsNotFoundError):
            self.service.fetch_profile("IT0005657330")
        self.assertEqual(
            [url.rsplit("/", 1)[-1] for url in self.site.calls],
            [
                "documentivari.php",
                "ABCDEF12.csv.zip",
                "details.php?bondid=1844174&marketcode=MOT",
                "details.php?bondid=7999&marketcode=MOT",
            ],
        )

    def test_a_page_of_another_bond_is_refused(self) -> None:
        self.site.pages["7999"] = self.site.pages["1844174"]
        with self.assertRaisesRegex(SimpleToolsDataError, "non corrisponde"):
            self.service.fetch_profile("ES0000012J15")

    def test_a_changed_page_is_reported(self) -> None:
        self.site.pages["7999"] = "<html><body>Manutenzione</body></html>"
        with self.assertRaisesRegex(SimpleToolsDataError, "cambiato"):
            self.service.fetch_profile("ES0000012J15")


class FailureTests(unittest.TestCase):
    def test_network_errors_are_not_cached(self) -> None:
        service = SimpleToolsDataService()
        site = SiteDouble()
        failing = Mock(side_effect=requests.ConnectionError("rete giù"))
        with patch("app.services.simpletools.requests.get", failing):
            with self.assertRaisesRegex(SimpleToolsDataError, "non raggiungibile"):
                service.fetch_profile("FR001400XLW2")
        with patch("app.services.simpletools.requests.get", side_effect=site):
            self.assertEqual(
                service.fetch_profile("FR001400XLW2")["issue_price"], 99.41
            )

    def test_the_known_file_name_is_the_fallback(self) -> None:
        def site(url, **_kwargs):
            if url.endswith("documentivari.php"):
                return response(status=503)
            if url.endswith(".csv.zip"):
                return response(content=zipped(CASHFLOWS))
            return response((FIXTURES / "details-FR001400XLW2.html").read_text())

        with patch("app.services.simpletools.requests.get", side_effect=site):
            profile = SimpleToolsDataService().fetch_profile("FR001400XLW2")
        self.assertEqual(profile["issue_price"], 99.41)

    def test_an_unreadable_index_is_an_error(self) -> None:
        for content in (b"non uno zip", zipped("altro;formato\n1;2\n")):
            with self.subTest(content=content[:10]):
                with self.assertRaises(SimpleToolsDataError):
                    cashflow_index(content)


if __name__ == "__main__":
    unittest.main()
