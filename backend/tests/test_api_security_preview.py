from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from _api_support import ApiTestCase
from app.services.borsa_italiana import (
    BorsaItalianaDataError,
    BorsaItalianaNotFoundError,
)
from app.services.mef import DOCUMENTS, MefDataError, parse_document
from app.services.simpletools import SimpleToolsNotFoundError


class SecurityPreviewApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.historical = parse_document(
            (Path(__file__).parent / "fixtures/mef-20240131.txt").read_text(),
            DOCUMENTS[0],
        )["IT0005514473"]
        self.borsa = self.enterContext(
            patch(
                "app.services.borsa_italiana.BorsaItalianaDataService.fetch_profile",
                side_effect=BorsaItalianaNotFoundError("assente"),
            )
        )
        self.terms = self.enterContext(
            patch(
                "app.services.simpletools.SimpleToolsDataService.fetch_profile",
                side_effect=SimpleToolsNotFoundError("assente"),
            )
        )
        self.mef = self.enterContext(
            patch(
                "app.services.mef.MefDataService.fetch_profile",
                side_effect=lambda isin: (
                    deepcopy(self.historical) if isin == "IT0005514473" else {}
                ),
            )
        )

    def preview(self, **extra):
        return self.client.post(
            "/api/cards/preview",
            json={"identifier": "IT0005514473", "instrument_type": "bond", **extra},
        )

    def test_issue_terms_complete_the_preview_and_the_card(self):
        self.terms.side_effect = None
        self.terms.return_value = {
            "isin": "IT0005514473",
            "issue_date": "2022-10-04",
            "issue_price": 99.9,
            "redemption_price": 100.0,
            "coupon_rate": 9.0,
            "raw_sources": {"simpletools": {"bond_id": "1"}},
        }
        draft = self.preview().json()["draft"]
        self.assertEqual(draft["issue_date"], "2022-10-04")
        self.assertEqual(draft["issue_price"], 99.9)
        self.assertEqual(draft["provider_source"], "simpletools")
        # Senza Borsa Italiana la prima fonte che dà la cedola vince: il MEF,
        # interrogato dopo, non la sovrascrive.
        self.assertEqual(draft["coupon_rate"], 9.0)
        self.assertIn("mef", draft["raw_sources"])
        # Ogni campo dice da dove viene; quello scritto a mano non ha fonte.
        self.assertEqual(draft["field_sources"]["issue_price"], "simpletools")
        self.assertEqual(draft["field_sources"]["coupon_rate"], "simpletools")
        self.assertEqual(draft["field_sources"]["maturity_date"], "mef")
        typed = self.preview(manual_fields={"issue_price": 98.5}).json()["draft"]
        self.assertEqual(typed["issue_price"], 98.5)
        self.assertNotIn("issue_price", typed["field_sources"])

    def test_historical_preview_does_not_save_and_creation_uses_same_lookup(self):
        result = self.preview()
        self.assertEqual(result.status_code, 200, result.text)
        draft = result.json()["draft"]
        self.assertEqual(draft["provider_source"], "mef")
        self.assertEqual(draft["coupon_rate"], 3.5)
        self.assertEqual(draft["maturity_date"], "2026-01-15")
        self.assertEqual(self.client.get("/api/cards").json()["total"], 0)
        saved = self.client.post(
            "/api/cards",
            json={
                "primary_identifier": "IT0005514473",
                "instrument_type": "bond",
                "name": "Il mio BTP",
            },
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        card = saved.json()
        self.assertEqual(card["name"], "Il mio BTP")
        self.assertEqual(card["coupon_rate"], 3.5)
        self.assertEqual(card["provider_source"], "mef")
        self.assertIn("mef", card["raw_sources"])
        from app.api.instruments import instrument_card_service
        from app.schemas.market import PriceRefreshResponse

        with patch.object(
            instrument_card_service,
            "_refresh_routed_prices",
            return_value=PriceRefreshResponse(
                provider="borsaitaliana",
                start_date="2022-10-14",
                end_date="2026-01-12",
                results=[],
                cache={},
            ),
        ) as history:
            response = self.client.post(
                f"/api/cards/{card['id']}/prices/refresh", json={}
            )
        self.assertEqual(response.status_code, 200, response.text)
        history.assert_called_once()

    def test_live_profile_wins_and_complete_profile_does_not_request_mef(self):
        self.borsa.side_effect = None
        self.borsa.return_value = {
            **self.historical,
            "raw_sources": {},
            "name": "Titolo Borsa",
            "coupon_rate": 4,
        }
        result = self.preview(
            manual_fields={"name": "Scelta manuale", "coupon_rate": 0, "currency": None}
        )
        self.assertEqual(result.status_code, 200, result.text)
        draft = result.json()["draft"]
        self.assertEqual(draft["name"], "Scelta manuale")
        self.assertEqual(draft["coupon_rate"], 0)
        self.assertEqual(draft["currency"], "EUR")
        self.mef.assert_not_called()

    def test_partial_profile_is_completed_by_mef_without_overwrite(self):
        self.borsa.side_effect = None
        self.borsa.return_value = {"isin": "IT0005514473", "name": "Nome Borsa"}
        draft = self.preview().json()["draft"]
        self.assertEqual(draft["name"], "Nome Borsa")
        self.assertEqual(draft["coupon_rate"], 3.5)
        self.assertIn("borsaitaliana", draft["raw_sources"])
        self.assertIn("mef", draft["raw_sources"])

    def test_mismatch_is_never_merged(self):
        self.borsa.side_effect = None
        self.borsa.return_value = {
            "isin": "IT0005425233",
            "name": "Titolo sbagliato",
            "coupon_rate": 99,
        }
        result = self.preview().json()
        self.assertEqual(result["draft"]["coupon_rate"], 3.5)
        self.assertNotIn("borsaitaliana", result["draft"]["raw_sources"])
        self.assertTrue(
            any("ISIN diverso" in warning for warning in result["warnings"])
        )

    def test_unavailable_and_not_found_keep_manual_path(self):
        missing = self.preview(identifier="IT0005425233").json()
        self.assertIn("name", missing["draft"]["missing_fields"])
        self.assertTrue(
            any("copertura storica" in warning for warning in missing["warnings"])
        )
        self.borsa.side_effect = BorsaItalianaDataError("rete non raggiungibile")
        self.mef.side_effect = MefDataError("MEF non raggiungibile")
        unavailable = self.preview().json()
        self.assertTrue(
            any("non raggiungibile" in warning for warning in unavailable["warnings"])
        )
        self.assertEqual(unavailable["draft"]["provider_source"], "manual")

    def test_invalid_isin_fails_before_providers(self):
        self.assertEqual(self.preview(identifier="IT0005514474").status_code, 400)
        self.borsa.assert_not_called()
        self.mef.assert_not_called()

    def test_invalid_manual_fields_are_rejected_before_providers(self):
        for fields in (
            {"coupon_rate": -1},
            {"maturity_date": "2026-02-30"},
            {"issuer_type": "unknown"},
        ):
            self.assertEqual(self.preview(manual_fields=fields).status_code, 400)
        self.borsa.assert_not_called()
        self.mef.assert_not_called()

    def test_certificate_uses_its_provider_and_never_mef(self):
        with patch(
            "app.services.borsa_italiana.BorsaItalianaCertificateService.fetch_profile",
            return_value={
                "isin": "XS2725065580",
                "name": "Certificato",
                "currency": "EUR",
                "underlying": "KOSPI 200",
            },
        ):
            response = self.preview(
                identifier="XS2725065580", instrument_type="certificate"
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["draft"]["underlying"], "KOSPI 200")
        self.mef.assert_not_called()
