"""Dove stanno i prezzi di una scheda: chi scrive e chi legge devono dire lo stesso.

L'invariante che questi test difendono e' uno solo, ed e' quello che mancava:
*la rotta su cui si scrive deve essere fra quelle che poi si leggono*. Quando non
lo era, l'errore non si vedeva -- nessuna eccezione, nessun messaggio -- si
vedeva solo una posizione che diceva "nessun prezzo in cache" subito dopo un
aggiornamento riuscito.
"""

from __future__ import annotations

import unittest

from app.services.price_routing import (
    PriceRoute,
    default_price_provider,
    price_symbol_for_card,
    read_routes,
    write_route,
    yahoo_symbol_for_card,
)

CARD_ID = "card-1"


def _card(**overrides: object) -> dict[str, object]:
    card: dict[str, object] = {
        "instrument_type": "etf",
        "primary_identifier": "IE00B4L5Y983",
        "primary_identifier_type": "isin",
        "isin": "IE00B4L5Y983",
        "morningstar_security_id": "0P0000N5XS",
        "canonical_symbol": "SWDA",
        "exchange": "Borsa Italiana",
        "yahoo_symbol": None,
    }
    card.update(overrides)
    return card


#: Una scheda per tipo, come nascono davvero dalla creazione.
CARDS = {
    "etf": _card(),
    "fund": _card(instrument_type="fund", canonical_symbol=None, exchange=None),
    "stock": _card(
        instrument_type="stock",
        primary_identifier="ENI.MI",
        primary_identifier_type="ticker",
        isin=None,
        morningstar_security_id=None,
        canonical_symbol="ENI",
    ),
    "index": _card(
        instrument_type="index",
        primary_identifier="^GSPC",
        primary_identifier_type="ticker",
        isin=None,
        morningstar_security_id=None,
        canonical_symbol=None,
        exchange=None,
    ),
    "bond": _card(
        instrument_type="bond",
        primary_identifier="IT0005425233",
        isin="IT0005425233",
        morningstar_security_id=None,
        canonical_symbol=None,
        exchange=None,
    ),
    "certificate": _card(
        instrument_type="certificate",
        primary_identifier="XS2725065580",
        isin="XS2725065580",
        morningstar_security_id=None,
        canonical_symbol=None,
        exchange=None,
    ),
}


class WriteIsReadableTests(unittest.TestCase):
    """L'invariante: si scrive dove si legge."""

    def test_every_type_writes_where_it_reads(self) -> None:
        for name, card in CARDS.items():
            with self.subTest(instrument_type=name):
                route = write_route(CARD_ID, card)
                self.assertIsNotNone(route, f"{name}: nessuna rotta di scrittura")
                self.assertIn(
                    route,
                    read_routes(CARD_ID, card),
                    f"{name}: si scrive su {route}, ma chi legge non ci passa mai",
                )

    def test_a_bond_with_a_hand_written_ticker_writes_on_yahoo(self) -> None:
        """Chi scrive un ticker su un bond lo fa perche' sul MOT non c'e'."""
        card = CARDS["bond"] | {"yahoo_symbol": "btp33.mi"}

        route = write_route(CARD_ID, card)

        self.assertEqual(route, PriceRoute("yahoo", "BTP33.MI"))
        self.assertIn(route, read_routes(CARD_ID, card))

    def test_a_certificate_ignores_a_leftover_ticker(self) -> None:
        """Su Yahoo i certificati non ci sono: un ticker rimasto li' dirotterebbe
        la scrittura su una fonte vuota."""
        card = CARDS["certificate"] | {"yahoo_symbol": "ABC.MI"}

        route = write_route(CARD_ID, card)

        self.assertEqual(route, PriceRoute("borsaitaliana", "XS2725065580"))


class ReadOrderTests(unittest.TestCase):
    def test_the_manual_price_closes_the_line(self) -> None:
        """Un prezzo digitato non deve vincere su una serie intera."""
        routes = read_routes(CARD_ID, CARDS["etf"])

        self.assertEqual(routes[-1], PriceRoute("manual", CARD_ID))

    def test_morningstar_comes_first_and_uses_the_listing_id(self) -> None:
        routes = read_routes(CARD_ID, CARDS["etf"])

        self.assertEqual(routes[0], PriceRoute("morningstar", "0P0000N5XS"))

    def test_a_card_without_a_valid_isin_does_not_blow_up(self) -> None:
        """Un'azione un ISIN non ce l'ha, e non e' un errore: e' una rotta in meno."""
        routes = read_routes(CARD_ID, CARDS["stock"])

        self.assertNotIn("borsaitaliana", [route.provider for route in routes])
        self.assertIn(PriceRoute("yahoo", "ENI.MI"), routes)

    def test_an_isin_that_is_not_an_isin_is_read_anyway_but_not_written(self) -> None:
        """Un codice di controllo sbagliato non deve nascondere una serie gia' in cache.

        In lettura la chiave e' quella che c'e' scritto: pretendere qui un ISIN
        valido renderebbe invisibile una serie gia' scaricata. In scrittura no:
        li' si sta per chiamare Borsa Italiana, e chiedere un codice storto e'
        una richiesta a vuoto.
        """
        card = CARDS["bond"] | {"isin": "IT0005611191", "primary_identifier": None}

        self.assertIn(
            PriceRoute("borsaitaliana", "IT0005611191"), read_routes(CARD_ID, card)
        )
        self.assertIsNone(write_route(CARD_ID, card))


class YahooSymbolTests(unittest.TestCase):
    def test_the_hand_written_ticker_wins(self) -> None:
        card = CARDS["etf"] | {"yahoo_symbol": "swda.l"}

        self.assertEqual(yahoo_symbol_for_card(card), "SWDA.L")

    def test_the_listing_suffix_is_added(self) -> None:
        """'SWDA' su Borsa Italiana e' 'SWDA.MI': senza il suffisso si cerca
        sotto una chiave diversa da quella scritta."""
        self.assertEqual(yahoo_symbol_for_card(CARDS["etf"]), "SWDA.MI")

    def test_an_isin_is_not_a_ticker(self) -> None:
        """Il primary_identifier di un ETF e' l'ISIN, e a Yahoo non dice niente."""
        card = CARDS["etf"] | {"canonical_symbol": None, "exchange": None}

        self.assertIsNone(yahoo_symbol_for_card(card))

    def test_a_bond_has_no_ticker_unless_someone_writes_it(self) -> None:
        self.assertIsNone(yahoo_symbol_for_card(CARDS["bond"]))


class DefaultProviderTests(unittest.TestCase):
    def test_each_type_has_its_own_source(self) -> None:
        self.assertEqual(default_price_provider("etf"), "morningstar")
        self.assertEqual(default_price_provider("fund"), "morningstar")
        self.assertEqual(default_price_provider("stock"), "yahoo")
        self.assertEqual(default_price_provider("index"), "yahoo")
        self.assertEqual(default_price_provider("bond"), "borsaitaliana")
        self.assertEqual(default_price_provider("certificate"), "borsaitaliana")

    def test_the_manual_symbol_is_the_card_id(self) -> None:
        self.assertEqual(
            price_symbol_for_card(CARD_ID, CARDS["etf"], "manual"), CARD_ID
        )


if __name__ == "__main__":
    unittest.main()
