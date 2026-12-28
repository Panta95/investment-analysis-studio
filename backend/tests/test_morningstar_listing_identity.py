"""Un ISIN non identifica un listing: la stessa ETF e' quotata in piu' valute.

Questi test coprono il difetto che ne nasceva. La serie storica di un ETF viveva
in cache sotto l'ISIN, ma il listing da cui scaricarla veniva scelto per indice
('item_range') dentro i risultati di ricerca Morningstar, il cui ordine dipende
dal pageSize della chiamata. Bastava aggiornare i prezzi dall'analisi per
ritrovarsi, sotto una scheda dichiarata in dollari, il NAV della classe in euro:
una valorizzazione sbagliata del 12%, e in silenzio.
"""

from __future__ import annotations

import unittest

import _temp
from app.db.cache import get_instrument, upsert_instrument
from app.db.instrument_cards import insert_instrument_card
from app.services.morningstar import MorningstarDataError, _resolve_fund
from app.services.price_symbols import canonical_symbol, morningstar_symbol

ISIN = "IE00B4L5Y983"
USD_LISTING = "0P0000TSO8"
EUR_LISTING = "0P0000N5XS"


def _insert_card(**overrides: object) -> dict:
    """Scheda minima valida: le colonne NOT NULL vogliono comunque un valore."""
    card = {
        "name": "iShares Core MSCI World",
        "instrument_type": "etf",
        "primary_identifier": ISIN,
        "primary_identifier_type": "isin",
        "isin": ISIN,
        "morningstar_item_range": 0,
        "status": "active",
        **overrides,
    }
    return insert_instrument_card(card)


class _FakeFund:
    """Il Fund che mstarpy restituisce: quello che conta e' il 'code'."""

    def __init__(self, code: str) -> None:
        self.code = code
        self.name = "iShares Core MSCI World UCITS ETF USD (Acc)"
        self.isin = ISIN
        self.asset_type = "etf"


class PriceSymbolTests(_temp.IsolatedDataTestCase):
    def test_security_id_wins_over_isin(self) -> None:
        card = {"isin": ISIN, "morningstar_security_id": USD_LISTING}
        self.assertEqual(morningstar_symbol(card), USD_LISTING)

    def test_isin_is_the_fallback_for_cards_without_a_listing(self) -> None:
        self.assertEqual(morningstar_symbol({"isin": ISIN}), ISIN)

    def test_isin_is_translated_into_the_listing_of_its_card(self) -> None:
        """Le watchlist salvate indicano l'ISIN: deve continuare a trovare i prezzi."""
        _insert_card(morningstar_security_id=USD_LISTING, currency="USD")
        self.assertEqual(canonical_symbol("morningstar", ISIN), USD_LISTING)

    def test_other_providers_are_left_alone(self) -> None:
        self.assertEqual(canonical_symbol("yahoo", "SWDA.MI"), "SWDA.MI")

    def test_an_isin_without_a_card_stays_as_it_is(self) -> None:
        self.assertEqual(canonical_symbol("morningstar", ISIN), ISIN)


class FundIdentityTests(unittest.TestCase):
    """Il listing ottenuto va verificato, non dato per scontato."""

    def test_a_pinned_listing_is_fetched_by_security_id(self) -> None:
        created: list[tuple[str, int]] = []

        class FakeMstarpy:
            @staticmethod
            def Funds(identifier: str, itemRange: int = 0, **_: object) -> _FakeFund:
                created.append((identifier, itemRange))
                return _FakeFund(identifier)

        fund, item_range, _selected = _resolve_fund(
            FakeMstarpy,
            session=object(),
            identifier=ISIN,
            morningstar_identifiers={"morningstar_security_id": USD_LISTING},
            fallback_item_range=0,
        )

        # Si cerca il securityID, non l'ISIN: nessun indice posizionale in mezzo.
        self.assertEqual(created, [(USD_LISTING, 0)])
        self.assertEqual(fund.code, USD_LISTING)
        self.assertEqual(item_range, 0)

    def test_a_listing_that_does_not_match_the_pin_is_refused(self) -> None:
        """Meglio un errore che scrivere il NAV sbagliato sotto la scheda giusta."""

        class WrongListingMstarpy:
            @staticmethod
            def Funds(identifier: str, itemRange: int = 0, **_: object) -> _FakeFund:
                # Morningstar risponde con un altro listing: la classe in euro.
                return _FakeFund(EUR_LISTING)

        with self.assertRaises(MorningstarDataError) as raised:
            _resolve_fund(
                WrongListingMstarpy,
                session=object(),
                identifier=ISIN,
                morningstar_identifiers={"morningstar_security_id": USD_LISTING},
                fallback_item_range=0,
            )

        message = str(raised.exception)
        self.assertIn(EUR_LISTING, message)
        self.assertIn(USD_LISTING, message)


