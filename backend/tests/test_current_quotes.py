"""Il prezzo di adesso: quando vale piu' dell'ultima chiusura, e quando no.

La regola e' una sola e vale la pena dirla in chiaro: *una quotazione vince solo
se e' di un giorno successivo all'ultima chiusura disponibile*. Appena la
chiusura di quel giorno arriva, la quotazione ha finito il suo lavoro -- era una
fotografia a meta' seduta, la chiusura e' il prezzo del giorno.
"""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import _temp
from app.db.cache import get_current_quote, upsert_current_quote, upsert_prices
from app.services.current_quotes import (
    QUOTE_MAX_AGE_HOURS,
    current_quote_if_fresh,
    quote_day,
    refresh_quote,
)
from app.services.portfolios import resolve_latest_price
from app.services.price_routing import PriceRoute, quote_route

CARD_ID = "card-1"

_ETF = {
    "instrument_type": "etf",
    "isin": "IE00B4L5Y983",
    "primary_identifier": "IE00B4L5Y983",
    "primary_identifier_type": "isin",
    "morningstar_security_id": "0P0000N5XS",
    "canonical_symbol": "SWDA",
    "exchange": "Borsa Italiana",
    "card_id": CARD_ID,
}
_BOND = {
    "instrument_type": "bond",
    "isin": "IT0005425233",
    "primary_identifier": "IT0005425233",
    "card_id": CARD_ID,
}
_CERTIFICATE = {
    "instrument_type": "certificate",
    "isin": "XS2725065580",
    "primary_identifier": "XS2725065580",
    "card_id": CARD_ID,
}


def _close(day: str, price: float) -> dict:
    return {
        "trade_date": day,
        "open": price,
        "high": price,
        "low": price,
        "close": price,
        "adj_close": price,
        "volume": 0,
        "fetched_at": f"{day}T18:00:00+00:00",
    }


class QuoteRouteTests(unittest.TestCase):
    """La fonte del prezzo di adesso non e' quella della serie storica."""

    def test_an_etf_reads_its_live_price_on_yahoo(self) -> None:
        """Il NAV Morningstar e' di ieri, il prezzo di mercato e' di adesso:
        sono due numeri diversi e la scheda li vuole entrambi."""
        self.assertEqual(quote_route(CARD_ID, _ETF), PriceRoute("yahoo", "SWDA.MI"))

    def test_a_certificate_reads_it_on_borsa_italiana(self) -> None:
        self.assertEqual(
            quote_route(CARD_ID, _CERTIFICATE),
            PriceRoute("borsaitaliana", "XS2725065580"),
        )

    def test_a_bond_has_no_live_price_and_that_is_the_answer(self) -> None:
        """Il servizio grafici del MOT una riga per oggi non la pubblica.
        Restituire None e' la risposta giusta, non una mancanza."""
        self.assertIsNone(quote_route(CARD_ID, _BOND))


class QuoteCacheTestCase(_temp.IsolatedDataTestCase):
    temp_name = "quotes"

    @staticmethod
    def _day(days_ago: int) -> str:
        return (date.today() - timedelta(days=days_ago)).isoformat()

    def _quote(self, days_ago: int, price: float, symbol: str = "SWDA.MI") -> None:
        moment = datetime.now(UTC) - timedelta(days=days_ago)
        upsert_current_quote(
            "yahoo",
            symbol,
            {
                "price": price,
                "previous_close": price - 1,
                "change_pct": 1.0,
                "currency": "EUR",
                "quoted_at": moment.isoformat(),
                "fetched_at": moment.isoformat(),
            },
        )


class FreshnessTests(QuoteCacheTestCase):
    def test_a_quote_just_written_is_fresh(self) -> None:
        self._quote(0, 105.0)

        quote = current_quote_if_fresh("yahoo", "SWDA.MI")

        self.assertIsNotNone(quote)
        self.assertAlmostEqual(float(quote["price"]), 105.0)

    def test_an_old_quote_is_not_a_price_anymore(self) -> None:
        """Oltre il giro di ventiquattro ore la chiusura di quel giorno esiste
        gia', ed e' lei a dover vincere."""
        self._quote(3, 105.0)

        self.assertIsNone(current_quote_if_fresh("yahoo", "SWDA.MI"))

    def test_the_boundary_is_where_it_says(self) -> None:
        now = datetime.now(UTC)
        self._quote(0, 105.0)

        just_inside = now + timedelta(hours=QUOTE_MAX_AGE_HOURS - 1)
        just_outside = now + timedelta(hours=QUOTE_MAX_AGE_HOURS + 1)

        self.assertIsNotNone(current_quote_if_fresh("yahoo", "SWDA.MI", just_inside))
        self.assertIsNone(current_quote_if_fresh("yahoo", "SWDA.MI", just_outside))

    def test_nothing_written_is_nothing_read(self) -> None:
        self.assertIsNone(current_quote_if_fresh("yahoo", "SWDA.MI"))


class QuoteDayTests(unittest.TestCase):
    """Il giorno di una quotazione e' locale, l'istante e' UTC.

    Niente database: e' una conversione, e va letta come tale. Il caso che conta
    e' mezzanotte e mezza: con un fuso positivo (l'Italia) quell'istante in UTC
    cade nel giorno prima, quindi la vecchia lettura -- i primi dieci caratteri
    della stringa -- sbagliava giorno. Questo test lo dimostra a qualunque ora lo
    si lanci, non solo di notte.
    """

    def test_half_past_midnight_is_today(self) -> None:
        local = (
            datetime.now()
            .astimezone()
            .replace(hour=0, minute=30, second=0, microsecond=0)
        )
        written_as_utc = local.astimezone(UTC).isoformat()

        self.assertEqual(quote_day(written_as_utc), local.date().isoformat())

    def test_an_unreadable_moment_has_no_day(self) -> None:
        self.assertIsNone(quote_day("stanotte"))
        self.assertIsNone(quote_day(None))


