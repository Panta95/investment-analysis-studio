from unittest.mock import patch

from _portfolio_support import RealPortfolioTestCase
from app.db.instrument_cards import get_instrument_card, update_instrument_card
from app.schemas.instrument_card import InstrumentCardUpdateRequest
from app.services.errors import ConflictError
from app.services.instrument_cards import InstrumentCardService


class ExecutedCardProtectionTests(RealPortfolioTestCase):
    def test_economic_changes_are_atomic_and_leave_cost_and_cash_unchanged(self):
        self._buy(self.etf_id, 5, 10, 100, fees=3)
        before = self.service.performance(self.user_id, self.portfolio_id)
        card = get_instrument_card(self.etf_id)
        changes = {
            "instrument_type": "bond",
            "currency": "USD",
            "quotation_mode": "dirty",
            "isin": "IE00B5BMR087",
            "yahoo_symbol": "OTHER.MI",
            "morningstar_security_id": "other-listing",
            "total_return": True,
        }
        for field, value in changes.items():
            with self.subTest(field=field), self.assertRaises(ConflictError):
                InstrumentCardService().update(
                    self.etf_id,
                    InstrumentCardUpdateRequest(
                        **{field: value, "name": "must not persist"}
                    ),
                )
            self.assertEqual(get_instrument_card(self.etf_id), card)
        after = self.service.performance(self.user_id, self.portfolio_id)
        self.assertEqual(after.totals.cost_basis, before.totals.cost_basis)
        self.assertEqual(after.account_balance, before.account_balance)

    def test_descriptive_changes_and_unchanged_economic_fields_are_allowed(self):
        self._buy(self.etf_id, 5, 10, 100)
        result = InstrumentCardService().update(
            self.etf_id,
            InstrumentCardUpdateRequest(
                name="Nome aggiornato",
                currency="EUR",
                instrument_type="etf",
                notes="Nota condivisa",
            ),
        )
        self.assertEqual(result.name, "Nome aggiornato")
        self.assertEqual(
            self.service.performance(self.user_id, self.portfolio_id).totals.cost_basis,
            1000,
        )

    def test_guard_applies_to_provider_refresh_too(self):
        self._buy(self.etf_id, 5, 10, 100)
        with patch.object(
            InstrumentCardService,
            "_load_morningstar_profile",
            return_value=({"currency": "USD"}, []),
        ):
            with self.assertRaises(ConflictError):
                InstrumentCardService().refresh_metadata(self.etf_id)
        self.assertEqual(get_instrument_card(self.etf_id)["currency"], "EUR")

    def test_unused_card_can_still_be_corrected(self):
        result = update_instrument_card(self.etf_id, {"currency": "USD"}, {"currency"})
        self.assertEqual(result["currency"], "USD")