def _search_row(name: str, currency: str, security_id: str) -> dict[str, object]:
    """Una riga dello screener Morningstar, nella forma che _run_search riceve."""
    return {
        "type": "security",
        "score": 20.0,
        "value": {
            "isin": ISIN,
            "ticker": "SWDA",
            "name": name,
            "exchange": "XLON",
            "investmentType": "FE",
            "baseCurrency": currency,
            "securityID": security_id,
        },
    }


class _FakeSearchSession:
    """Lo screener risponde sempre con gli stessi risultati: due listing."""

    def __init__(self, results: list[dict[str, object]]) -> None:
        self.results = results

    def screener_universe(self, term: str, **_kwargs: object) -> object:
        return self.results


class _BrokenMstarpy:
    """mstarpy non riesce a creare il Fund, qualunque cosa gli si chieda."""

    @staticmethod
    def Funds(identifier: str, itemRange: int = 0, **_: object) -> _FakeFund:
        raise ValueError("no funds found")


class GuidedListingTests(unittest.TestCase):
    """Un ISIN con piu' listing: l'indice scelto va onorato, e il fallimento guidato."""

    def _two_listings(self) -> _FakeSearchSession:
        return _FakeSearchSession(
            [
                _search_row("iShares Core MSCI World USD", "USD", USD_LISTING),
                _search_row("iShares Core MSCI World EUR", "EUR", EUR_LISTING),
            ]
        )

    def test_the_chosen_index_is_anchored_to_its_security_id(self) -> None:
        created: list[tuple[str, int]] = []

        class FakeMstarpy:
            @staticmethod
            def Funds(identifier: str, itemRange: int = 0, **_: object) -> _FakeFund:
                created.append((identifier, itemRange))
                return _FakeFund(identifier)

        fund, item_range, _selected = _resolve_fund(
            FakeMstarpy,
            session=self._two_listings(),
            identifier=ISIN,
            morningstar_identifiers=None,
            fallback_item_range=1,
        )

        # L'indice 1 e' il listing EUR nei NOSTRI risultati di ricerca: la
        # creazione passa dal suo securityID, non dall'ordine interno di
        # mstarpy, che dipende dal pageSize e puo' non coincidere col nostro.
        self.assertEqual(created, [(EUR_LISTING, 0)])
        self.assertEqual(fund.code, EUR_LISTING)
        self.assertEqual(item_range, 1)

    def test_the_failure_lists_the_listings_found(self) -> None:
        with self.assertRaises(MorningstarDataError) as raised:
            _resolve_fund(
                _BrokenMstarpy,
                session=self._two_listings(),
                identifier=ISIN,
                morningstar_identifiers=None,
                fallback_item_range=0,
            )

        message = str(raised.exception)
        # Il menu: ogni listing col suo indice, la valuta e il securityID.
        self.assertIn("[0]", message)
        self.assertIn("[1]", message)
        self.assertIn(USD_LISTING, message)
        self.assertIn(EUR_LISTING, message)
        self.assertIn("item_range", message)
        self.assertNotIn("prova un item_range diverso", message)

    def test_without_search_results_the_error_stays_plain(self) -> None:
        # session senza screener_universe: _safe_search assorbe e non trova niente.
        with self.assertRaises(MorningstarDataError) as raised:
            _resolve_fund(
                _BrokenMstarpy,
                session=object(),
                identifier=ISIN,
                morningstar_identifiers=None,
                fallback_item_range=0,
            )

        self.assertIn("non trova nessun listing", str(raised.exception))


class InstrumentMetadataTests(_temp.IsolatedDataTestCase):
    def test_a_missing_currency_never_wipes_the_known_one(self) -> None:
        """Era cosi' che la valuta si azzerava, e i NAV in dollari passavano per euro."""
        upsert_instrument(
            {
                "provider": "morningstar",
                "symbol": USD_LISTING,
                "display_name": "iShares Core MSCI World",
                "currency": "USD",
                "quote_type": "etf",
                "exchange_name": "XLON",
                "last_synced_at": "2026-07-01T00:00:00+00:00",
            }
        )
        upsert_instrument(
            {
                "provider": "morningstar",
                "symbol": USD_LISTING,
                "display_name": None,
                "currency": None,
                "quote_type": None,
                "exchange_name": None,
                "last_synced_at": "2026-07-02T00:00:00+00:00",
            }
        )

        stored = get_instrument("morningstar", USD_LISTING)
        assert stored is not None
        self.assertEqual(stored["currency"], "USD")
        self.assertEqual(stored["display_name"], "iShares Core MSCI World")
        self.assertEqual(stored["last_synced_at"], "2026-07-02T00:00:00+00:00")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
