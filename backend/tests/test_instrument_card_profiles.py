"""Anagrafica delle schede dai provider: obbligazioni, certificati e profili Morningstar (services/instrument_card_profiles.py)."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from _card_support import (
    CardTestCase,
    FakeBorsaItaliana,
    FakeMorningstarProfileService,
    FakeSimpleTools,
)
from app.schemas.instrument_card import (
    InstrumentCardCreateRequest,
    InstrumentCardPreviewRequest,
)
from app.services.errors import ConflictError
from app.services.instrument_cards import InstrumentCardService


class CardProfileTests(CardTestCase):
    def test_a_bond_card_fills_itself_from_the_isin(self) -> None:
        """Prima era tutto a mano, e ogni campo sbagliato si pagava altrove:
        una scadenza errata azzera le cedole attese, un taglio minimo sbagliato
        falsa il riallineamento."""
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            borsa_italiana_service=FakeBorsaItaliana(),
            simpletools_service=FakeSimpleTools(),
        )
        card = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IT0005425233", instrument_type="bond"
            )
        )
        self.assertEqual(card.name, "Btp Tf 1,7% St51 Eur")
        self.assertEqual(card.maturity_date, "2051-09-01")
        self.assertAlmostEqual(card.coupon_rate or 0, 1.7)
        self.assertEqual(card.coupon_frequency, "semiannual")
        self.assertEqual(card.min_lot, 1000.0)
        self.assertEqual(card.issuer_type, "government")
        self.assertEqual(card.day_count_convention, "ACT/ACT (PERIODIC BASIS)")
        self.assertEqual(card.quotation_mode, "clean")
        self.assertEqual(card.provider_source, "borsaitaliana")
        # Emissione e rimborso arrivano da simpletoolsforinvestors.
        self.assertEqual(card.issue_date, "2020-10-06")
        self.assertAlmostEqual(card.issue_price or 0, 99.249)
        self.assertEqual(card.redemption_price, 100.0)
        self.assertIn("simpletools", card.raw_sources)

    @patch("app.services.mef.MefDataService.fetch_profile", return_value={})
    def test_issue_terms_alone_when_borsa_italiana_is_unreachable(self, _mef) -> None:
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            borsa_italiana_service=FakeBorsaItaliana(fail=True),
            simpletools_service=FakeSimpleTools(),
        )
        card = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IT0005425233", instrument_type="bond"
            )
        )
        self.assertEqual(card.name, "BTP 01/09/2051 1,7%")
        self.assertEqual(card.provider_source, "simpletools")
        refreshed = service.refresh_metadata(card.id)
        self.assertAlmostEqual(refreshed.issue_price or 0, 99.249)
        self.assertEqual(refreshed.provider_source, "simpletools")

    def test_what_you_typed_wins_over_the_page(self) -> None:
        """Alla creazione si riempiono solo i vuoti: stessa regola del profilo
        Yahoo delle azioni. Chi scrive un campo lo ha fatto apposta."""
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            borsa_italiana_service=FakeBorsaItaliana(),
            simpletools_service=FakeSimpleTools(),
        )
        card = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IT0005425233",
                instrument_type="bond",
                name="Il mio BTP",
                min_lot=50000,
            )
        )
        self.assertEqual(card.name, "Il mio BTP")
        self.assertEqual(card.min_lot, 50000)
        # Cio' che non hai scritto arriva comunque dalla fonte.
        self.assertEqual(card.maturity_date, "2051-09-01")

    @patch("app.services.mef.MefDataService.fetch_profile", return_value={})
    def test_a_bond_card_is_born_even_if_the_page_is_unreachable(self, _mef) -> None:
        """Un sito irraggiungibile non e' un buon motivo per impedire di
        registrare un titolo che si possiede."""
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            borsa_italiana_service=FakeBorsaItaliana(fail=True),
            simpletools_service=FakeSimpleTools(fail=True),
        )
        card = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IT0005425233",
                instrument_type="bond",
                name="BTP scritto a mano",
            )
        )
        self.assertEqual(card.name, "BTP scritto a mano")
        self.assertIsNone(card.maturity_date)
        self.assertEqual(card.provider_source, "manual")

    @patch("app.services.mef.MefDataService.fetch_profile", return_value={})
    def test_the_maturity_with_the_full_year_wins_over_borsa_italiana(
        self, _mef
    ) -> None:
        """Borsa Italiana scrive '30/06/20' per un titolo del 2120: la scadenza
        di simpletoolsforinvestors, con l'anno intero, prevale alla creazione
        e all'aggiornamento dell'anagrafica."""

        class CenturyLess(FakeBorsaItaliana):
            def fetch_profile(self, isin):
                return {**super().fetch_profile(isin), "maturity_date": "2020-06-30"}

        class FullYear(FakeSimpleTools):
            def fetch_profile(self, isin):
                return {**super().fetch_profile(isin), "maturity_date": "2120-06-30"}

        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            borsa_italiana_service=CenturyLess(),
            simpletools_service=FullYear(),
        )
        card = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IT0005425233", instrument_type="bond"
            )
        )
        self.assertEqual(card.maturity_date, "2120-06-30")
        self.assertEqual(card.provider_source, "borsaitaliana")
        refreshed = service.refresh_metadata(card.id)
        self.assertEqual(refreshed.maturity_date, "2120-06-30")

    def test_refresh_metadata_overwrites_a_bond_card(self) -> None:
        """Qui, a differenza della creazione, si sovrascrive: se lo chiedi e'
        perche' vuoi il dato della fonte al posto di quello che c'e'."""
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            borsa_italiana_service=FakeBorsaItaliana(),
            simpletools_service=FakeSimpleTools(),
        )
        card = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IT0005425233",
                instrument_type="bond",
                name="Nome provvisorio",
                coupon_rate=9.9,
            )
        )
        self.assertAlmostEqual(card.coupon_rate or 0, 9.9)

        refreshed = service.refresh_metadata(card.id)

        self.assertEqual(refreshed.name, "Btp Tf 1,7% St51 Eur")
        self.assertAlmostEqual(refreshed.coupon_rate or 0, 1.7)
        self.assertAlmostEqual(refreshed.issue_price or 0, 99.249)
        # Dove le fonti si sovrappongono prevale Borsa Italiana.
        self.assertEqual(refreshed.day_count_convention, "ACT/ACT (PERIODIC BASIS)")

    @patch("app.services.mef.MefDataService.fetch_profile", return_value={})
    def test_old_bond_cards_gain_issue_terms_without_losing_typed_ones(
        self, _mef
    ) -> None:
        """Le schede create prima della 0.16 non hanno l'emissione: il giro
        automatico la completa una volta, senza toccare quello scritto a mano."""
        unreachable = FakeSimpleTools(fail=True)
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            borsa_italiana_service=FakeBorsaItaliana(),
            simpletools_service=unreachable,
        )
        card = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IT0005425233",
                instrument_type="bond",
                redemption_price=101.5,
            )
        ).model_dump()
        self.assertIsNone(card["issue_price"])
        self.assertFalse(service.complete_bond_terms(card))

        service.simpletools_service = FakeSimpleTools()
        self.assertTrue(service.complete_bond_terms(card))
        completed = service.get(card["id"]).model_dump()
        self.assertAlmostEqual(completed["issue_price"], 99.249)
        self.assertEqual(completed["issue_date"], "2020-10-06")
        self.assertEqual(completed["redemption_price"], 101.5)
        self.assertIn("simpletools", completed["raw_sources"])
        # Letto una volta, non si rilegge.
        service.simpletools_service = unreachable
        self.assertFalse(service.complete_bond_terms(completed))

    def test_refresh_metadata_overwrites_a_yahoo_card(self) -> None:
        """Il ramo Yahoo si comportava all'opposto degli altri due: riempiva solo
        i vuoti, quindi un titolo rinominato dal gestore teneva per sempre il
        vecchio nome, e l'unico modo di cambiarlo era riscriverlo a mano."""
        service = InstrumentCardService()
        with patch(
            "app.services.instrument_cards.fetch_yahoo_profile",
            return_value={
                "name": "Vecchio nome",
                "currency": "EUR",
                "exchange": "Milano",
            },
        ):
            card = service.create(
                InstrumentCardCreateRequest(
                    primary_identifier="UCG.MI",
                    instrument_type="index",
                    yahoo_symbol="UCG.MI",
                )
            )
        self.assertEqual(card.name, "Vecchio nome")

        with patch(
            "app.services.instrument_cards.fetch_yahoo_profile",
            return_value={
                "name": "Nome nuovo",
                "currency": "USD",
                "exchange": "New York",
            },
        ):
            refreshed = service.refresh_metadata(card.id)

        self.assertEqual(refreshed.name, "Nome nuovo")
        self.assertEqual(refreshed.currency, "USD")
        self.assertEqual(refreshed.exchange, "New York")

    def test_creating_keeps_what_you_typed(self) -> None:
        """L'altra meta' della stessa regola: al momento di compilare un modulo,
        un profilo che cancella la casella appena riempita e' un modulo che si
        rimangia l'input."""
        service = InstrumentCardService()
        with patch(
            "app.services.instrument_cards.fetch_yahoo_profile",
            return_value={"name": "Nome della fonte", "currency": "USD"},
        ):
            card = service.create(
                InstrumentCardCreateRequest(
                    primary_identifier="UCG.MI",
                    instrument_type="index",
                    yahoo_symbol="UCG.MI",
                    name="Come lo chiamo io",
                )
            )

        self.assertEqual(card.name, "Come lo chiamo io")
        # E cio' che non avevi scritto la fonte lo riempie lo stesso.
        self.assertEqual(card.currency, "USD")

    def test_refresh_metadata_does_not_erase_what_the_source_ignores(self) -> None:
        """Sovrascrivere con un vuoto non e' aggiornare, e' cancellare."""
        service = InstrumentCardService()
        with patch(
            "app.services.instrument_cards.fetch_yahoo_profile",
            return_value={"name": "Indice", "currency": "EUR", "exchange": "Milano"},
        ):
            card = service.create(
                InstrumentCardCreateRequest(
                    primary_identifier="UCG.MI",
                    instrument_type="index",
                    yahoo_symbol="UCG.MI",
                )
            )

        with patch(
            "app.services.instrument_cards.fetch_yahoo_profile",
            return_value={"name": "Indice", "currency": "EUR", "exchange": None},
        ):
            refreshed = service.refresh_metadata(card.id)

        self.assertEqual(refreshed.exchange, "Milano")

    def test_a_certificate_card_fills_itself_from_the_isin(self) -> None:
        card = self._certificate()
        self.assertEqual(card.instrument_type, "certificate")
        self.assertEqual(card.underlying, "KOSPI 200 INDEX")
        self.assertEqual(card.certificate_type, "Equity Protection")
        self.assertEqual(card.listing_market, "ETLX")
        self.assertAlmostEqual(card.strike or 0, 364.48)
        self.assertEqual(card.maturity_date, "2029-05-08")
        self.assertEqual(card.provider_source, "borsaitaliana")

    def test_a_certificate_has_no_default_asset_class(self) -> None:
        """A differenza di azioni e obbligazioni, che nascono con la loro.

        Un certificato non e' ne' azionario ne' obbligazionario: nelle
        ripartizioni pesa nel bucket suo, deciso dal tipo della scheda, e un
        'asset_class' preimpostato qui direbbe un'altra cosa ancora.
        """
        self.assertIsNone(self._certificate().asset_class)

    def test_what_you_typed_wins_on_a_certificate_too(self) -> None:
        card = self._certificate(name="Il mio certificato", strike=1.0)
        self.assertEqual(card.name, "Il mio certificato")
        self.assertAlmostEqual(card.strike or 0, 1.0)
        # Cio' che non hai scritto arriva comunque dalla fonte.
        self.assertEqual(card.underlying, "KOSPI 200 INDEX")

    def test_a_certificate_card_is_born_even_if_the_page_is_unreachable(self) -> None:
        card = self._certificate_service(fail=True).create(
            InstrumentCardCreateRequest(
                primary_identifier="XS2725065580",
                instrument_type="certificate",
                name="Certificato scritto a mano",
            )
        )
        self.assertEqual(card.name, "Certificato scritto a mano")
        self.assertIsNone(card.underlying)
        self.assertEqual(card.provider_source, "manual")

    def test_refresh_metadata_overwrites_a_certificate_card(self) -> None:
        card = self._certificate(name="Nome provvisorio", underlying="Boh")
        self.assertEqual(card.underlying, "Boh")

        refreshed = self._certificate_service().refresh_metadata(card.id)

        self.assertEqual(refreshed.name, "Gsg Ep Cap Kospi 200 I 364.48 151 080529")
        self.assertEqual(refreshed.underlying, "KOSPI 200 INDEX")

    def test_a_certificate_is_unique_by_isin(self) -> None:
        # Un certificato sta su un mercato solo: lo stesso ISIN due volte non e'
        # un secondo listing, e' un doppione.
        self._certificate()
        with self.assertRaises(ConflictError):
            self._certificate()

    def test_preview_keeps_profile_fields_over_empty_manual_nulls(self) -> None:
        """I null del form non devono cancellare il profilo appena scaricato.

        Il frontend manda un manual_field per ogni casella, null se vuota: era
        cosi' che il TER arrivava dal profilo Morningstar e spariva un istante
        dopo, sovrascritto dal null della casella TER ancora da compilare.
        """
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService()
        )

        response = service.preview(
            InstrumentCardPreviewRequest(
                identifier="IE00BGV5VN51",
                manual_fields={
                    "name": "Xtrackers Artificial Intelligence & Big Data UCITS ETF 1C",
                    "asset_class": None,
                    "expense_ratio": None,
                    "distribution_policy": None,
                    "domicile": None,
                },
            )
        )

        draft = response.draft
        self.assertEqual(draft.expense_ratio, 0.0035)
        self.assertEqual(draft.distribution_policy, "Accumulazione")
        self.assertEqual(draft.asset_class, "Azionario")
        self.assertEqual(draft.domicile, "Ireland")
        self.assertNotIn("expense_ratio", draft.missing_fields)

    def test_refresh_metadata_updates_card_from_morningstar_profile(self) -> None:
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService()
        )
        created = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IE00BGV5VN51",
                primary_identifier_type="isin",
                canonical_symbol="XAIX",
                isin="IE00BGV5VN51",
                name="Xtrackers Artificial Intelligence & Big Data UCITS ETF 1C",
                issuer="morningstar",
                provider_source="morningstar",
                morningstar_item_range=5,
            )
        )

        refreshed = service.refresh_metadata(created.id)

        self.assertEqual(refreshed.issuer, "Xtrackers/DWS")
        self.assertEqual(refreshed.asset_class, "Azionario")
        self.assertEqual(refreshed.distribution_policy, "Accumulazione")
        self.assertEqual(refreshed.expense_ratio, 0.0035)
        self.assertEqual(refreshed.morningstar_item_range, 5)


if __name__ == "__main__":
    unittest.main()
