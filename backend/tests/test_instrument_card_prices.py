"""Da quale fonte e da quando una scheda scarica i prezzi (services/instrument_card_prices.py)."""

from __future__ import annotations

import unittest
from datetime import date
from unittest.mock import patch

from _card_support import (
    EMPTY_REFRESH,
    CardTestCase,
    FakeMorningstarProfileService,
)
from app.schemas.instrument_card import (
    InstrumentCardCreateRequest,
)
from app.services.instrument_cards import InstrumentCardError, InstrumentCardService
from app.services.market_data import AnalysisService


class CardPriceRefreshTests(CardTestCase):
    def test_refresh_prices_rejects_a_matured_fund(self) -> None:
        """Un ETF a scadenza, dopo la liquidazione, non quota piu' da nessuna
        parte: non c'e' niente da scaricare, e dirlo e' meglio che provarci."""
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService()
        )
        with self.assertRaisesRegex(InstrumentCardError, "scaduto"):
            service.refresh_prices(self._matured_card("etf"))

    def test_refresh_prices_still_downloads_a_matured_bond(self) -> None:
        """Di un'obbligazione rimborsata Borsa Italiana conserva la serie.

        Prima veniva rifiutata insieme agli ETF a scadenza, perche' senza una
        fonte non c'era davvero niente da chiedere. Ora ricostruire quella storia
        e' l'unico modo di vedere com'e' andato un titolo tenuto fino alla fine
        -- e senza, la sua curva resterebbe un buco anche a posteriori.

        Il download si ferma alla scadenza, e la chiusura del giorno del rimborso
        -- che il MOT non pubblica -- e' il corso di rimborso della scheda.
        """
        from app.db.cache import get_latest_price

        card_id = self._matured_card("bond")
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService()
        )
        with patch.object(
            AnalysisService, "refresh_history", return_value=EMPTY_REFRESH
        ) as refresh:
            response = service.refresh_prices(card_id)

        request = refresh.call_args.args[0]
        self.assertEqual(request.provider, "borsaitaliana")
        self.assertEqual(request.symbol, "IT0005217390")
        self.assertEqual(request.end_date, date(2020, 1, 1))
        self.assertEqual(response.results[0].status, "updated")
        self.assertEqual(response.results[0].last_date, "2020-01-01")
        closing = get_latest_price("manual", card_id)
        self.assertEqual(closing["trade_date"], "2020-01-01")
        self.assertEqual(closing["price"], 99.0)

    def test_a_closed_matured_bond_is_not_downloaded_again(self) -> None:
        """Chiusa la serie al rimborso non c'e' piu' niente da aspettare."""
        card_id = self._matured_card("bond")
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService()
        )
        with patch.object(
            AnalysisService, "refresh_history", return_value=EMPTY_REFRESH
        ) as refresh:
            service.refresh_prices(card_id)
            again = service.refresh_prices(card_id)
        self.assertEqual(refresh.call_count, 1)
        self.assertEqual(again.results[0].status, "skipped")
        self.assertEqual(again.results[0].last_date, "2020-01-01")
        self.assertIn("serie chiusa", again.results[0].message)

    def test_a_silent_provider_does_not_keep_a_matured_bond_open(self) -> None:
        """Se il fornitore non risponde piu', la chiusura al rimborso si scrive."""
        from app.services.errors import MarketDataError

        card_id = self._matured_card("bond", redemption_price=None)
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService()
        )
        with patch.object(
            AnalysisService,
            "refresh_history",
            side_effect=MarketDataError("nessuna riga"),
        ):
            response = service.refresh_prices(card_id)
        self.assertEqual(response.results[0].status, "updated")
        self.assertIn("100", response.results[0].message)
        self.assertIn("nessuna riga", response.results[0].message)

    def test_refresh_prices_prefers_an_explicit_yahoo_ticker(self) -> None:
        """Un ticker scritto a mano e' una scelta, e serve ai titoli fuori dal MOT."""
        card_id = self._matured_card("bond", yahoo_symbol="XS123.MI")
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService()
        )
        with patch.object(
            AnalysisService, "refresh_history", return_value=EMPTY_REFRESH
        ) as refresh:
            service.refresh_prices(card_id)

        request = refresh.call_args.args[0]
        self.assertEqual(request.provider, "yahoo")
        self.assertEqual(request.symbol, "XS123.MI")

    def test_certificate_prices_land_under_the_isin(self) -> None:
        """La serie va dove i portafogli la cercano gia'.

        'resolve_latest_price' prova ('borsaitaliana', ISIN) per qualunque
        scheda con un ISIN: scrivendo li', un certificato viene valorizzato
        senza che portfolios.py sappia che i certificati esistono.
        """
        from app.db.cache import get_latest_price

        card = self._certificate()
        response = self._certificate_service().refresh_prices(card.id)

        self.assertEqual(response.provider, "borsaitaliana")
        price = get_latest_price("borsaitaliana", "XS2725065580")
        self.assertIsNotNone(price)
        self.assertAlmostEqual(float(price["price"]), 120.9)

    def test_refresh_prices_still_downloads_a_matured_certificate(self) -> None:
        """Come per le obbligazioni: la serie fino al rimborso esiste ancora.

        Il blocco sugli strumenti scaduti nacque per gli ETF a scadenza, che
        dopo la liquidazione non quotano piu' da nessuna parte. Qui la storia
        c'e', ed e' l'unico modo di vedere com'e' andato il titolo. Il
        controvalore resta comunque quello che decide matured_price.
        """
        card_id = self._matured_card("certificate")
        # Nessun 'scaduto': la richiesta arriva alla fonte.
        response = self._certificate_service().refresh_prices(card_id)
        self.assertEqual(response.provider, "borsaitaliana")

    def test_a_matured_certificate_closes_at_its_redemption_price(self) -> None:
        """Un certificato richiamato esce dai listini, e la serie sparisce presto.

        Con il prezzo di rimborso sulla scheda la chiusura del giorno del rimborso
        si conosce, come per un'obbligazione: si scrive anche se il fornitore non
        ha piu' niente, e dal giro dopo la serie e' chiusa. Il prezzo e' in euro
        per certificato, non in percentuale.
        """
        from app.db.cache import get_latest_price
        from app.services.errors import MarketDataError

        card_id = self._matured_card("certificate", redemption_price=1000.0)
        service = self._certificate_service()
        with patch.object(
            AnalysisService,
            "refresh_history",
            side_effect=MarketDataError("non risulta quotato"),
        ):
            response = service.refresh_prices(card_id)
            again = service.refresh_prices(card_id)

        self.assertEqual(response.results[0].status, "updated")
        self.assertIn("1000", response.results[0].message)
        closing = get_latest_price("manual", card_id)
        self.assertEqual(closing["trade_date"], "2020-01-01")
        self.assertEqual(closing["price"], 1000.0)
        self.assertEqual(again.results[0].status, "skipped")
        self.assertIn("serie chiusa", again.results[0].message)

    def test_a_matured_certificate_without_redemption_price_is_not_closed(self) -> None:
        """Quanto rimborsa un certificato dipende dal sottostante: non lo si inventa."""
        from app.db.cache import get_latest_price

        card_id = self._matured_card("certificate", redemption_price=None)
        self._certificate_service().refresh_prices(card_id)
        self.assertIsNone(get_latest_price("manual", card_id))

    def test_a_closed_market_answers_without_an_error(self) -> None:
        """A mercato chiuso vale l'ultima chiusura: non e' un errore.

        La quotazione si legge a ogni apertura della scheda, e un 400 faceva
        finire fra gli avvisi della diagnostica ogni certificato aperto la sera.
        """
        card = self._certificate()
        with patch(
            "app.services.current_quotes.BorsaItalianaCertificateService"
        ) as source:
            source.return_value.fetch_quote.return_value = None
            result = InstrumentCardService(
                morningstar_service=FakeMorningstarProfileService()
            ).quote(card.id)
        self.assertIsNone(result.price)
        self.assertIsNone(result.error)
        self.assertIn("Mercato chiuso", result.note or "")

    def test_a_certificate_never_falls_back_to_yahoo(self) -> None:
        """Un certificato su Yahoo non c'e', e il suo identificativo e' un ISIN.

        Senza questa distinzione l'ISIN verrebbe usato come ticker, e la scheda
        cercherebbe i prezzi sotto un simbolo che non esiste.
        """
        from app.services.price_routing import (
            price_symbol_for_card as _price_symbol_for_card,
        )

        card = {
            "instrument_type": "certificate",
            "isin": "XS2725065580",
            "primary_identifier": "XS2725065580",
        }
        self.assertIsNone(_price_symbol_for_card("c-1", card, "yahoo"))
        self.assertEqual(
            _price_symbol_for_card("c-1", card, "borsaitaliana"), "XS2725065580"
        )

    def test_refresh_prices_downloads_morningstar_from_earliest_start(self) -> None:
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService()
        )
        created = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IE00BGV5VN51",
                primary_identifier_type="isin",
                isin="IE00BGV5VN51",
                name="Xtrackers Artificial Intelligence & Big Data UCITS ETF 1C",
            )
        )

        response = service.refresh_prices(created.id)

        self.assertEqual(response.provider, "morningstar")
        self.assertEqual(response.start_date, date(1900, 1, 1))
        self.assertEqual(response.results[0].rows_received, 2)
        self.assertEqual(response.results[0].after["min_date"], "2020-01-02")


if __name__ == "__main__":
    unittest.main()
