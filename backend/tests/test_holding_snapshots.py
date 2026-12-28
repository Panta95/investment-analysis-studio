"""Gli snapshot delle composizioni: Morningstar, CSV manuale e doppioni (services/holding_snapshots.py)."""

from __future__ import annotations

import unittest

from _card_support import (
    CardTestCase,
    ChangingMorningstarHoldingsService,
    FakeMorningstarHoldingsService,
    NoMorningstarService,
    holdings_request,
)
from app.db.instrument_cards import list_holding_snapshots
from app.schemas.instrument_card import (
    HoldingRefreshRequest,
    InstrumentCardCreateRequest,
)
from app.services.holding_snapshots import HoldingSnapshotService
from app.services.instrument_cards import InstrumentCardService


class HoldingSnapshotRefreshTests(CardTestCase):
    def test_morningstar_holdings_refresh_creates_selected_snapshot(self) -> None:
        card = InstrumentCardService(morningstar_service=NoMorningstarService()).create(
            InstrumentCardCreateRequest(
                primary_identifier="IE00B4L5Y983",
                primary_identifier_type="isin",
                canonical_symbol="SWDA.MI",
                isin="IE00B4L5Y983",
                name="iShares Core MSCI World UCITS ETF",
                issuer="iShares",
            )
        )

        snapshot = HoldingSnapshotService(
            morningstar_service=FakeMorningstarHoldingsService()
        ).refresh(
            card.id,
            HoldingRefreshRequest(
                source_type="morningstar",
                item_range=1,
                limit=10,
                set_as_selected=True,
            ),
        )

        self.assertEqual(snapshot.source_type, "morningstar")
        self.assertEqual(snapshot.provider, "mstarpy")
        self.assertEqual(snapshot.as_of, "2026-05-19T05:00:00")
        self.assertEqual(snapshot.rows_count, 2)
        self.assertTrue(snapshot.is_selected)
        self.assertEqual(snapshot.rows[0].symbol, "AAPL")
        self.assertEqual(snapshot.diagnostics["item_range"], 1)
        self.assertIsNotNone(snapshot.exposures)
        assert snapshot.exposures is not None
        self.assertEqual(snapshot.exposures.countries[1].label, "Japan")

    def test_the_same_composition_is_not_saved_twice(self) -> None:
        # Un ETF aggiornato due volte fra una pubblicazione e l'altra restituisce le
        # stesse righe: salvarle di nuovo occupa spazio senza rispondere a nessuna
        # domanda in piu'. E il fondo non ha mosso un titolo, quindi va detto.
        card_id = self._world_card()
        morningstar = ChangingMorningstarHoldingsService()
        service = HoldingSnapshotService(morningstar_service=morningstar)

        first = service.refresh(card_id, holdings_request())
        second = service.refresh(card_id, holdings_request())

        self.assertEqual(
            morningstar.calls, 2
        )  # scaricare si scarica: e' il salvare che si evita
        self.assertFalse(first.unchanged)
        self.assertTrue(second.unchanged)
        self.assertEqual(second.id, first.id)
        self.assertEqual(len(list_holding_snapshots(card_id)), 1)
        self.assertTrue(second.is_selected)

    def test_a_new_session_is_not_a_new_composition(self) -> None:
        # L'impronta si calcolava anche sui metadati, che portano dentro lo stato della
        # sessione Morningstar e la paginazione: cambiavano a ogni scaricamento, quindi
        # l'impronta non riconosceva *mai* un doppione. Il fake qui cambia proprio quelli.
        card_id = self._world_card()
        morningstar = ChangingMorningstarHoldingsService()
        service = HoldingSnapshotService(morningstar_service=morningstar)

        first = service.refresh(card_id, holdings_request())
        second = service.refresh(card_id, holdings_request())

        self.assertNotEqual(
            first.raw_metadata.get("session_cache"),
            {"status": "valid"},
        )
        self.assertEqual(first.content_hash, second.content_hash)
        self.assertEqual(len(list_holding_snapshots(card_id)), 1)

    def test_a_changed_composition_is_a_new_snapshot(self) -> None:
        # Il fondo ha spostato un peso: e' un'altra composizione, e la si conserva.
        card_id = self._world_card()
        morningstar = ChangingMorningstarHoldingsService()
        service = HoldingSnapshotService(morningstar_service=morningstar)

        first = service.refresh(card_id, holdings_request())
        morningstar.mutate = True
        second = service.refresh(card_id, holdings_request())

        self.assertFalse(second.unchanged)
        self.assertNotEqual(second.id, first.id)
        self.assertEqual(len(list_holding_snapshots(card_id)), 2)
        self.assertTrue(second.is_selected)

    def test_manual_csv_holdings_refresh_creates_selected_snapshot(self) -> None:
        card = InstrumentCardService(morningstar_service=NoMorningstarService()).create(
            InstrumentCardCreateRequest(
                primary_identifier="IE00B4L5Y983",
                primary_identifier_type="isin",
                canonical_symbol="CSSPX.MI",
                isin="IE00B4L5Y983",
                name="iShares Core S&P 500 UCITS ETF",
                issuer="iShares",
            )
        )
        csv_text = (
            "Ticker,Name,ISIN,Weight (%),Sector,Country\n"
            "AAPL,Apple Inc,US0378331005,6.5,Technology,United States\n"
            "MSFT,Microsoft Corp,US5949181045,6.1,Technology,United States\n"
        )

        snapshot = HoldingSnapshotService().refresh(
            card.id,
            HoldingRefreshRequest(
                source_type="manual_csv",
                csv_text=csv_text,
                file_name="test-holdings.csv",
                limit=10,
                set_as_selected=True,
            ),
        )

        self.assertEqual(snapshot.rows_count, 2)
        self.assertTrue(snapshot.is_selected)
        self.assertEqual(snapshot.rows[0].symbol, "AAPL")

        detail = InstrumentCardService().get(card.id)
        self.assertEqual(detail.snapshot_count, 1)
        self.assertEqual(detail.selected_snapshot_id, snapshot.id)


if __name__ == "__main__":
    unittest.main()
