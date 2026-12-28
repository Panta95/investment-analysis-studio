from __future__ import annotations

import datetime as dt
import os
import unittest
from typing import ClassVar
from unittest.mock import patch

from _borsa_support import FakeResponse, search_page
from app.services.borsa_italiana import (
    BorsaItalianaCertificateService,
    BorsaItalianaDataError,
    BorsaItalianaDataService,
    BorsaItalianaListing,
    BorsaItalianaNotFoundError,
    _certificate_profile_from_fields,
    _profile_from_fields,
    _timeframe_for,
    certificate_period_for,
    resolve_listing,
)
from app.services.borsa_italiana_parsing import iso_date, maturity_date, page_fields
from app.services.price_validation import PriceValidationError
from app.services.providers import (
    BorsaItalianaCertificateProvider,
    BorsaItalianaProvider,
    DataProviderError,
    get_provider,
)

# Una giornata come la restituisce il servizio grafici:
# [timestamp_ms, riferimento, apertura, massimo, minimo, ultimo, volume].
# I valori sono quelli veri del 23/07/2026 su IT0005425233, dove riferimento
# (56,8) e ultimo (56,85) divergono: e' il caso che distingue le due colonne.
_ROW_23 = [1784764800000, 56.8, 57.03, 57.1, 56.76, 56.85, 19465000]
_ROW_22 = [1784678400000, 57.11, 56.88, 57.13, 56.77, 57.11, 23911000]


def _chart(rows: object) -> FakeResponse:
    return FakeResponse({"d": rows})


class TimeframeTests(unittest.TestCase):
    """La finestra e' l'unica leva: il servizio ignora FromDate e ToDate."""

    def _for(self, days: int) -> str:
        end = dt.date(2026, 7, 23)
        return _timeframe_for(end - dt.timedelta(days=days), end)

    def test_the_narrowest_window_that_covers_the_span_wins(self) -> None:
        self.assertEqual(self._for(0), "1y")
        self.assertEqual(self._for(14), "1y")
        self.assertEqual(self._for(364), "1y")
        self.assertEqual(self._for(400), "3y")
        self.assertEqual(self._for(4 * 365), "5y")
        self.assertEqual(self._for(9 * 365), "10y")

    def test_beyond_ten_years_asks_for_the_widest_one(self) -> None:
        # Chi parte dal 1900 -- e' cosi' che refresh_prices chiede "tutto" --
        # non deve ottenere un errore: ottiene quanto la fonte conserva.
        self.assertEqual(self._for(60 * 365), "10y")


class CertificatePeriodTests(unittest.TestCase):
    """Come sopra, per l'altra API di Borsa Italiana: altre etichette, stessa idea."""

    def _for(self, days: int) -> str:
        end = dt.date(2026, 7, 23)
        return certificate_period_for(end - dt.timedelta(days=days), end)

    def test_a_daily_update_asks_for_a_month(self) -> None:
        """E' il caso che si ripaga: prima si chiedeva MAX ogni volta, cioe'
        milleduecento righe per aggiungerne una."""
        self.assertEqual(self._for(1), "1M")
        self.assertEqual(self._for(30), "1M")

    def test_the_narrowest_window_that_covers_the_span_wins(self) -> None:
        self.assertEqual(self._for(60), "3M")
        self.assertEqual(self._for(200), "1Y")
        self.assertEqual(self._for(500), "2Y")
        self.assertEqual(self._for(3 * 365), "5Y")

    def test_beyond_five_years_asks_for_everything(self) -> None:
        self.assertEqual(self._for(60 * 365), "MAX")


class CertificateProviderDispatchTests(unittest.TestCase):
    """Sotto 'borsaitaliana' ci sono due servizi, e il simbolo non basta a sceglierli.

    Un ISIN e' un ISIN: e' il tipo della scheda a dire se il titolo sta sul MOT
    o su SeDeX. Prima questa decisione si prendeva fuori dal registro, ed e' il
    motivo per cui i certificati non avevano l'incrementale.
    """

    def test_the_type_chooses_the_service(self) -> None:
        self.assertIsInstance(
            get_provider("borsaitaliana", instrument_type="certificate"),
            BorsaItalianaCertificateProvider,
        )
        self.assertIsInstance(
            get_provider("borsaitaliana", instrument_type="bond"),
            BorsaItalianaProvider,
        )

    def test_without_a_type_the_bond_service_stays_the_default(self) -> None:
        # Chi non passa il tipo e' chi non ha certificati per le mani: l'analisi
        # e le watchlist, che di ISIN Borsa Italiana conoscono solo i bond.
        self.assertIsInstance(get_provider("borsaitaliana"), BorsaItalianaProvider)

    def test_the_provider_asks_only_for_the_window_it_needs(self) -> None:
        end = dt.date(2026, 7, 23)
        with patch.object(
            BorsaItalianaCertificateService, "fetch_history"
        ) as fetch_history:
            fetch_history.return_value = _CertificatePayloadStub()
            BorsaItalianaCertificateProvider().download_history(
                "CH1139080464", end - dt.timedelta(days=3), end
            )

        self.assertEqual(
            fetch_history.call_args.kwargs["start_date"], end - dt.timedelta(days=3)
        )


class _CertificatePayloadStub:
    isin = "CH1139080464"
    mic = "SEDX"
    rows: ClassVar[list] = []
    instrument: ClassVar[dict] = {}


class HistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = BorsaItalianaDataService()
        self.start = dt.date(2026, 7, 1)
        self.end = dt.date(2026, 7, 23)

    def _fetch(self, response: FakeResponse, profile: dict | None = None):
        with (
            patch("app.services.borsa_italiana.requests.post", return_value=response),
            patch.object(
                BorsaItalianaDataService, "fetch_profile", return_value=profile or {}
            ),
            # Una risposta vuota del MOT fa cercare il titolo su EuroTLX: qui no.
            patch("app.services.borsa_italiana.resolve_listing", return_value=None),
        ):
            return self.service.fetch_history(
                "IT0005425233", start_date=self.start, end_date=self.end
            )

    def test_the_reference_price_becomes_the_close(self) -> None:
        payload = self._fetch(_chart([_ROW_22, _ROW_23]))
        last = payload.rows[-1]
        # 56,8 e' il prezzo di riferimento, quello con cui si valorizza; 56,85
        # e' l'ultimo contratto, e non deve finire in 'close'.
        self.assertEqual(last["close"], 56.8)
        self.assertNotEqual(last["close"], 56.85)
        self.assertEqual(last["trade_date"], "2026-07-23")
        self.assertEqual(last["open"], 57.03)
        self.assertEqual(last["high"], 57.1)
        self.assertEqual(last["low"], 56.76)
        self.assertEqual(last["volume"], 19465000)

    def test_adjusted_close_mirrors_the_close(self) -> None:
        # Un'obbligazione non ha serie total return, ma la colonna viene letta:
        # lasciarla vuota renderebbe la scheda inutilizzabile come riferimento.
        row = self._fetch(_chart([_ROW_23])).rows[0]
        self.assertEqual(row["adj_close"], row["close"])

    def test_the_isin_is_normalised_into_the_market_key(self) -> None:
        with (
            patch(
                "app.services.borsa_italiana.requests.post",
                return_value=_chart([_ROW_23]),
            ) as post,
            patch.object(BorsaItalianaDataService, "fetch_profile", return_value={}),
        ):
            self.service.fetch_history(
                "  it0005425233  ", start_date=self.start, end_date=self.end
            )
        sent = post.call_args.kwargs["json"]["request"]
        self.assertEqual(sent["Key"], "IT0005425233.MOT")
        self.assertEqual(sent["TimeFrame"], "1y")

    def test_an_empty_answer_says_what_to_check(self) -> None:
        # La fonte risponde 200 con un oggetto vuoto sia per un ISIN inesistente
        # sia per un titolo scaduto da oltre dieci anni: il messaggio deve
        # nominare entrambi, perche' dalla risposta non si distinguono.
        for empty in ({}, [], None):
            with self.subTest(empty=empty):
                with self.assertRaises(BorsaItalianaDataError) as caught:
                    self._fetch(_chart(empty))
                message = str(caught.exception)
                self.assertIn("dieci anni", message)
                self.assertIn("IT0005425233", message)

    def test_malformed_rows_reject_the_whole_batch(self) -> None:
        with self.assertRaises(PriceValidationError) as caught:
            self._fetch(_chart([["rotta"], _ROW_23, [None] * 7]))
        self.assertEqual(caught.exception.validation.rows_usable, 1)
        self.assertEqual(caught.exception.validation.rows_invalid, 2)

    def test_unreadable_json_is_reported_with_the_isin(self) -> None:
        with self.assertRaises(BorsaItalianaDataError) as caught:
            self._fetch(FakeResponse(ValueError("attesa una virgola")))
        self.assertIn("IT0005425233", str(caught.exception))

    def test_an_http_error_is_reported(self) -> None:
        with self.assertRaises(BorsaItalianaDataError) as caught:
            self._fetch(FakeResponse({"d": [_ROW_23]}, status_code=503))
        self.assertIn("503", str(caught.exception))

    def test_a_missing_isin_is_refused_before_the_network(self) -> None:
        with self.assertRaises(BorsaItalianaDataError):
            self.service.fetch_history("  ", start_date=self.start, end_date=self.end)

    def test_reversed_dates_are_refused(self) -> None:
        with self.assertRaises(BorsaItalianaDataError):
            self.service.fetch_history(
                "IT0005425233", start_date=self.end, end_date=self.start
            )

    def test_an_unreadable_profile_does_not_lose_the_prices(self) -> None:
        """I prezzi sono cio' che era stato chiesto: l'anagrafica e' un di piu'."""
        with (
            patch(
                "app.services.borsa_italiana.requests.post",
                return_value=_chart([_ROW_23]),
            ),
            patch.object(
                BorsaItalianaDataService,
                "fetch_profile",
                side_effect=BorsaItalianaDataError("pagina cambiata"),
            ),
        ):
            payload = self.service.fetch_history(
                "IT0005425233", start_date=self.start, end_date=self.end
            )
        self.assertEqual(len(payload.rows), 1)
        self.assertEqual(payload.instrument, {})


