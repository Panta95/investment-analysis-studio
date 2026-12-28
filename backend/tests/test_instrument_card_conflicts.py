"""Una scheda nuova contro quelle esistenti: stesso listing, altro listing o conflitto (services/instrument_card_conflicts.py)."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from _card_support import (
    CardTestCase,
    FakeBorsaItaliana,
    FakeSimpleTools,
    NoMorningstarService,
)
from app.schemas.instrument_card import (
    InstrumentCardCreateRequest,
)
from app.services.errors import ConflictError
from app.services.instrument_cards import InstrumentCardService


class CreationConflictTests(CardTestCase):
    def test_etf_exact_listing_is_blocked_and_another_listing_needs_confirmation(
        self,
    ) -> None:
        service = InstrumentCardService(morningstar_service=NoMorningstarService())
        common = {
            "primary_identifier": "IE00B4L5Y983",
            "primary_identifier_type": "isin",
            "instrument_type": "etf",
            "isin": "IE00B4L5Y983",
            "name": "iShares Core MSCI World UCITS ETF",
            "provider_source": "morningstar",
        }
        first = service.create(
            InstrumentCardCreateRequest(
                **common,
                canonical_symbol="SWDA",
                morningstar_security_id="F00000EUR",
                currency="EUR",
                exchange="XMIL",
            )
        )

        with self.assertRaises(ConflictError) as exact_context:
            service.create(
                InstrumentCardCreateRequest(
                    **common,
                    canonical_symbol="SWDA",
                    morningstar_security_id="F00000EUR",
                    currency="EUR",
                    exchange="XMIL",
                )
            )
        self.assertEqual(exact_context.exception.code, "exact_listing_exists")
        self.assertEqual(service.list_cards().total, 1)
        with self.assertRaises(ConflictError) as confirmed_exact:
            service.create(
                InstrumentCardCreateRequest(
                    **common,
                    canonical_symbol="SWDA",
                    morningstar_security_id="F00000EUR",
                    currency="EUR",
                    exchange="XMIL",
                    allow_additional_listing=True,
                )
            )
        self.assertEqual(confirmed_exact.exception.code, "exact_listing_exists")

        second_payload = InstrumentCardCreateRequest(
            **common,
            canonical_symbol="IWDA",
            morningstar_security_id="F00000USD",
            currency="USD",
            exchange="XLON",
        )
        with self.assertRaises(ConflictError) as related_context:
            service.create(second_payload)
        self.assertEqual(
            related_context.exception.code, "same_instrument_other_listing"
        )

        confirmed = service.create(
            second_payload.model_copy(update={"allow_additional_listing": True})
        )
        self.assertNotEqual(confirmed.id, first.id)
        self.assertEqual(service.list_cards().total, 2)
        self.assertEqual(confirmed.currency, "USD")
        self.assertEqual(confirmed.morningstar_security_id, "F00000USD")

    def test_listing_identifier_cannot_move_to_another_isin(self) -> None:
        service = InstrumentCardService(morningstar_service=NoMorningstarService())
        service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IE00B4L5Y983",
                primary_identifier_type="isin",
                isin="IE00B4L5Y983",
                name="MSCI World",
                morningstar_security_id="F00000SAME",
            )
        )

        with self.assertRaises(ConflictError) as context:
            service.create(
                InstrumentCardCreateRequest(
                    primary_identifier="IE00B5BMR087",
                    primary_identifier_type="isin",
                    isin="IE00B5BMR087",
                    name="S&P 500",
                    morningstar_security_id="F00000SAME",
                    allow_additional_listing=True,
                )
            )
        self.assertEqual(context.exception.code, "listing_identifier_conflict")

    def test_bond_is_unique_by_isin_even_with_confirmation(self) -> None:
        service = InstrumentCardService(
            borsa_italiana_service=FakeBorsaItaliana(),
            simpletools_service=FakeSimpleTools(),
        )
        common = {
            "primary_identifier": "IT0005217390",
            "primary_identifier_type": "isin",
            "instrument_type": "bond",
            "isin": "IT0005217390",
            "name": "BTP",
        }
        service.create(InstrumentCardCreateRequest(**common, yahoo_symbol="BTP-A.MI"))
        with self.assertRaises(ConflictError) as context:
            service.create(
                InstrumentCardCreateRequest(
                    **common,
                    yahoo_symbol="BTP-B.MI",
                    allow_additional_listing=True,
                )
            )
        self.assertEqual(context.exception.code, "exact_listing_exists")
        self.assertEqual(service.list_cards().total, 1)

    def test_stock_and_index_follow_their_ticker_rules(self) -> None:
        service = InstrumentCardService()
        with patch(
            "app.services.instrument_cards.fetch_yahoo_profile", return_value={}
        ):
            stock = service.create(
                InstrumentCardCreateRequest(
                    primary_identifier="IT0005239360",
                    primary_identifier_type="isin",
                    instrument_type="stock",
                    isin="IT0005239360",
                    yahoo_symbol="UCG.MI",
                    name="UniCredit",
                )
            )
            with self.assertRaises(ConflictError) as exact_stock:
                service.create(
                    InstrumentCardCreateRequest(
                        primary_identifier="IT0005239360",
                        primary_identifier_type="isin",
                        instrument_type="stock",
                        isin="IT0005239360",
                        yahoo_symbol="ucg.mi",
                        name="UniCredit",
                    )
                )
            self.assertEqual(exact_stock.exception.code, "exact_listing_exists")

            with self.assertRaises(ConflictError) as related_stock:
                service.create(
                    InstrumentCardCreateRequest(
                        primary_identifier="IT0005239360",
                        primary_identifier_type="isin",
                        instrument_type="stock",
                        isin="IT0005239360",
                        yahoo_symbol="UCG.L",
                        name="UniCredit London",
                    )
                )
            self.assertEqual(
                related_stock.exception.code, "same_instrument_other_listing"
            )
            second_stock = service.create(
                InstrumentCardCreateRequest(
                    primary_identifier="IT0005239360",
                    primary_identifier_type="isin",
                    instrument_type="stock",
                    isin="IT0005239360",
                    yahoo_symbol="UCG.L",
                    name="UniCredit London",
                    allow_additional_listing=True,
                )
            )
            self.assertNotEqual(second_stock.id, stock.id)

            service.create(
                InstrumentCardCreateRequest(
                    primary_identifier="^GSPC",
                    primary_identifier_type="ticker",
                    instrument_type="index",
                    yahoo_symbol="^GSPC",
                    name="S&P 500",
                )
            )
            with self.assertRaises(ConflictError) as index_context:
                service.create(
                    InstrumentCardCreateRequest(
                        primary_identifier="^gspc",
                        primary_identifier_type="ticker",
                        instrument_type="index",
                        yahoo_symbol=" ^gspc ",
                        name="S&P 500 duplicate",
                    )
                )
        self.assertEqual(index_context.exception.code, "exact_listing_exists")


if __name__ == "__main__":
    unittest.main()
