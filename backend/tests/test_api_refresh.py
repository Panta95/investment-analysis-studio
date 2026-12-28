"""POST /api/refresh: il flusso letto da un client vero.

Il test di servizio verifica gli eventi; qui interessa il confine HTTP -- che
il corpo sia NDJSON leggibile riga per riga, che la sessione serva, e che uno
scope che nomina roba altrui non risponda con roba altrui.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from _api_support import ApiTestCase
from app.db.instrument_cards import insert_instrument_card
from app.services.errors import MarketDataError


class RefreshEndpointTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.setup_and_login()
        # These tests exercise NDJSON/auth, not live Morningstar. A prior
        # mstarpy import failure used to hide this missing provider override.
        provider = patch(
            "app.services.refresh_orchestrator.InstrumentCardService.refresh_prices",
            side_effect=MarketDataError(
                "Provider simulato non raggiungibile.", error_code="network"
            ),
        )
        provider.start()
        self.addCleanup(provider.stop)

    def _card(self, name: str = "ETF di prova") -> str:
        return str(
            insert_instrument_card(
                {
                    "primary_identifier": "IE00B4L5Y983",
                    "primary_identifier_type": "isin",
                    "instrument_type": "etf",
                    "isin": "IE00B4L5Y983",
                    "morningstar_security_id": "0P0000N5XS",
                    "name": name,
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )

    @staticmethod
    def _events(text: str) -> list[dict]:
        return [json.loads(line) for line in text.splitlines() if line.strip()]

    def test_an_empty_scope_still_answers_with_a_well_formed_stream(self) -> None:
        response = self.client.post(
            "/api/refresh", json={"scope": {}, "targets": ["history"]}
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("application/x-ndjson", response.headers["content-type"])
        events = self._events(response.text)
        self.assertEqual(events[0], {"event": "start", "total": 0, "labels": []})
        self.assertEqual(events[-1]["event"], "done")
        self.assertEqual(events[-1]["summary"]["total"], 0)

    def test_every_line_is_a_json_object_on_its_own(self) -> None:
        """E' il contratto che il client si aspetta: uno split sui newline e
        un JSON.parse per riga, senza altro da sapere."""
        card_id = self._card()

        response = self.client.post(
            "/api/refresh",
            json={"scope": {"card_ids": [card_id]}, "targets": ["history"]},
        )

        lines = [line for line in response.text.splitlines() if line.strip()]
        self.assertGreaterEqual(len(lines), 3)
        for line in lines:
            self.assertIn("event", json.loads(line))

    def test_the_done_line_carries_the_whole_outcome(self) -> None:
        """Chi non vuole seguire il flusso puo' leggere solo l'ultima riga."""
        card_id = self._card("Un nome riconoscibile")

        response = self.client.post(
            "/api/refresh",
            json={"scope": {"card_ids": [card_id]}, "targets": ["history"]},
        )

        done = self._events(response.text)[-1]
        self.assertEqual(done["event"], "done")
        self.assertEqual(len(done["results"]), 1)
        self.assertEqual(done["results"][0]["label"], "Un nome riconoscibile")
        self.assertEqual(done["summary"]["total"], 1)

    def test_without_a_session_there_is_nothing_to_refresh(self) -> None:
        self.client.post("/api/auth/logout")

        response = self.client.post("/api/refresh", json={"scope": {}})

        self.assertEqual(response.status_code, 401)

    def test_a_portfolio_of_someone_else_resolves_to_nothing(self) -> None:
        """Non un errore: semplicemente non e' fra i portafogli che si vedono."""
        response = self.client.post(
            "/api/refresh",
            json={
                "scope": {"portfolio_ids": ["di-un-altro"]},
                "targets": ["history"],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._events(response.text)[-1]["summary"]["total"], 0)