class ProfilePageTests(unittest.TestCase):
    _PAGE = """
        <table>
          <tr><th>Codice Isin</th><td>IT0005425233</td></tr>
          <tr><th>Denominazione</th><td>Btp Tf 1,7% St51 Eur</td></tr>
          <tr><th>Valuta di Negoziazione/ Liquidazione</th><td>EUR/EUR</td></tr>
          <tr><th>Mercato</th><td><span class="x">MOT</span></td></tr>
          <tr><th>Scadenza</th><td>01/09/51</td></tr>
          <tr><th>Lotto Minimo</th><td>1.000</td></tr>
          <tr><th>Vuoto</th><td>-</td></tr>
        </table>
    """

    def test_labels_and_values_are_paired(self) -> None:
        fields = page_fields(self._PAGE)
        self.assertEqual(fields["codiceisin"], "IT0005425233")
        self.assertEqual(fields["scadenza"], "01/09/51")
        # I tag di formattazione dentro la cella non devono rubare il valore.
        self.assertEqual(fields["mercato"], "MOT")
        # Un trattino e' un campo non valorizzato, non un valore.
        self.assertNotIn("vuoto", fields)

    def test_accented_labels_survive_a_broken_encoding(self) -> None:
        # La pagina non e' coerente con se stessa sugli accenti: confrontare il
        # testo grezzo farebbe perdere il campo per un carattere.
        for written in ("Periodicit&agrave; cedola", "Periodicit� cedola"):
            with self.subTest(written=written):
                fields = page_fields(f"<tr><th>{written}</th><td>Semestrale</td></tr>")
                self.assertEqual(list(fields.values()), ["Semestrale"])

    def test_the_traded_currency_drops_the_settlement_half(self) -> None:
        profile = _profile_from_fields(page_fields(self._PAGE))
        self.assertEqual(profile["currency"], "EUR")
        self.assertEqual(profile["name"], "Btp Tf 1,7% St51 Eur")
        self.assertEqual(profile["exchange"], "MOT")

    def test_a_page_without_tables_is_reported(self) -> None:
        with patch(
            "app.services.borsa_italiana.requests.get",
            return_value=FakeResponse(status_code=200),
        ):
            with self.assertRaises(BorsaItalianaDataError) as caught:
                BorsaItalianaDataService().fetch_profile("IT0005425233")
        self.assertIn("cambiata", str(caught.exception))

    def test_redirect_to_search_is_not_an_anagraphic_profile(self) -> None:
        response = FakeResponse(text=self._PAGE)
        response.url = (
            "https://www.borsaitaliana.it/borsa/obbligazioni/ricerca-avanzata.html"
        )
        with patch("app.services.borsa_italiana.requests.get", return_value=response):
            with self.assertRaises(BorsaItalianaNotFoundError):
                BorsaItalianaDataService().fetch_profile("IT0005514473")

    def test_wrong_isin_is_rejected_even_if_the_page_has_fields(self) -> None:
        with patch(
            "app.services.borsa_italiana.requests.get",
            return_value=FakeResponse(text=self._PAGE),
        ):
            with self.assertRaisesRegex(BorsaItalianaDataError, "non corrisponde"):
                BorsaItalianaDataService().fetch_profile("IT0005514473")


def _row(label: str, value: str = "") -> str:
    """Una riga come la scrive la scheda, valore anche vuoto."""
    return (
        f'<tr><td><span class="t-text"><strong>{label}</strong></span></td>'
        f'<td><span class="t-text -right"> {value} </span></td></tr>'
    )


#: Un BTP: dichiara la cedola PERIODALE e lascia vuota l'annua.
_BTP_PAGE = (
    "<table>"
    + "".join(
        [
            _row("Codice Isin", "IT0005425233"),
            _row("Denominazione", "Btp Tf 1,7% St51 Eur"),
            _row("Emittente", "REPUBLIC OF ITALY"),
            _row("Tipologia", "Titoli di stato italiani"),
            _row("Scadenza", "01/09/51"),
            _row("Lotto Minimo", "1.000"),
            _row("Valuta di Negoziazione/ Liquidazione", "EUR/EUR"),
            _row("Mercato", "MOT"),
            _row("Periodicit&agrave; cedola", "Semestrale"),
            _row("Base di Calcolo", "ACT/ACT (PERIODIC BASIS)"),
            _row("Modalit&agrave; di Negoziazione", "Corso Secco"),
            _row("Tasso Cedola Periodale", "0,85"),
            _row("Tasso Cedola su base Annua"),
        ]
    )
    + "</table>"
)

#: Un eurobond: l'opposto -- annua valorizzata, periodale vuota -- in valuta
#: estera e con un'altra convenzione di calcolo.
_EUROBOND_PAGE = (
    "<table>"
    + "".join(
        [
            _row("Codice Isin", "CA135087D358"),
            _row("Denominazione", "Canada Tf 2,75% Dc48 Cad"),
            _row("Emittente", "KINGDOM OF CANADA"),
            _row("Tipologia", "Eurobonds Republic of Italy"),
            _row("Scadenza", "01/12/48"),
            _row("Valuta di Negoziazione/ Liquidazione", "CAD/CAD"),
            _row("Mercato", "Euronext Access Milan"),
            _row("Periodicit&agrave; cedola", "Semestrale"),
            _row("Base di Calcolo", "ACT/365"),
            _row("Modalit&agrave; di Negoziazione", "Corso Secco"),
            _row("Tasso Cedola Periodale"),
            _row("Tasso Cedola su base Annua", "2,75"),
        ]
    )
    + "</table>"
)


