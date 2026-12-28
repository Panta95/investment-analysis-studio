"""Avvisi sull'eta' di prezzi e composizioni delle posizioni (services/position_freshness.py)."""

from __future__ import annotations

import datetime as dt
import unittest

from _portfolio_support import RealPortfolioTestCase
from app.db.instrument_cards import insert_holding_snapshot, insert_instrument_card


class StalePriceTests(RealPortfolioTestCase):
    """Un titolo che smette di quotare non spariva: restava valorizzato per sempre.

    La app non aveva alcun concetto di "prezzo vecchio": l'ultima riga in cache valeva
    come se fosse di ieri, e un delistato continuava a pesare nel controvalore, nella
    plusvalenza latente e nel TIR senza un avviso.
    """

    def _second_card(self) -> str:
        return str(
            insert_instrument_card(
                {
                    "primary_identifier": "IE00BDBRDM35",
                    "primary_identifier_type": "isin",
                    "instrument_type": "etf",
                    "isin": "IE00BDBRDM35",
                    "name": "Obbligazionario",
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )

    def test_a_position_left_behind_by_the_others_is_flagged(self) -> None:
        # Gli altri titoli hanno prezzi di ieri, questo di sei mesi fa: ha smesso di
        # quotare. E' il segnale che conta, ed e' sulla posizione.
        other = self._second_card()
        self._buy(self.etf_id, 5, 10, 100)
        self._buy(other, 5, 10, 100)
        today = dt.date.today()
        self._set_price("IE00B4L5Y983", 120.0, day=today.isoformat())
        self._set_price(
            "IE00BDBRDM35", 90.0, day=(today - dt.timedelta(days=180)).isoformat()
        )

        performance = self.service.performance(self.user_id, self.portfolio_id)
        stale = next(
            p for p in performance.positions if p.card_name == "Obbligazionario"
        )
        alive = next(
            p for p in performance.positions if p.card_name != "Obbligazionario"
        )

        self.assertEqual(stale.price_lag_days, 180)
        self.assertTrue(any("indietro" in w for w in stale.warnings), stale.warnings)
        self.assertIsNone(alive.price_lag_days)
        self.assertEqual(alive.warnings, [])

    def test_prices_old_for_everyone_warn_once_on_the_portfolio(self) -> None:
        # Qui non e' il titolo a essere morto: sei tu che non hai aggiornato. Un avviso
        # solo, sul portafoglio -- accenderne uno per riga sarebbe rumore, e coprirebbe
        # il segnale di sopra.
        other = self._second_card()
        self._buy(self.etf_id, 5, 10, 100)
        self._buy(other, 5, 10, 100)
        old = (dt.date.today() - dt.timedelta(days=40)).isoformat()
        self._set_price("IE00B4L5Y983", 120.0, day=old)
        self._set_price("IE00BDBRDM35", 90.0, day=old)

        performance = self.service.performance(self.user_id, self.portfolio_id)

        self.assertTrue(
            any("risalgono al" in w for w in performance.warnings), performance.warnings
        )
        for position in performance.positions:
            self.assertIsNone(position.price_lag_days)
            self.assertEqual(position.warnings, [])

    def test_aligned_and_fresh_prices_raise_no_warning(self) -> None:
        other = self._second_card()
        self._buy(self.etf_id, 5, 10, 100)
        self._buy(other, 5, 10, 100)
        today = dt.date.today().isoformat()
        self._set_price("IE00B4L5Y983", 120.0, day=today)
        self._set_price("IE00BDBRDM35", 90.0, day=today)

        performance = self.service.performance(self.user_id, self.portfolio_id)

        self.assertEqual(performance.warnings, [])
        for position in performance.positions:
            self.assertEqual(position.warnings, [])


class StaleHoldingsTests(RealPortfolioTestCase):
    """L'altro dato che invecchia senza farsi notare.

    Un prezzo fermo si vede: il controvalore non si muove. Una composizione
    ferma no -- le distribuzioni per settore e paese continuano a disegnare una
    torta che sembra di oggi, ed e' di otto mesi fa.
    """

    def _snapshot(self, card_id: str, as_of: str) -> None:
        insert_holding_snapshot(
            card_id=card_id,
            snapshot={
                "content_hash": f"hash-{as_of}",
                "source_type": "morningstar",
                "as_of": as_of,
                "fetched_at": f"{as_of}T10:00:00+00:00",
                "rows_count": 1,
                "weight_sum": 100.0,
                "status": "ok",
                "diagnostics": {},
                "raw_metadata": {},
            },
            rows=[{"position": 0, "name": "Titolo", "weight_pct": 100.0}],
            set_as_selected=True,
        )

    def _performance(self):
        self._buy(self.etf_id, 5, 10, 100)
        self._set_price("IE00B4L5Y983", 120.0, day=dt.date.today().isoformat())
        return self.service.performance(self.user_id, self.portfolio_id)

    def test_a_composition_frozen_for_months_is_flagged_on_the_position(self) -> None:
        old = (dt.date.today() - dt.timedelta(days=240)).isoformat()
        self._snapshot(self.etf_id, old)

        position = self._performance().positions[0]

        self.assertEqual(position.holdings_age_days, 240)
        self.assertTrue(
            any("Composizione ferma" in w for w in position.warnings),
            position.warnings,
        )

    def test_a_composition_of_last_month_is_not(self) -> None:
        """Le fonti pubblicano in ritardo: la soglia dell'avviso e' piu' alta di
        quella dell'aggiornamento, e non e' un'incoerenza -- "conviene
        richiederla" e "questa non e' piu' la composizione" sono due domande."""
        recent = (dt.date.today() - dt.timedelta(days=40)).isoformat()
        self._snapshot(self.etf_id, recent)

        position = self._performance().positions[0]

        self.assertIsNone(position.holdings_age_days)
        self.assertEqual(position.warnings, [])

    def test_no_composition_at_all_is_someone_else_s_warning(self) -> None:
        """Che manchi lo dice gia' l'avviso sulle distribuzioni: ripeterlo qui
        sarebbe due righe per un fatto solo."""
        position = self._performance().positions[0]

        self.assertIsNone(position.holdings_age_days)
        self.assertFalse(any("Composizione ferma" in w for w in position.warnings))


if __name__ == "__main__":
    unittest.main()
