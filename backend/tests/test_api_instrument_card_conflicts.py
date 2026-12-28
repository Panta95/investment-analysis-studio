from __future__ import annotations

import unittest
from unittest.mock import patch

from _api_support import ApiTestCase
from app.db.instrument_cards import insert_instrument_card
from app.services.simpletools import SimpleToolsNotFoundError


class InstrumentCardConflictApiTests(ApiTestCase):
    @patch(
        "app.services.simpletools.SimpleToolsDataService.fetch_profile",
        side_effect=SimpleToolsNotFoundError("assente"),
    )
    @patch("app.services.mef.MefDataService.fetch_profile", return_value={})
    @patch(
        "app.services.borsa_italiana.BorsaItalianaDataService.fetch_profile",
        return_value={},
    )
    def test_duplicate_card_returns_structured_http_409(
        self, _profile, _mef, _terms
    ) -> None:
        self.setup_and_login()
        payload = {
            "primary_identifier": "IT0005217390",
            "primary_identifier_type": "isin",
            "instrument_type": "bond",
            "isin": "IT0005217390",
            "name": "BTP",
            "currency": "EUR",
            "morningstar_item_range": 0,
            "raw_sources": {},
            "links": [],
        }
        created = self.client.post("/api/cards", json=payload)
        self.assertEqual(created.status_code, 200, created.text)

        duplicate = self.client.post(
            "/api/cards",
            json={**payload, "yahoo_symbol": "BTP-DIFFERENTE.MI"},
        )
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        detail = duplicate.json()["detail"]
        self.assertEqual(detail["code"], "exact_listing_exists")
        self.assertIn("già presente", detail["message"])
        self.assertEqual(detail["existing_cards"][0]["id"], created.json()["id"])
        self.assertEqual(detail["requested_listing"]["isin"], "IT0005217390")

    def test_conflict_check_before_creation(self) -> None:
        self.setup_and_login()
        existing = insert_instrument_card(
            {
                "primary_identifier": "IE00BKM4GZ66",
                "primary_identifier_type": "isin",
                "instrument_type": "etf",
                "isin": "IE00BKM4GZ66",
                "canonical_symbol": "EIMI",
                "morningstar_security_id": "0P0000PS1X",
                "name": "iShares Core MSCI EM IMI",
                "exchange": "Borsa Italiana",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )

        def check(**body):
            response = self.client.post("/api/cards/conflict-check", json=body)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()["conflict"]

        self.assertIsNone(
            check(
                instrument_type="etf", isin="IE00B4L5Y983", morningstar_security_id="X"
            )
        )
        same = check(
            instrument_type="etf",
            isin="ie00bkm4gz66",
            morningstar_security_id="0P0000PS1X",
        )
        self.assertEqual(same["code"], "exact_listing_exists")
        self.assertEqual(same["existing_cards"][0]["id"], existing["id"])
        other = check(
            instrument_type="etf",
            isin="IE00BKM4GZ66",
            morningstar_security_id="0P0000PS1Y",
            canonical_symbol="IS3N",
            exchange="Xetra",
        )
        self.assertEqual(other["code"], "same_instrument_other_listing")
        self.assertEqual(
            check(instrument_type="bond", isin="IE00BKM4GZ66")["code"],
            "listing_identifier_conflict",
        )


if __name__ == "__main__":
    unittest.main()