class ProfileMappingTests(unittest.TestCase):
    def test_an_empty_cell_does_not_steal_the_next_field(self) -> None:
        """Il difetto che ha motivato l'estrazione per riga.

        Cercando le coppie su tutto il testo, una casella vuota non perde il
        proprio campo: fa scivolare l'accoppiamento, e l'etichetta si prende il
        contenuto della riga dopo. Sul titolo canadese il tasso periodale --
        vuoto -- si portava a casa l'etichetta 'Tasso Cedola su base Annua' come
        se fosse un numero. Un dato sbagliato in silenzio, non un dato mancante.
        """
        fields = page_fields(_EUROBOND_PAGE)
        self.assertNotIn("tassocedolaperiodale", fields)
        self.assertEqual(fields["tassocedolasubaseannua"], "2,75")
        # E la riga successiva resta al suo posto.
        self.assertEqual(fields["basedicalcolo"], "ACT/365")

    def test_the_annual_coupon_is_read_whichever_cell_holds_it(self) -> None:
        # Un BTP dichiara la periodale: 0,85 due volte l'anno fa 1,7.
        self.assertAlmostEqual(
            _profile_from_fields(page_fields(_BTP_PAGE))["coupon_rate"], 1.7
        )
        # Un eurobond dichiara direttamente l'annua.
        self.assertAlmostEqual(
            _profile_from_fields(page_fields(_EUROBOND_PAGE))["coupon_rate"], 2.75
        )

    def test_the_two_digit_year_takes_the_century_from_the_kind_of_date(self) -> None:
        # '51' e' il 2051 (scadenza), non il 1951: la scheda il secolo non lo dice.
        self.assertEqual(
            _profile_from_fields(page_fields(_BTP_PAGE))["maturity_date"],
            "2051-09-01",
        )
        # OAT 0,5% maggio 2072: una scadenza e' sempre del 2000, anche oltre il '70.
        self.assertEqual(iso_date("25/05/72"), "2072-05-25")
        self.assertEqual(iso_date("01/03/99"), "2099-03-01")
        # Un'emissione e' gia' avvenuta: '97 e' il 1997, '21 il 2021.
        self.assertEqual(iso_date("01/11/97", past=True), "1997-11-01")
        self.assertEqual(iso_date("26/03/21", past=True), "2021-03-26")
        self.assertEqual(iso_date("01/01/2072"), "2072-01-01")
        # Il nome di Borsa Italiana a volte ha l'anno intero: il secolo viene da li'.
        self.assertEqual(
            maturity_date("30/06/20", "Austria Tf 0,85% Gn2120 Eur"), "2120-06-30"
        )
        self.assertEqual(
            maturity_date("25/05/72", "Oat Tf 0,5% Mg72 Eur"), "2072-05-25"
        )
        self.assertEqual(
            maturity_date("01/09/51", "Btp Tf 1,7% St51 Eur"), "2051-09-01"
        )
        # Un anno nel nome con altre cifre finali non cambia la data.
        self.assertEqual(maturity_date("01/03/31", "Bond 2120 Mz31"), "2031-03-01")

    def test_numbers_use_the_italian_convention(self) -> None:
        profile = _profile_from_fields(page_fields(_BTP_PAGE))
        self.assertEqual(profile["min_lot"], 1000.0)

    def test_the_declared_conventions_are_carried_over(self) -> None:
        btp = _profile_from_fields(page_fields(_BTP_PAGE))
        eurobond = _profile_from_fields(page_fields(_EUROBOND_PAGE))
        # Dichiarate per titolo: assumerle uguali per tutti darebbe un rateo
        # giusto sulla maggioranza e sbagliato in silenzio sugli altri.
        self.assertEqual(btp["day_count_convention"], "ACT/ACT (PERIODIC BASIS)")
        self.assertEqual(eurobond["day_count_convention"], "ACT/365")
        self.assertEqual(btp["quotation_mode"], "clean")
        self.assertEqual(btp["coupon_frequency"], "semiannual")

    def test_the_issuer_type_is_left_unknown_when_the_page_is_confused(self) -> None:
        """La tipologia e' una categoria del sito, non un dato del titolo.

        Su un governativo canadese arriva a dire 'Eurobonds Republic of Italy'.
        Meglio None -- l'aliquota ricade sul 26% e si corregge sulla scheda --
        che un 12,5% dedotto da una stringa sbagliata.
        """
        self.assertEqual(
            _profile_from_fields(page_fields(_BTP_PAGE))["issuer_type"], "government"
        )
        self.assertIsNone(
            _profile_from_fields(page_fields(_EUROBOND_PAGE))["issuer_type"]
        )

    def test_the_currency_comes_from_the_traded_half(self) -> None:
        self.assertEqual(
            _profile_from_fields(page_fields(_EUROBOND_PAGE))["currency"], "CAD"
        )


class ProviderAdapterTests(unittest.TestCase):
    def test_metadata_carries_the_currency_read_from_the_page(self) -> None:
        # Darla per euro falserebbe il controvalore di un titolo dell'ExtraMOT
        # quotato in valuta estera, e nulla lo segnalerebbe.
        with (
            patch(
                "app.services.borsa_italiana.requests.post",
                return_value=_chart([_ROW_23]),
            ),
            patch.object(
                BorsaItalianaDataService,
                "fetch_profile",
                return_value={
                    "name": "Canada Tf 2,5%",
                    "currency": "USD",
                    "exchange": "ExtraMOT",
                },
            ),
        ):
            payload = BorsaItalianaProvider().download_history(
                "CA135087D358", dt.date(2026, 7, 1), dt.date(2026, 7, 23)
            )
        self.assertEqual(payload.metadata["currency"], "USD")
        self.assertEqual(payload.metadata["display_name"], "Canada Tf 2,5%")
        self.assertEqual(payload.metadata["provider"], "borsaitaliana")
        self.assertEqual(payload.metadata["quote_type"], "bond")
        self.assertEqual(len(payload.prices), 1)

    def test_service_errors_become_provider_errors(self) -> None:
        with patch.object(
            BorsaItalianaDataService,
            "fetch_history",
            side_effect=BorsaItalianaDataError("niente serie"),
        ):
            with self.assertRaises(DataProviderError):
                BorsaItalianaProvider().download_history(
                    "IT0005425233", dt.date(2026, 7, 1), dt.date(2026, 7, 23)
                )

    def test_search_says_it_does_not_exist(self) -> None:
        with self.assertRaises(DataProviderError) as caught:
            BorsaItalianaProvider().search_instruments("btp")
        self.assertIn("ISIN", str(caught.exception))


# ----------------------------------------------------------------------
# Certificati


class ListingResolutionTests(unittest.TestCase):
    """Da che mercato arriva un ISIN. E' il primo passo di ogni certificato:
    SeDeX e Cert-X hanno due anagrafiche diverse, e l'ISIN non dice quale."""

    def _resolve(self, page: str, isin: str = "XS2725065580"):
        with patch(
            "app.services.borsa_italiana.requests.get",
            return_value=FakeResponse(status_code=200, text=page),
        ):
            return resolve_listing(isin)

    def test_the_market_is_read_from_the_result_link(self) -> None:
        listing = self._resolve(search_page(("XS2725065580", "ETLX")))
        self.assertEqual(listing.mic, "ETLX")
        self.assertEqual(listing.isin, "XS2725065580")

    def test_a_link_for_another_isin_is_not_mistaken_for_ours(self) -> None:
        """La pagina elenca anche i titoli correlati.

        Prendere il primo link qualunque esso sia vorrebbe dire scaricare i
        prezzi di un altro strumento -- con l'ISIN giusto scritto sulla scheda.
        """
        listing = self._resolve(
            search_page(("XS9999999999", "SEDX"), ("XS2725065580", "ETLX"))
        )
        self.assertEqual(listing.mic, "ETLX")

    def test_an_unquoted_isin_answers_none_instead_of_raising(self) -> None:
        # None e' "qui non e' quotato" e si distingue dalla rete che non
        # risponde, che invece solleva: sono due problemi diversi.
        self.assertIsNone(self._resolve("<html><body>Nessun risultato</body></html>"))

    def test_an_http_error_is_reported(self) -> None:
        with patch(
            "app.services.borsa_italiana.requests.get",
            return_value=FakeResponse(status_code=503, text=""),
        ):
            with self.assertRaises(BorsaItalianaDataError):
                resolve_listing("XS2725065580")


