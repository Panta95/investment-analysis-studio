from __future__ import annotations

import unittest
from unittest.mock import patch

from pydantic import ValidationError

from _card_support import (
    EMPTY_REFRESH,
    CardTestCase,
    FakeBorsaItaliana,
    FakeCertificates,
    FakeMorningstarHoldingsService,
    FakeMorningstarProfileService,
    FakeMorningstarSearchService,
    FakeSimpleTools,
    NoMorningstarService,
)
from app.db.connection import get_connection
from app.schemas.instrument_card import (
    HoldingRefreshRequest,
    InstrumentCardCreateRequest,
    InstrumentCardUpdateRequest,
)
from app.services.errors import NotFoundError
from app.services.holding_snapshots import HoldingSnapshotService
from app.services.instrument_cards import InstrumentCardError, InstrumentCardService
from app.services.instrument_search import (
    InstrumentSearchError,
    InstrumentSearchService,
)
from app.services.market_data import AnalysisService


class AssetAllocationExposureTests(CardTestCase):
    def test_get_exposes_asset_allocation_when_present(self) -> None:
        from app.db.instrument_cards import (
            insert_instrument_card,
            upsert_asset_allocation,
        )

        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IE00B4L5Y983",
                    "primary_identifier_type": "isin",
                    "isin": "IE00B4L5Y983",
                    "name": "ETF bilanciato",
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        service = InstrumentCardService()

        self.assertIsNone(service.get(card_id).asset_allocation)

        upsert_asset_allocation(
            card_id,
            {
                "source": "morningstar",
                "as_of": "2026-05-31",
                "equity": 60.0,
                "bond": 40.0,
            },
        )
        allocation = service.get(card_id).asset_allocation
        assert allocation is not None
        self.assertAlmostEqual(allocation["equity"], 60.0)
        self.assertAlmostEqual(allocation["bond"], 40.0)


