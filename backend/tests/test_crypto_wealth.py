"""Sezione Cripto, giro C4: andamento dalle fotografie e blocco nel Patrimonio.

Le fotografie dei giorni passati si scrivono nel database: dall'API si dichiara
solo il saldo di oggi. I prezzi sono quelli di test_crypto (BTC 101 $ chiusura
Yahoo, 100 $ corrente CoinGecko; cambio 0,9).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db import crypto as crypto_db
from app.db.connection import get_connection
from test_crypto import CryptoApiCase, _today, _yahoo


def _day(offset: int) -> str:
    return (_today() - timedelta(days=offset)).isoformat()


class CryptoHistoryCase(CryptoApiCase):
    def setUp(self) -> None:
        super().setUp()
        self.enable()
        self.btc = self.add("bitcoin")
        self.eur = self.post("/crypto/assets", {"fiat_currency": "EUR"})["asset"]
        # Chiusure Yahoo diverse giorno per giorno: 90, 95, 101 $.
        _yahoo("BTC-USD", {_day(3): 90.0, _day(2): 95.0, _day(1): 101.0})
        _yahoo("USDEUR=X", {_day(offset): 0.9 for offset in range(1, 20)})
        self.venue = self.post("/crypto/venues", {"name": "Ledger"})

    def snapshot(self, offset: int, quantity: str, asset: dict | None = None) -> None:
        crypto_db.write_balances(
            self.admin_id,
            self.venue["id"],
            [
                {
                    "asset_id": (asset or self.btc)["id"],
                    "compartment": "available",
                    "quantity": quantity,
                }
            ],
            source="manual",
            snapshot_day=_day(offset),
            observed_at=f"{_day(offset)}T08:00:00+00:00",
        )


class HistoryTests(CryptoHistoryCase):
    def test_the_curve_starts_at_the_first_snapshot_and_ends_at_the_overview(
        self,
    ) -> None:
        self.snapshot(3, "1")
        self.snapshot(1, "2")

        history = self.get("/crypto/history")

        self.assertEqual(history["first_day"], _day(3))
        self.assertEqual(
            [p["date"] for p in history["points"]],
            [_day(3), _day(2), _day(1), _day(0)],
        )
        # Ogni giorno la fotografia piu' recente, alla chiusura del giorno.
        values = [p["value_eur"] for p in history["points"]]
        self.assertEqual(values[:3], [81.0, 85.5, 181.8])
        # Oggi: il prezzo della Panoramica, cioe' il suo totale.
        self.assertAlmostEqual(
            values[-1], self.get("/crypto/overview")["total_eur"], places=2
        )
        self.assertTrue(history["complete"])

    def test_a_window_inside_the_history_carries_the_older_snapshot(self) -> None:
        self.snapshot(3, "1")

        history = self.get("/crypto/history", start=_day(1), end=_day(1))

        self.assertEqual(
            history["points"], [{"date": _day(1), "value_eur": 90.9, "complete": True}]
        )
        self.assertEqual(history["first_day"], _day(3))

    def test_a_day_without_price_is_partial_and_says_so(self) -> None:
        self.snapshot(12, "1")

        history = self.get("/crypto/history", end=_day(9))

        # Lo storico Yahoo comincia dieci giorni fa: due giorni senza prezzo.
        self.assertEqual(
            [p["complete"] for p in history["points"]], [False, False, True, True]
        )
        self.assertFalse(history["complete"])
        self.assertIn("BTC senza prezzo", history["warnings"][0])

    def test_archived_venues_leave_the_past_too(self) -> None:
        self.snapshot(2, "1")
        self.client.patch(
            f"/api/crypto/venues/{self.venue['id']}", json={"archived": True}
        )

        self.assertEqual(self.get("/crypto/history")["points"], [])

    def test_euros_need_no_price_and_dollars_need_the_rate(self) -> None:
        self.snapshot(2, "50", self.eur)

        history = self.get("/crypto/history", end=_day(1))

        self.assertEqual([p["value_eur"] for p in history["points"]], [50.0, 50.0])


class WealthTests(CryptoHistoryCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = self.post(
            "/accounts", {"name": "Banca", "opening_balance": 1000}
        )
        self.snapshot(2, "1")

    def test_without_the_switch_the_wealth_has_no_crypto(self) -> None:
        self.enable(on=False)

        overview = self.get("/wealth/overview")

        self.assertIsNone(overview["crypto"])
        self.assertEqual(overview["total_wealth"], 1000)
        history = self.get("/wealth/history", start=_day(4))
        self.assertIsNone(history["crypto_since"])
        self.assertTrue(all(p["crypto_eur"] is None for p in history["points"]))

    def test_the_block_adds_to_the_total_and_can_be_left_out(self) -> None:
        crypto_total = self.get("/crypto/overview")["total_eur"]

        overview = self.get("/wealth/overview")
        hidden = self.get("/wealth/overview", include_crypto=False)
        investments = self.get("/wealth/overview", include_accounts=False)

        self.assertEqual(overview["crypto"]["total_eur"], round(crypto_total, 2))
        self.assertTrue(overview["crypto"]["included"])
        self.assertEqual(overview["crypto"]["self_custody_eur"], round(crypto_total, 2))
        self.assertEqual(overview["crypto"]["balances_day"], _day(2))
        self.assertAlmostEqual(
            overview["total_wealth"], hidden["total_wealth"] + crypto_total, places=2
        )
        self.assertFalse(hidden["crypto"]["included"])
        self.assertEqual(hidden["total_wealth"], 1000)
        # La vista dei soli investimenti resta quella dei portafogli.
        self.assertIsNone(investments["crypto"])

    def test_the_history_carries_crypto_apart_from_the_first_snapshot(self) -> None:
        history = self.get("/wealth/history", start=_day(4))
        without = self.get("/wealth/history", start=_day(4), include_crypto=False)

        self.assertEqual(history["crypto_since"], _day(2))
        by_day = {p["date"]: p for p in history["points"]}
        self.assertIsNone(by_day[_day(3)]["crypto_eur"])
        self.assertEqual(by_day[_day(2)]["crypto_eur"], 85.5)
        # Il valore resta quello senza cripto: la fascia sta a parte.
        self.assertEqual(
            [p["value_eur"] for p in history["points"]],
            [p["value_eur"] for p in without["points"]],
        )
        self.assertIsNone(without["crypto_since"])
        # L'ultimo punto, con la fascia, e' il patrimonio di oggi.
        last = history["points"][-1]
        self.assertAlmostEqual(
            last["value_eur"] + last["crypto_eur"],
            self.get("/wealth/overview")["total_wealth"],
            delta=0.011,
        )


class ReminderTests(CryptoHistoryCase):
    def reminders(self) -> list[str]:
        return [
            item["message"]
            for item in self.get("/reminders")["results"]
            if item["kind"] == "crypto"
        ]

    def test_declared_balances_older_than_a_month_ask_to_be_confirmed(self) -> None:
        self.snapshot(31, "1")

        (message,) = self.reminders()
        self.assertIn("Ledger: saldi dichiarati il", message)

    def test_declared_balances_of_this_month_ask_nothing(self) -> None:
        self.snapshot(31, "1")
        self.snapshot(29, "1")

        self.assertEqual(self.reminders(), [])

    def test_an_empty_manual_venue_asks_nothing(self) -> None:
        self.snapshot(40, "0")
        self.assertEqual(self.reminders(), [])

    def test_a_wallet_unread_for_days_is_a_thing_to_do(self) -> None:
        venue = self.post(
            "/crypto/venues",
            {
                "name": "Ledger EVM",
                "kind": "wallet",
                "family": "evm",
                "addresses": [
                    {
                        "value": "0x00000000000000000000000000000000000000e2",
                        "networks": ["ethereum"],
                    }
                ],
            },
        )
        address = crypto_db.list_addresses(self.admin_id)[0]
        crypto_db.save_read(address["id"], "ethereum", ok=False, provider=None)
        self.assertEqual(self.reminders(), [])

        old = (datetime.now(UTC) - timedelta(days=4)).isoformat()
        with get_connection() as connection:
            connection.execute("UPDATE crypto_reads SET ok_at = ?", (old,))

        (message,) = self.reminders()
        self.assertIn("Ledger EVM non si legge dal", message)
        self.assertEqual(venue["name"], "Ledger EVM")