#: L'anagrafica SeDeX, come la scrive 'dati-anagrafici' piu' il lotto minimo che
#: sta solo sulla scheda. Valori veri di CH1139080464.
_SEDEX_PAGE = (
    "<table>"
    + "".join(
        [
            _row("Codice Isin", "CH1139080464"),
            _row("Denominazione", "LQ EXP STELLANTIS/RENAULT/VOLK 50 031126"),
            _row("Emittente", "LEONTEQ SECURITIES"),
            _row("Classe ACEPI", "Strumenti a capitale condizionatamente protetto"),
            _row("Tipologia ACEPI", "Express"),
            _row("Sottostante", "STELLANTIS/RENAULT/VOLKSWAGEN"),
            _row("Valore Iniziale", "N.D."),
            _row("Barriera Capitale %", "+50,00%"),
            _row("Data Inizio Negoziazioni", "01/11/21"),
            _row("Scadenza", "03/11/26"),
            _row("Ultimo Giorno Negoziazione", "29/10/26"),
            _row("Valore Nominale", "1.000,00"),
            _row("Autocallable", "No"),
            _row("Lotto Minimo", "1,00"),
        ]
    )
    + "</table>"
)

#: L'anagrafica Cert-X: altre etichette, l'anno della scadenza a quattro cifre,
#: e la tipologia gridata in maiuscolo. Valori veri di XS2725065580.
_CERTX_PAGE = (
    "<table>"
    + "".join(
        [
            _row("Codice ISIN", "XS2725065580"),
            _row("Descrizione", "Gsg Ep Cap Kospi 200 I 364.48 151 080529"),
            _row("Tipologia strumento", "STRUMENTI A CAPITALE PROTETTO/GARANTITO"),
            _row("Tipologia ACEPI", "EQUITY PROTECTION"),
            # Questa vale 'CERT-X' e dice solo su che mercato siamo: e' l'etichetta
            # che, col confronto simmetrico dei bond, ruberebbe il posto a quella
            # sopra.
            _row("Tipologia", "CERT-X"),
            _row("Emittente", "The Goldman Sachs Group, Inc."),
            _row("Sottostante", "KOSPI 200 INDEX"),
            _row("Strike", "364,48"),
            _row("Data di scadenza", "08/05/2029"),
            _row("Valuta di negoziazione", "EUR"),
            _row("Lotto minimo", "1"),
        ]
    )
    + "</table>"
)


class CertificateProfileTests(unittest.TestCase):
    def test_a_second_page_with_another_isin_cannot_fill_missing_fields(self):
        service = BorsaItalianaCertificateService()
        wrong = _SEDEX_PAGE.replace("CH1139080464", "XS2725065580")
        with patch.object(service, "_page", side_effect=[_SEDEX_PAGE, wrong]):
            with self.assertRaisesRegex(BorsaItalianaDataError, "non corrisponde"):
                service._profile("CH1139080464", "SEDX")

    def _sedex(self) -> dict:
        return _certificate_profile_from_fields(page_fields(_SEDEX_PAGE), "SEDX")

    def _certx(self) -> dict:
        return _certificate_profile_from_fields(page_fields(_CERTX_PAGE), "ETLX")

    def test_each_market_is_read_with_its_own_labels(self) -> None:
        sedex, certx = self._sedex(), self._certx()
        self.assertEqual(sedex["name"], "LQ EXP STELLANTIS/RENAULT/VOLK 50 031126")
        self.assertEqual(certx["name"], "Gsg Ep Cap Kospi 200 I 364.48 151 080529")
        self.assertEqual(sedex["underlying"], "STELLANTIS/RENAULT/VOLKSWAGEN")
        self.assertEqual(certx["underlying"], "KOSPI 200 INDEX")
        self.assertEqual(sedex["listing_market"], "SEDX")
        self.assertEqual(certx["exchange"], "Cert-X")

    def test_the_bare_tipologia_does_not_steal_the_acepi_one(self) -> None:
        """Il motivo per cui qui il confronto per prefisso vale in un verso solo.

        La scheda Cert-X ha sia 'Tipologia ACEPI' -- che dice che prodotto e' --
        sia 'Tipologia', che vale 'CERT-X' e nomina il segmento. Con la
        tolleranza simmetrica dei bond la seconda puo' prendere il posto della
        prima, e la scheda dichiarerebbe come tipologia del certificato il nome
        del mercato.
        """
        self.assertEqual(self._certx()["certificate_type"], "Equity Protection")

    def test_a_shouted_type_is_calmed_down(self) -> None:
        # Cert-X grida, SeDeX no: la stessa categoria finirebbe scritta in due
        # modi e in elenco sembrerebbero due cose diverse.
        self.assertEqual(self._certx()["certificate_type"], "Equity Protection")
        self.assertEqual(self._sedex()["certificate_type"], "Express")

    def test_not_available_is_absence_not_a_value(self) -> None:
        # 'N.D.' sullo strike: salvarlo metterebbe una stringa dove ci si
        # aspetta un numero, e la scheda la mostrerebbe come se fosse un dato.
        self.assertNotIn("strike", self._sedex())
        self.assertAlmostEqual(self._certx()["strike"], 364.48)

    def test_the_year_is_read_with_two_digits_and_with_four(self) -> None:
        # SeDeX scrive '03/11/26', Cert-X '08/05/2029': due mercati, due formati.
        self.assertEqual(self._sedex()["maturity_date"], "2026-11-03")
        self.assertEqual(self._certx()["maturity_date"], "2029-05-08")

    def test_the_trading_dates_come_through(self) -> None:
        sedex = self._sedex()
        self.assertEqual(sedex["first_trading_date"], "2021-11-01")
        self.assertEqual(sedex["last_trading_date"], "2026-10-29")

    def test_numbers_use_the_italian_convention(self) -> None:
        sedex = self._sedex()
        self.assertAlmostEqual(sedex["nominal_value"], 1000.0)
        self.assertAlmostEqual(sedex["capital_barrier_pct"], 50.0)
        # Il lotto minimo sta su un'altra pagina della stessa scheda: chi ne
        # leggesse una sola perderebbe il campo per intero.
        self.assertAlmostEqual(sedex["min_lot"], 1.0)

    def test_autocallable_is_a_yes_or_a_no(self) -> None:
        self.assertIs(self._sedex()["autocallable"], False)
        # Cert-X non lo dichiara: assente, non falso.
        self.assertNotIn("autocallable", self._certx())