class ValuationTests(QuoteCacheTestCase):
    """Chi vince fra la quotazione e la chiusura, e perche'."""

    def test_todays_quote_beats_yesterdays_close(self) -> None:
        """E' il caso per cui tutto questo esiste: il portafoglio vale adesso."""
        upsert_prices("morningstar", "0P0000N5XS", [_close(self._day(1), 100.0)])
        self._quote(0, 105.0)

        price = resolve_latest_price(_ETF)

        self.assertAlmostEqual(float(price["price"]), 105.0)
        self.assertTrue(price["is_live"])

    def test_todays_close_beats_todays_quote(self) -> None:
        """Quando la chiusura del giorno arriva, la fotografia di meta' seduta
        ha finito il suo lavoro."""
        upsert_prices("morningstar", "0P0000N5XS", [_close(self._day(0), 100.0)])
        self._quote(0, 105.0)

        price = resolve_latest_price(_ETF)

        self.assertAlmostEqual(float(price["price"]), 100.0)
        self.assertFalse(price.get("is_live"))

    def test_a_quote_alone_valorises_a_position_with_no_history(self) -> None:
        self._quote(0, 105.0)

        price = resolve_latest_price(_ETF)

        self.assertAlmostEqual(float(price["price"]), 105.0)

    def test_without_a_quote_nothing_changes(self) -> None:
        """Regressione: finche' nessuno preme il pulsante, la valorizzazione e'
        quella di sempre."""
        upsert_prices("morningstar", "0P0000N5XS", [_close(self._day(2), 100.0)])

        price = resolve_latest_price(_ETF)

        self.assertAlmostEqual(float(price["price"]), 100.0)
        self.assertEqual(price["trade_date"], self._day(2))
        self.assertFalse(price.get("is_live"))

    def test_a_quote_read_after_midnight_is_still_of_today(self) -> None:
        """Le quotazioni si scrivono in UTC, le sedute hanno una data locale.
        Confrontarle come stringhe faceva perdere, fra mezzanotte e le due del
        mattino in Italia, una quotazione appena letta contro la chiusura del
        giorno prima: due ore di prezzo sbagliato, e una suite che passava o
        falliva a seconda dell'ora in cui la si lanciava.
        """
        upsert_prices("morningstar", "0P0000N5XS", [_close(self._day(1), 100.0)])
        # Adesso, qualunque ora sia: e' il caso che rompeva solo di notte.
        self._quote(0, 105.0)

        price = resolve_latest_price(_ETF)

        self.assertAlmostEqual(float(price["price"]), 105.0)
        self.assertEqual(price["trade_date"], self._day(0))
        self.assertTrue(price["is_live"])

    def test_the_live_price_wins_even_from_another_provider(self) -> None:
        """Il motivo dei due passaggi: la serie sta su Morningstar, la
        quotazione su Yahoo. Scorrendo le rotte in ordine ci si fermerebbe alla
        prima che ha un numero, e la quotazione non verrebbe mai guardata.
        """
        upsert_prices("morningstar", "0P0000N5XS", [_close(self._day(1), 100.0)])
        self._quote(0, 105.0, symbol="SWDA.MI")

        price = resolve_latest_price(_ETF)

        self.assertAlmostEqual(float(price["price"]), 105.0)


class RefreshQuoteTests(QuoteCacheTestCase):
    def test_a_bond_says_why_it_has_no_live_price(self) -> None:
        outcome = refresh_quote(CARD_ID, _BOND)

        self.assertEqual(outcome.status, "unavailable")
        self.assertIn("ultima chiusura", outcome.message)

    def test_a_certificate_quote_lands_in_cache(self) -> None:
        quote = {
            "price": 120.9,
            "previous_close": 120.0,
            "change_pct": 0.75,
            "currency": "EUR",
            # Borsa Italiana non dice l'ora dello scambio: solo quella di lettura.
            "fetched_at": datetime.now(UTC).isoformat(),
        }
        with patch(
            "app.services.current_quotes.BorsaItalianaCertificateService"
        ) as service:
            service.return_value.fetch_quote.return_value = quote
            outcome = refresh_quote(CARD_ID, _CERTIFICATE)

        self.assertEqual(outcome.status, "updated")
        stored = get_current_quote("borsaitaliana", "XS2725065580")
        self.assertAlmostEqual(float(stored["price"]), 120.9)
        self.assertIsNone(stored["quoted_at"])
        self.assertEqual(stored["fetched_at"], quote["fetched_at"])

    def test_a_closed_market_is_not_a_failure(self) -> None:
        """Fuori dalle contrattazioni non c'e' un prezzo di adesso, e non e' un
        guasto: c'e' la chiusura, che e' meglio."""
        with patch(
            "app.services.current_quotes.BorsaItalianaCertificateService"
        ) as service:
            service.return_value.fetch_quote.return_value = None
            outcome = refresh_quote(CARD_ID, _CERTIFICATE)

        self.assertEqual(outcome.status, "unavailable")
        self.assertIsNone(get_current_quote("borsaitaliana", "XS2725065580"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