class InstrumentCardDatabaseTests(CardTestCase):
    def test_init_db_creates_card_domain_tables(self) -> None:
        expected = {
            "instrument_cards",
            "instrument_links",
            "instrument_holdings_sources",
            "holding_snapshots",
            "holding_snapshot_rows",
        }
        with get_connection() as connection:
            rows = connection.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                """
            ).fetchall()
            card_columns = connection.execute(
                "PRAGMA table_info(instrument_cards)"
            ).fetchall()

        self.assertTrue(expected.issubset({row["name"] for row in rows}))
        self.assertIn("asset_class", {row["name"] for row in card_columns})
        self.assertNotIn("benchmark_name", {row["name"] for row in card_columns})
        self.assertNotIn("instrument_listings", {row["name"] for row in rows})

    def test_create_list_get_and_update_card(self) -> None:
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
                status="needs_review",
                links=[
                    {
                        "link_type": "issuer_page",
                        "label": "Pagina gestore",
                        "url": "https://example.test/etf",
                        "format": "html",
                        "issuer": "iShares",
                        "is_preferred": True,
                    }
                ],
            )
        )

        self.assertEqual(created.isin, "IE00BGV5VN51")
        self.assertEqual(created.domicile, "Ireland")
        self.assertEqual(created.asset_class, "Azionario")
        self.assertEqual(created.status, "active")
        self.assertEqual(created.morningstar_security_id, "F00000TEST")
        self.assertEqual(created.links[0].url, "https://example.test/etf")

        listed = service.list_cards(query="Artificial")
        self.assertEqual(listed.total, 1)
        self.assertEqual(listed.results[0].id, created.id)

        updated = service.update(
            created.id,
            payload=InstrumentCardUpdateRequest(
                expense_ratio=0.07,
                status="active",
            ),
        )
        self.assertEqual(updated.status, "active")
        self.assertEqual(updated.expense_ratio, 0.07)

    def test_the_default_category_is_chosen_at_creation(self) -> None:
        """La categoria si sceglie già nel form di creazione: deve sopravvivere
        sia al profilo Morningstar dei fondi sia all'anagrafica delle obbligazioni,
        che riscrivono buona parte dei campi."""
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            borsa_italiana_service=FakeBorsaItaliana(),
            simpletools_service=FakeSimpleTools(),
        )
        fund = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IE00BGV5VN51",
                primary_identifier_type="isin",
                isin="IE00BGV5VN51",
                name="Xtrackers Artificial Intelligence & Big Data UCITS ETF 1C",
                default_category="tactical",
            )
        )
        bond = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IT0005425233",
                instrument_type="bond",
                default_category="bonds",
            )
        )

        self.assertEqual(service.get(fund.id).default_category, "tactical")
        self.assertEqual(service.get(bond.id).default_category, "bonds")
        self.assertIsNone(service.get(self._world_card()).default_category)

    def test_create_requires_name_and_isin(self) -> None:
        with self.assertRaisesRegex(InstrumentCardError, "solo un ISIN"):
            InstrumentCardService().create(
                InstrumentCardCreateRequest(
                    primary_identifier="CSSPX.MI",
                    primary_identifier_type="ticker",
                    canonical_symbol="CSSPX.MI",
                    name="iShares Core S&P 500 UCITS ETF",
                )
            )

    def test_a_maturity_that_is_not_a_date_is_refused_at_the_door(self) -> None:
        """La scadenza finisce dentro date.fromisoformat quando si ricostruisce
        la curva di un portafoglio: una stringa che data non e' faceva cadere
        l'andamento con un 500, lontanissimo da chi l'aveva scritta."""
        for scritta in ("marzo 2031", "01/09/2051", "2031-13-01", "domani"):
            with self.subTest(scritta=scritta):
                with self.assertRaises(ValidationError):
                    InstrumentCardCreateRequest(
                        primary_identifier="IT0005425233",
                        instrument_type="bond",
                        maturity_date=scritta,
                    )
                with self.assertRaises(ValidationError):
                    InstrumentCardUpdateRequest(maturity_date=scritta)

    def test_an_empty_maturity_stays_empty(self) -> None:
        # Vuoto vuol dire "non scade", ed e' la norma per un ETF.
        payload = InstrumentCardCreateRequest(
            primary_identifier="IT0005425233", maturity_date="  "
        )
        self.assertIsNone(payload.maturity_date)

    def test_a_stored_card_is_never_made_unreadable(self) -> None:
        """Il controllo sta sulle richieste, non sulla scheda.

        Summary e Detail ereditano dalla stessa base: un validatore li' avrebbe
        fatto fallire la *lettura* di una scheda gia' salvata storta,
        trasformando un problema di scrittura in un crash di lettura.
        """
        from app.db.instrument_cards import insert_instrument_card

        card = insert_instrument_card(
            {
                "primary_identifier": "IT0005425233",
                "primary_identifier_type": "isin",
                "instrument_type": "bond",
                "isin": "IT0005425233",
                "name": "BTP con scadenza storta",
                "maturity_date": "marzo 2031",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        detail = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService()
        ).get(str(card["id"]))
        self.assertEqual(detail.maturity_date, "marzo 2031")

    def test_delete_card_removes_related_holdings_data(self) -> None:
        card_service = InstrumentCardService(morningstar_service=NoMorningstarService())
        card = card_service.create(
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

        card_service.delete(card.id)

        with self.assertRaisesRegex(NotFoundError, "non trovata"):
            card_service.get(card.id)
        listed = card_service.list_cards()
        self.assertEqual(listed.total, 0)
        with get_connection() as connection:
            row_count = connection.execute(
                "SELECT COUNT(*) AS total FROM holding_snapshot_rows WHERE snapshot_id = ?",
                (snapshot.id,),
            ).fetchone()
            snapshot_count = connection.execute(
                "SELECT COUNT(*) AS total FROM holding_snapshots WHERE card_id = ?",
                (card.id,),
            ).fetchone()
        self.assertEqual(row_count["total"], 0)
        self.assertEqual(snapshot_count["total"], 0)


class CardTypeBehaviourTests(CardTestCase):
    """Cio' che distingue obbligazioni e certificati alla creazione e nei prezzi.

    Fissato prima di unificare il codice dei due tipi (novembre 2026): le parti
    comuni si possono scrivere una volta sola, queste differenze no.
    """

    def _bond(self, **extra: object):
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            borsa_italiana_service=FakeBorsaItaliana(),
            simpletools_service=FakeSimpleTools(),
        )
        card = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="IT0005425233", instrument_type="bond", **extra
            )
        )
        return service, card

    def _price_request(self, service, card_id):
        with patch.object(
            AnalysisService, "refresh_history", return_value=EMPTY_REFRESH
        ) as refresh:
            service.refresh_prices(card_id)
        return refresh.call_args.args[0]

    def test_a_bond_is_born_in_its_asset_class(self) -> None:
        _, card = self._bond()
        self.assertEqual(card.asset_class, "Obbligazionario")

    def test_a_typed_asset_class_wins_for_a_bond(self) -> None:
        _, card = self._bond(asset_class="Monetario")
        self.assertEqual(card.asset_class, "Monetario")

    def test_a_bond_downloads_from_borsa_italiana_by_isin(self) -> None:
        service, card = self._bond()
        request = self._price_request(service, card.id)
        self.assertEqual(request.provider, "borsaitaliana")
        self.assertEqual(request.symbol, "IT0005425233")
        # Il tipo serve solo a scegliere il servizio dei certificati.
        self.assertIsNone(request.instrument_type)

    def test_a_typed_yahoo_ticker_wins_for_a_bond(self) -> None:
        service, card = self._bond(yahoo_symbol=" btp51.mi ")
        self.assertEqual(card.yahoo_symbol, "BTP51.MI")
        request = self._price_request(service, card.id)
        self.assertEqual(request.provider, "yahoo")
        self.assertEqual(request.symbol, "BTP51.MI")

    def test_a_certificate_asks_the_certificate_service(self) -> None:
        double = FakeCertificates()
        patcher = patch(
            "app.services.providers.BorsaItalianaCertificateService",
            return_value=double,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        service = InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            certificate_service=double,
        )
        card = service.create(
            InstrumentCardCreateRequest(
                primary_identifier="XS2725065580", instrument_type="certificate"
            )
        )
        request = self._price_request(service, card.id)
        self.assertEqual(request.provider, "borsaitaliana")
        self.assertEqual(request.symbol, "XS2725065580")
        self.assertEqual(request.instrument_type, "certificate")


class InstrumentSearchServiceTests(unittest.TestCase):
    def test_search_normalizes_morningstar_results(self) -> None:
        service = InstrumentSearchService(
            morningstar_service=FakeMorningstarSearchService()
        )

        response = service.search("IE00B4L5Y983", limit=10)

        self.assertEqual(response.query_type, "isin")
        self.assertEqual(response.results[0].isin, "IE00B4L5Y983")
        self.assertEqual(response.results[0].source, "morningstar")
        self.assertEqual(response.results[0].item_range, 1)
        self.assertEqual(response.results[0].morningstar_security_id, "F00000TXY8")
        self.assertFalse(response.warnings)

    def test_search_rejects_non_isin_queries(self) -> None:
        service = InstrumentSearchService(
            morningstar_service=FakeMorningstarSearchService()
        )

        with self.assertRaisesRegex(InstrumentSearchError, "solo un ISIN"):
            service.search("CSSPX.MI", limit=10)

    def test_fund_search_uses_morningstar_without_type_flag(self) -> None:
        service = InstrumentSearchService(
            morningstar_service=FakeMorningstarSearchService()
        )

        response = service.search("LU0380865021", limit=10)

        self.assertEqual(response.results[0].source, "morningstar")
        self.assertEqual(response.results[0].quote_type, "Open-end Fund")


if __name__ == "__main__":
    unittest.main()