#: Una giornata come la restituisce l'API del grafico. Valori veri del
#: 23/07/2026 su CH1139080464: il riferimento (273,17) e il prezzo ufficiale
#: (472,89) divergono, ed e' il caso che distingue le due colonne.
_CERT_ROW = {
    "dt": "20260723",
    "openPx": 275.7,
    "closePx": 273.17,
    "highPx": 281.77,
    "lowPx": 272.78,
    "lastPx": 273.17,
    "setPx": 472.89,
    "qty": 1200.0,
}


class EuroTLXBondHistoryTests(unittest.TestCase):
    """Un'obbligazione su EuroTLX: il MOT non la conosce, lo storico c'e' lo stesso."""

    def _fetch(self, mic: str | None, currency: str = "USD"):
        listing = BorsaItalianaListing(isin="US912810SP49", mic=mic) if mic else None
        payload = {"historyDt": [_BOND_ROW], "currency": currency}
        with (
            patch("app.services.borsa_italiana.requests.post", return_value=_chart({})),
            patch("app.services.borsa_italiana.resolve_listing", return_value=listing),
            patch.object(
                BorsaItalianaCertificateService,
                "_chart_key",
                return_value=("ETLX", "token"),
            ),
            patch.object(
                BorsaItalianaCertificateService, "_get_history", return_value=payload
            ) as history,
        ):
            result = BorsaItalianaDataService().fetch_history(
                "US912810SP49",
                start_date=dt.date(2026, 11, 1),
                end_date=dt.date(2026, 11, 30),
            )
        return result, history

    def test_prices_come_from_eurotlx_when_the_mot_has_none(self) -> None:
        payload, history = self._fetch("ETLX")
        self.assertEqual(payload.rows[0]["close"], 46.04)
        self.assertEqual(payload.rows[0]["trade_date"], "2026-11-27")
        # La valuta dalla risposta dei prezzi: un Treasury non quota in euro.
        self.assertEqual(payload.instrument["currency"], "USD")
        self.assertEqual(payload.instrument["exchange"], "EuroTLX")
        # Solo la finestra che serve, come per i certificati.
        self.assertEqual(history.call_args.kwargs["period"], "1M")

    def test_a_title_on_another_market_keeps_the_error(self) -> None:
        for mic in (None, "SEDX"):
            with (
                self.subTest(mic=mic),
                self.assertRaises(BorsaItalianaDataError) as caught,
            ):
                self._fetch(mic)
            self.assertIn("EuroTLX", str(caught.exception))


#: Una giornata di un'obbligazione su EuroTLX, nel formato dell'API del grafico:
#: prezzi in percentuale del nominale, come sul MOT.
_BOND_ROW = {
    "dt": "20261127",
    "openPx": 46.35,
    "closePx": 46.04,
    "highPx": 46.39,
    "lowPx": 46.35,
    "lastPx": 46.04,
    "setPx": 46.04,
    "qty": 22000.0,
}


class CertificateHistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = BorsaItalianaCertificateService()

    def _fetch(
        self,
        rows: object,
        mic: str = "SEDX",
        profile: dict | None = None,
        currency: str | None = "EUR",
    ):
        payload = {"historyDt": rows, "currency": currency, "instrType": "WARRT"}
        with (
            patch(
                "app.services.borsa_italiana.resolve_listing",
                return_value=BorsaItalianaListing(isin="CH1139080464", mic=mic),
            ),
            patch.object(
                BorsaItalianaCertificateService,
                "_chart_key",
                return_value=("XMIL", "token"),
            ),
            patch.object(
                BorsaItalianaCertificateService, "_get_history", return_value=payload
            ),
            patch.object(
                BorsaItalianaCertificateService, "_profile", return_value=profile or {}
            ),
        ):
            return self.service.fetch_history("CH1139080464")

    def test_the_reference_price_becomes_the_close(self) -> None:
        """Non l'ultimo contratto, e nemmeno il prezzo ufficiale.

        Sono tre numeri diversi, e sulla scheda hanno tre nomi: il riferimento
        e' quello con cui si valorizzano le posizioni. Il prezzo ufficiale, su
        questo titolo, e' quasi il doppio.
        """
        rows = self._fetch([_CERT_ROW]).rows
        self.assertAlmostEqual(rows[0]["close"], 273.17)
        self.assertAlmostEqual(rows[0]["open"], 275.7)
        self.assertAlmostEqual(rows[0]["high"], 281.77)
        self.assertAlmostEqual(rows[0]["low"], 272.78)
        self.assertAlmostEqual(rows[0]["volume"], 1200.0)

    def test_adjusted_close_mirrors_the_close(self) -> None:
        # Un certificato non ha una serie total return: i premi sono operazioni
        # del portafoglio, non un aggiustamento del prezzo.
        rows = self._fetch([_CERT_ROW]).rows
        self.assertEqual(rows[0]["adj_close"], rows[0]["close"])

    def test_the_compact_date_becomes_a_real_one(self) -> None:
        self.assertEqual(self._fetch([_CERT_ROW]).rows[0]["trade_date"], "2026-07-23")

    def test_malformed_rows_reject_the_whole_batch(self) -> None:
        with self.assertRaises(PriceValidationError) as caught:
            self._fetch([{"dt": "boh", "closePx": 1.0}, {"dt": "20260723"}, _CERT_ROW])
        self.assertEqual(caught.exception.validation.rows_invalid, 1)
        self.assertEqual(caught.exception.validation.rows_skipped, 1)

    def test_todays_row_without_an_official_price_is_left_out(self) -> None:
        """A seduta aperta il 'closePx' di oggi e' il prezzo del momento.

        Scriverlo in cache lo farebbe passare per la chiusura del giorno, e li'
        resterebbe fino al prossimo aggiornamento. Il servizio delle
        obbligazioni una riga per oggi non la pubblica proprio: tenerla
        renderebbe i certificati diversi dai bond sulla valorizzazione.
        """
        today = dt.date.today()
        provisional = {**_CERT_ROW, "dt": today.strftime("%Y%m%d")}
        provisional.pop("setPx")
        rows = self._fetch([_CERT_ROW, provisional]).rows
        self.assertEqual([row["trade_date"] for row in rows], ["2026-07-23"])

    def test_todays_row_is_kept_once_the_official_price_is_struck(self) -> None:
        # Dopo la chiusura il prezzo ufficiale c'e', e la giornata e' una
        # chiusura a tutti gli effetti: aspettare domani non avrebbe senso.
        today = dt.date.today()
        settled = {**_CERT_ROW, "dt": today.strftime("%Y%m%d"), "setPx": 300.0}
        rows = self._fetch([settled]).rows
        self.assertEqual(len(rows), 1)

    def test_an_old_day_without_an_official_price_is_history_not_noise(self) -> None:
        """Capitano, e un prezzo di riferimento ce l'hanno eccome.

        Buttarle insieme alla riga di oggi vorrebbe dire perdere storia vera per
        una prudenza mal riposta: la regola vale solo per la giornata in corso.
        """
        old = {**_CERT_ROW, "dt": "20260522"}
        old.pop("setPx")
        rows = self._fetch([old, _CERT_ROW]).rows
        self.assertEqual(
            [row["trade_date"] for row in rows], ["2026-05-22", "2026-07-23"]
        )

    def test_an_empty_answer_says_where_the_title_is_listed(self) -> None:
        with self.assertRaises(BorsaItalianaDataError) as caught:
            self._fetch([])
        self.assertIn("SEDX", str(caught.exception))

    def test_a_market_that_is_not_a_certificate_one_is_refused(self) -> None:
        """Un ISIN di obbligazione non deve finire su questa strada.

        Il MOT ha la sua fonte, e questa API di quel titolo puo' avere meno
        storia: scambiarle vorrebbe dire perdere anni di serie senza accorgersene.
        """
        with self.assertRaises(BorsaItalianaDataError) as caught:
            self._fetch([_CERT_ROW], mic="MOTX")
        self.assertIn("MOTX", str(caught.exception))

    def test_an_unquoted_isin_is_reported_before_the_prices(self) -> None:
        with patch("app.services.borsa_italiana.resolve_listing", return_value=None):
            with self.assertRaises(BorsaItalianaDataError) as caught:
                self.service.fetch_history("XS9999999999")
        self.assertIn("non risulta quotato", str(caught.exception))

    def test_the_currency_falls_back_to_the_one_the_prices_declare(self) -> None:
        """SeDeX la valuta non la scrive su nessuna delle sue pagine.

        Senza questo ripiego la scheda resterebbe senza valuta e verrebbe
        trattata come se fosse in euro -- vero per SeDeX, ma per omissione.
        """
        payload = self._fetch([_CERT_ROW], profile={"name": "LQ EXP"})
        self.assertEqual(payload.instrument["currency"], "EUR")

    def test_conflicting_page_and_history_currencies_reject_the_batch(self) -> None:
        with self.assertRaises(PriceValidationError):
            self._fetch([_CERT_ROW], profile={"currency": "USD"}, currency="EUR")

    def test_an_unreadable_profile_does_not_lose_the_prices(self) -> None:
        # I prezzi ci sono, ed e' quello che era stato chiesto.
        with (
            patch(
                "app.services.borsa_italiana.resolve_listing",
                return_value=BorsaItalianaListing(isin="CH1139080464", mic="SEDX"),
            ),
            patch.object(
                BorsaItalianaCertificateService,
                "_chart_key",
                return_value=("XMIL", "token"),
            ),
            patch.object(
                BorsaItalianaCertificateService,
                "_get_history",
                return_value={"historyDt": [_CERT_ROW], "currency": "EUR"},
            ),
            patch.object(
                BorsaItalianaCertificateService,
                "_profile",
                side_effect=BorsaItalianaDataError("pagina cambiata"),
            ),
        ):
            payload = self.service.fetch_history("CH1139080464")
        self.assertEqual(len(payload.rows), 1)
        self.assertEqual(payload.instrument, {"currency": "EUR"})


class ChartKeyTests(unittest.TestCase):
    _PAGE = (
        '<chart-allinone code="CH1139080464" exchcode="XMIL" '
        'url="https://grafici.borsaitaliana.it/api/" token="eyJhbGci" lang="it">'
        "</chart-allinone>"
    )

    def test_the_exchange_code_is_read_not_deduced(self) -> None:
        """SeDeX risponde 'XMIL', non 'SEDX'.

        Il codice mercato dell'API non e' il MIC, e una tabella nostra che li
        mappa invecchierebbe in silenzio: lo dichiara la pagina che il sito usa.
        """
        with patch(
            "app.services.borsa_italiana.requests.get",
            return_value=FakeResponse(status_code=200, text=self._PAGE),
        ):
            exchange, token = BorsaItalianaCertificateService()._chart_key(
                "CH1139080464", "SEDX"
            )
        self.assertEqual(exchange, "XMIL")
        self.assertEqual(token, "eyJhbGci")

    def test_a_page_without_the_attributes_is_reported(self) -> None:
        with patch(
            "app.services.borsa_italiana.requests.get",
            return_value=FakeResponse(status_code=200, text="<html></html>"),
        ):
            with self.assertRaises(BorsaItalianaDataError) as caught:
                BorsaItalianaCertificateService()._chart_key("CH1139080464", "SEDX")
        self.assertIn("cambiata", str(caught.exception))

    def test_a_chart_for_another_instrument_is_rejected(self) -> None:
        with patch(
            "app.services.borsa_italiana.requests.get",
            return_value=FakeResponse(
                text=self._PAGE.replace("CH1139080464", "XS2725065580")
            ),
        ):
            with self.assertRaises(PriceValidationError):
                BorsaItalianaCertificateService()._chart_key("CH1139080464", "SEDX")


@unittest.skipUnless(
    os.getenv("BORSA_ITALIANA_LIVE") == "1",
    "Test dal vivo: BORSA_ITALIANA_LIVE=1 per eseguirlo.",
)
class LiveTests(unittest.TestCase):
    """Contro la fonte vera. Non gira nella suite: serve a chiudere le domande
    che una risposta finta non puo' chiudere, perche' la finta la scrive chi ha
    scritto anche il codice.

    Da eseguire a mercato chiuso: durante la seduta il prezzo di riferimento e'
    ancora provvisorio e il confronto sarebbe rumoroso."""

    ISIN = "IT0005425233"

    def test_the_close_matches_the_published_reference_price(self) -> None:
        service = BorsaItalianaDataService()
        end = dt.date.today()
        history = service.fetch_history(
            self.ISIN, start_date=end - dt.timedelta(days=30), end_date=end
        )
        profile_page = (
            __import__("requests")
            .get(
                f"https://www.borsaitaliana.it/borsa/obbligazioni/mot/btp/scheda/{self.ISIN}.html",
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=30,
            )
            .text
        )
        published = page_fields(profile_page).get("prezzodiriferimento")
        self.assertIsNotNone(published, "la scheda non espone il prezzo di riferimento")
        self.assertAlmostEqual(
            float(str(published).replace(".", "").replace(",", ".")),
            float(history.rows[-1]["close"]),
            places=2,
        )

    def test_a_matured_bond_still_has_its_history(self) -> None:
        end = dt.date.today()
        history = BorsaItalianaDataService().fetch_history(
            "IT0004356843", start_date=end - dt.timedelta(days=3650), end_date=end
        )
        self.assertGreater(len(history.rows), 1000)
        # Un titolo rimborsato converge alla pari: e' la firma della scadenza.
        self.assertAlmostEqual(float(history.rows[-1]["close"]), 100.0, places=1)

    #: Uno per mercato: su Cert-X e su SeDeX le pagine e i codici sono diversi,
    #: e provarne uno solo lascerebbe scoperta meta' del perimetro. Servono
    #: certificati senza leva ne' knock-out e con scadenza lontana, che restino
    #: quotati: CH1139080464, usato fino al novembre 2026, non lo e' piu'. Quello
    #: SeDeX e' un tracker UBS senza leva che scade l'8 ottobre 2036.
    CERTIFICATES = (("XS2725065580", "ETLX"), ("DE000US80WF0", "SEDX"))

    def test_a_certificate_is_found_on_its_own_market(self) -> None:
        for isin, mic in self.CERTIFICATES:
            with self.subTest(isin=isin):
                listing = resolve_listing(isin)
                self.assertIsNotNone(listing)
                self.assertEqual(listing.mic, mic)

    def test_the_certificate_close_matches_the_published_reference_price(self) -> None:
        """L'oracolo indipendente: il prezzo che il sito pubblica sul listino
        ufficiale, che nessuno di noi ha scritto."""
        service = BorsaItalianaCertificateService()
        for isin, mic in self.CERTIFICATES:
            with self.subTest(isin=isin):
                rows = service.fetch_history(isin).rows
                section = (
                    "cw-e-certificates/eurotlx"
                    if mic == "ETLX"
                    else "cw-e-certificates"
                )
                page = (
                    __import__("requests")
                    .get(
                        f"https://www.borsaitaliana.it/borsa/{section}/"
                        f"listino-ufficiale.html?isin={isin}&mic={mic}&lang=it",
                        headers={"User-Agent": "Mozilla/5.0"},
                        timeout=30,
                    )
                    .text
                )
                published = page_fields(page).get("prezzodiriferimentodichiusura")
                self.assertIsNotNone(published, "il listino non espone il riferimento")
                self.assertAlmostEqual(
                    float(str(published).replace(".", "").replace(",", ".")),
                    float(rows[-1]["close"]),
                    places=2,
                )

    def test_the_certificate_profile_is_filled_on_both_markets(self) -> None:
        service = BorsaItalianaCertificateService()
        for isin, _mic in self.CERTIFICATES:
            with self.subTest(isin=isin):
                profile = service.fetch_profile(isin)
                # La valuta e' quella che su SeDeX nessuna pagina scrive: se
                # arriva, il ripiego sui prezzi sta funzionando.
                for field in (
                    "name",
                    "issuer",
                    "underlying",
                    "maturity_date",
                    "currency",
                ):
                    self.assertTrue(profile.get(field), f"{field} mancante su {isin}")

    def test_a_bond_is_refused_by_the_certificate_service(self) -> None:
        # Le due fonti non si sostituiscono a vicenda, e questo lo dimostra dal
        # lato che conta: un ISIN del MOT non deve passare di qui.
        with self.assertRaises(BorsaItalianaDataError):
            BorsaItalianaCertificateService().fetch_history("IT0005425233")
