from __future__ import annotations

import unittest
from typing import ClassVar

from _portfolio_support import IsolatedPortfolioTestCase
from app.db.cache import upsert_prices
from app.db.instrument_cards import (
    delete_instrument_card,
    update_instrument_card,
    upsert_asset_allocation,
)
from app.schemas.portfolio import (
    PortfolioCreateRequest,
    PortfolioPositionInput,
    PortfolioUpdateRequest,
)
from app.services.errors import NotFoundError
from app.services.portfolios import PortfolioError


class PortfolioCrudTests(IsolatedPortfolioTestCase):
    def test_create_get_update_delete(self) -> None:
        card_id = self._create_card("IE00B4L5Y983", "iShares Core MSCI World")
        created = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Pensione",
                allocation_mode="shares",
                positions=[PortfolioPositionInput(card_id=card_id, shares=10)],
            ),
        )
        self.assertEqual(created.name, "Pensione")
        self.assertEqual(created.position_count, 1)
        self.assertEqual(created.positions[0].card_name, "iShares Core MSCI World")

        listed = self.service.list(self.user_id)
        self.assertEqual(listed.total, 1)

        updated = self.service.update(
            self.user_id,
            created.id,
            PortfolioUpdateRequest(
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(card_id=card_id, shares=10, weight_pct=60)
                ],
            ),
        )
        self.assertEqual(updated.allocation_mode, "weight")
        self.assertEqual(updated.positions[0].weight_pct, 60)

        self.service.delete(self.user_id, created.id)
        with self.assertRaises(NotFoundError):
            self.service.get(self.user_id, created.id)

    def test_create_rejects_unknown_card(self) -> None:
        with self.assertRaises(PortfolioError):
            self.service.create(
                self.user_id,
                PortfolioCreateRequest(
                    name="Errato",
                    positions=[PortfolioPositionInput(card_id="manca", shares=1)],
                ),
            )

    def test_create_rejects_duplicate_card(self) -> None:
        card_id = self._create_card("IE00B4L5Y983", "iShares Core MSCI World")
        with self.assertRaises(PortfolioError):
            self.service.create(
                self.user_id,
                PortfolioCreateRequest(
                    name="Doppio",
                    positions=[
                        PortfolioPositionInput(card_id=card_id, shares=1),
                        PortfolioPositionInput(card_id=card_id, shares=2),
                    ],
                ),
            )


class PortfolioCompositionTests(IsolatedPortfolioTestCase):
    def _two_cards_with_holdings(self) -> tuple[str, str]:
        world_id = self._create_card(
            "IE00B4L5Y983",
            "iShares Core MSCI World",
            holdings=[
                {
                    "name": "Apple Inc",
                    "isin": "US0378331005",
                    "country": "United States",
                    "sector": "Technology",
                    "weight_pct": 5.0,
                },
                {
                    "name": "Nestle SA",
                    "isin": "CH0038863350",
                    "country": "Switzerland",
                    "sector": "Consumer Defensive",
                    "weight_pct": 2.0,
                },
            ],
        )
        tech_id = self._create_card(
            "IE00BGV5VN51",
            "Xtrackers AI & Big Data",
            holdings=[
                {
                    "name": "Apple Inc",
                    "isin": "US0378331005",
                    "country": "United States",
                    "sector": "Technology",
                    "weight_pct": 8.0,
                },
            ],
        )
        return world_id, tech_id

    def test_cash_lines_are_not_counted_as_companies(self) -> None:
        # "USD - Spendable Cash" non e' una societa': non entra nell'elenco, non entra
        # nella concentrazione, e non si accoppia con la liquidita' di un altro fondo.
        # Il suo peso pero' esiste, e viene dichiarato.
        card_id = self._create_card(
            "IE00B4L5Y983",
            "World",
            holdings=[
                {
                    "name": "Apple Inc",
                    "isin": "US0378331005",
                    "country": "United States",
                    "sector": "Technology",
                    "weight_pct": 90.0,
                },
                {"name": "USD - Spendable Cash", "weight_pct": 10.0},
            ],
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Solo World",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=card_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        names = {c.name for c in composition.companies}
        self.assertIn("Apple Inc", names)
        self.assertNotIn("USD - Spendable Cash", names)
        self.assertEqual(composition.concentration.distinct_holdings, 1)
        self.assertAlmostEqual(composition.unidentified_weight_pct, 10.0)

        # E non si prende il paese del fondo: Morningstar dichiara "United States"
        # anche per la cassa in sterline, e quel paese sarebbe una bugia.
        countries = {c.label: c.weight_pct for c in composition.countries}
        self.assertAlmostEqual(countries["Liquidità e voci tecniche"], 10.0)
        self.assertAlmostEqual(countries["United States"], 90.0)
        sectors = {s.label: s.weight_pct for s in composition.sectors}
        self.assertAlmostEqual(sectors["Liquidità e voci tecniche"], 10.0)

    def test_a_cash_line_keeps_its_currency_but_loses_its_country(self) -> None:
        # I dollari in cassa sono esposizione al dollaro, e quella e' vera. Il paese no.
        card_id = self._create_card(
            "IE00B4L5Y983",
            "World",
            holdings=[
                {
                    "name": "Apple Inc",
                    "isin": "US0378331005",
                    "country": "United States",
                    "sector": "Technology",
                    "currency": "USD",
                    "weight_pct": 95.0,
                },
                {
                    "name": "GBP - Spendable Cash",
                    # Il paese che Morningstar dichiara per la cassa in sterline.
                    "country": "United States",
                    "currency": "GBP",
                    "weight_pct": 5.0,
                },
            ],
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Solo World",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=card_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        currencies = {c.label: c.weight_pct for c in composition.currencies}
        self.assertAlmostEqual(currencies["GBP"], 5.0)
        countries = {c.label: c.weight_pct for c in composition.countries}
        self.assertAlmostEqual(countries["United States"], 95.0)
        self.assertAlmostEqual(countries["Liquidità e voci tecniche"], 5.0)

    def test_weight_mode_composition_normalizes_and_merges_companies(self) -> None:
        world_id, tech_id = self._two_cards_with_holdings()
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Mix",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(card_id=world_id, weight_pct=30),
                    PortfolioPositionInput(card_id=tech_id, weight_pct=10),
                ],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        weights = {p.card_id: p.weight_pct for p in composition.positions}
        self.assertAlmostEqual(weights[world_id], 75.0)
        self.assertAlmostEqual(weights[tech_id], 25.0)

        apple = next(c for c in composition.companies if c.isin == "US0378331005")
        # 75% * 5% + 25% * 8% = 3.75 + 2 = 5.75
        self.assertAlmostEqual(apple.weight_pct, 5.75)
        self.assertEqual(apple.instrument_count, 2)

        # Apple e' in entrambe le schede: compare nell'overlap, scomposta per fondo.
        apple_overlap = next(
            o for o in composition.overlaps if o.isin == "US0378331005"
        )
        self.assertAlmostEqual(apple_overlap.weight_pct, 5.75)
        by_card = {c.card_id: c.weight_pct for c in apple_overlap.contributions}
        self.assertAlmostEqual(by_card[world_id], 3.75)
        self.assertAlmostEqual(by_card[tech_id], 2.0)
        self.assertAlmostEqual(sum(by_card.values()), apple_overlap.weight_pct)
        # Nestle e' in una sola scheda: niente overlap.
        self.assertNotIn("CH0038863350", {o.isin for o in composition.overlaps})

        usa = next(c for c in composition.countries if c.label == "United States")
        self.assertAlmostEqual(usa.weight_pct, 5.75)
        tech = next(s for s in composition.sectors if s.label == "Technology")
        self.assertAlmostEqual(tech.weight_pct, 5.75)

    def test_a_switched_off_position_leaves_the_weights_rescaled_to_100(self) -> None:
        # Il caso descritto dall'utente: 50/30/20 con la terza spenta deve valere
        # 62,5/37,5. La posizione resta scritta, ma esce dai pesi e dai sottostanti.
        world_id, tech_id = self._two_cards_with_holdings()
        bond_id = self._create_card(
            "IE00B3F81R35",
            "iShares Core Euro Bond",
            holdings=[
                {
                    "name": "Bund 2033",
                    "isin": "DE0001102481",
                    "country": "Germany",
                    "sector": "Government",
                    "weight_pct": 100.0,
                },
            ],
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="50/30/20",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(card_id=world_id, weight_pct=50),
                    PortfolioPositionInput(card_id=tech_id, weight_pct=30),
                    PortfolioPositionInput(
                        card_id=bond_id, weight_pct=20, enabled=False
                    ),
                ],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        weights = {p.card_id: p.weight_pct for p in composition.positions}
        self.assertNotIn(bond_id, weights)
        self.assertAlmostEqual(weights[world_id], 62.5)
        self.assertAlmostEqual(weights[tech_id], 37.5)
        self.assertNotIn("Bund 2033", {c.name for c in composition.companies})

        # L'avviso sul totale resta -- 80 non e' 100, ed e' proprio cio' che si
        # vuole vedere -- ma non deve dare la colpa a cio' che l'utente ha scritto:
        # le percentuali inserite fanno 100 in punto.
        warning = next(w for w in composition.warnings if "80.00%" in w)
        self.assertIn("posizioni accese", warning)

        # La posizione spenta non e' stata cancellata: si riaccende e i pesi tornano.
        detail = self.service.get(self.user_id, portfolio.id)
        self.assertEqual(len(detail.positions), 3)
        off = next(p for p in detail.positions if p.card_id == bond_id)
        self.assertFalse(off.enabled)
        self.assertEqual(detail.enabled_position_count, 2)

    def test_all_positions_switched_off_warns_instead_of_failing(self) -> None:
        world_id, _ = self._two_cards_with_holdings()
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Tutto spento",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(
                        card_id=world_id, weight_pct=100, enabled=False
                    ),
                ],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        self.assertEqual(composition.positions, [])
        self.assertTrue(
            any("spente" in warning for warning in composition.warnings),
            composition.warnings,
        )

    def test_positions_are_enabled_unless_said_otherwise(self) -> None:
        # I client che non conoscono il campo continuano a salvare posizioni accese.
        world_id, _ = self._two_cards_with_holdings()
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Senza campo",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=world_id, weight_pct=100)],
            ),
        )

        detail = self.service.get(self.user_id, portfolio.id)

        self.assertTrue(detail.positions[0].enabled)
        self.assertEqual(detail.enabled_position_count, 1)

    def test_funds_and_etfs_use_complete_morningstar_exposures(self) -> None:
        exposures = {
            "source": "morningstar_aggregate",
            "basis": "equity",
            "sectors": [
                {"label": "Technology", "weight_pct": 50.0},
                {"label": "Industrials", "weight_pct": 50.0},
            ],
            "countries": [
                {"label": "Japan", "weight_pct": 60.0},
                {"label": "United States", "weight_pct": 40.0},
            ],
            "regions": [
                {"label": "Greater Asia", "weight_pct": 60.0},
                {"label": "Americas", "weight_pct": 40.0},
            ],
        }
        for index, instrument_type in enumerate(("fund", "etf"), start=1):
            with self.subTest(instrument_type=instrument_type):
                card_id = self._create_card(
                    f"LU00000000{index:02d}",
                    f"Aggregated {instrument_type}",
                    holdings=[
                        {
                            "name": "Visible Top Holding",
                            "isin": "US0000000001",
                            "country": "United States",
                            "sector": "Technology",
                            "weight_pct": 10.0,
                        }
                    ],
                    snapshot_status="partial",
                    exposures=exposures,
                    instrument_type=instrument_type,
                )
                upsert_asset_allocation(
                    card_id,
                    {
                        "source": "morningstar",
                        "equity": 80.0,
                        "cash": 20.0,
                    },
                )
                portfolio = self.service.create(
                    self.user_id,
                    PortfolioCreateRequest(
                        name=f"Only {instrument_type}",
                        allocation_mode="weight",
                        positions=[
                            PortfolioPositionInput(card_id=card_id, weight_pct=100)
                        ],
                    ),
                )

                composition = self.service.composition(self.user_id, portfolio.id)

                countries = {
                    item.label: item.weight_pct for item in composition.countries
                }
                sectors = {item.label: item.weight_pct for item in composition.sectors}
                regions = {item.label: item.weight_pct for item in composition.regions}
                self.assertAlmostEqual(countries["Japan"], 48.0)
                self.assertAlmostEqual(countries["United States"], 32.0)
                self.assertAlmostEqual(countries["Altre classi di attivo"], 20.0)
                self.assertAlmostEqual(sectors["Technology"], 40.0)
                self.assertAlmostEqual(sectors["Industrials"], 40.0)
                # Le macroregioni si aggregano dagli aggregati Morningstar, con lo
                # stesso trattamento del basis azionario (80%) di paesi e settori.
                self.assertAlmostEqual(regions["Greater Asia"], 48.0)
                self.assertAlmostEqual(regions["Americas"], 32.0)
                self.assertAlmostEqual(regions["Altre classi di attivo"], 20.0)
                self.assertAlmostEqual(composition.holdings_coverage_pct, 10.0)
                self.assertTrue(
                    any(
                        "aggregati Morningstar" in warning
                        for warning in composition.positions[0].warnings
                    )
                )

    def test_shares_mode_uses_cached_prices(self) -> None:
        world_id, tech_id = self._two_cards_with_holdings()
        upsert_prices(
            "morningstar",
            "IE00B4L5Y983",
            [
                {
                    "trade_date": "2026-06-08",
                    "close": 100.0,
                    "fetched_at": "2026-06-09T00:00:00+00:00",
                }
            ],
        )
        upsert_prices(
            "morningstar",
            "IE00BGV5VN51",
            [
                {
                    "trade_date": "2026-06-08",
                    "close": 50.0,
                    "fetched_at": "2026-06-09T00:00:00+00:00",
                }
            ],
        )

        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Quote",
                allocation_mode="shares",
                positions=[
                    PortfolioPositionInput(card_id=world_id, shares=3),
                    PortfolioPositionInput(card_id=tech_id, shares=2),
                ],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        self.assertAlmostEqual(composition.total_market_value or 0, 400.0)
        self.assertEqual(composition.currency, "EUR")
        weights = {p.card_id: p.weight_pct for p in composition.positions}
        self.assertAlmostEqual(weights[world_id], 75.0)
        self.assertAlmostEqual(weights[tech_id], 25.0)

    def test_asset_classes_come_from_the_declared_fund_allocation(self) -> None:
        etf_id = self._create_card(
            "IE00B4L5Y983",
            "ETF bilanciato",
            holdings=[{"name": "Titolo A", "isin": "XX01", "weight_pct": 100.0}],
        )
        upsert_asset_allocation(
            etf_id,
            {
                "source": "morningstar",
                "as_of": "2026-05-31",
                "equity": 60.0,
                "bond": 35.0,
                "cash": 5.0,
            },
        )
        stock_id = self._create_card("US0378331005", "Apple")
        upsert_prices(
            "morningstar",
            "IE00B4L5Y983",
            [
                {
                    "trade_date": "2026-06-08",
                    "close": 100.0,
                    "fetched_at": "2026-06-09T00:00:00+00:00",
                }
            ],
        )
        upsert_prices(
            "morningstar",
            "US0378331005",
            [
                {
                    "trade_date": "2026-06-08",
                    "close": 100.0,
                    "fetched_at": "2026-06-09T00:00:00+00:00",
                }
            ],
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Misto",
                allocation_mode="shares",
                positions=[
                    PortfolioPositionInput(card_id=etf_id, shares=1),
                    PortfolioPositionInput(card_id=stock_id, shares=1),
                ],
            ),
        )
        # La scheda azione va marcata come tale per contare come 100% azionario.
        update_instrument_card(
            stock_id, {"instrument_type": "stock"}, {"instrument_type"}
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        classes = {item.label: item.weight_pct for item in composition.asset_classes}
        # ETF al 50% del portafoglio: 30 azionario + 17,5 obbligazionario + 2,5 liquidita'.
        # Azione al 50%: tutto azionario. Totale azionario = 80.
        self.assertAlmostEqual(classes["Azionario"], 80.0, places=4)
        self.assertAlmostEqual(classes["Obbligazionario"], 17.5, places=4)
        self.assertAlmostEqual(classes["Liquidita'"], 2.5, places=4)
        self.assertAlmostEqual(composition.asset_class_coverage_pct, 100.0, places=2)

    def test_a_certificate_weighs_in_its_own_class(self) -> None:
        """Non azionario, non obbligazionario: certificato.

        Dedurre la classe dal sottostante lo farebbe sparire dentro qualcosa che
        non e'. Un Express su tre titoli con barriera al 50% si comporta come
        un'azione finche' la barriera tiene e come tutt'altro appena cede, e
        chiamarlo 'Azionario' direbbe una cosa falsa proprio quando conta.
        """
        etf_id = self._create_card(
            "IE00B4L5Y983",
            "ETF azionario",
            holdings=[{"name": "Titolo A", "isin": "XX01", "weight_pct": 100.0}],
        )
        upsert_asset_allocation(
            etf_id,
            {"source": "morningstar", "as_of": "2026-05-31", "equity": 100.0},
        )
        certificate_id = self._create_card(
            "XS2725065580", "Equity protection", instrument_type="certificate"
        )
        for provider, symbol in (
            ("morningstar", "IE00B4L5Y983"),
            ("borsaitaliana", "XS2725065580"),
        ):
            upsert_prices(
                provider,
                symbol,
                [
                    {
                        "trade_date": "2026-06-08",
                        "close": 100.0,
                        "fetched_at": "2026-06-09T00:00:00+00:00",
                    }
                ],
            )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Con certificato",
                allocation_mode="shares",
                positions=[
                    PortfolioPositionInput(card_id=etf_id, shares=1),
                    PortfolioPositionInput(card_id=certificate_id, shares=1),
                ],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        classes = {item.label: item.weight_pct for item in composition.asset_classes}
        self.assertAlmostEqual(classes["Azionario"], 50.0, places=4)
        self.assertAlmostEqual(classes["Certificati"], 50.0, places=4)
        self.assertNotIn("Obbligazionario", classes)
        # Nessuno snapshot holdings richiesto: la posizione *e'* la propria
        # esposizione, quindi la copertura resta piena e non c'e' l'avviso.
        self.assertAlmostEqual(composition.asset_class_coverage_pct, 100.0, places=2)

    def test_a_certificate_is_priced_in_euro_per_piece(self) -> None:
        """Il corso /100 e' delle obbligazioni, non dei certificati.

        Un certificato SeDeX con nominale 1.000 quotava 978,75 all'inizio delle
        negoziazioni: il prezzo e' il pezzo. Applicargli il fattore dei bond ne
        dividerebbe il controvalore per cento.
        """
        from app.services.portfolios import price_factor

        self.assertEqual(price_factor("certificate"), 1.0)
        self.assertEqual(price_factor("bond"), 0.01)

    def test_a_matured_certificate_is_not_worth_a_hundred(self) -> None:
        """Un'obbligazione rimborsa il nominale, un certificato quel che dice il
        payoff -- e quel numero non lo si inventa: senza, la posizione resta non
        valorizzata e la app lo dice."""
        from app.services.portfolios import matured_price

        card = {"instrument_type": "certificate", "maturity_date": "2020-01-01"}
        self.assertIsNone(matured_price(card).price)
        self.assertEqual(
            matured_price({**card, "instrument_type": "bond"}).price, 100.0
        )
        # Scritto sulla scheda, invece, vale.
        self.assertEqual(matured_price({**card, "redemption_price": 87.5}).price, 87.5)

    def test_commodity_funds_reclassify_the_other_bucket(self) -> None:
        # Un ETC sull'oro e uno sul rame: Morningstar li dichiara 'Altro' 100%,
        # ma la categoria dice che sono materie prime. L'oro va da solo.
        gold_id = self._create_card(
            "IE00B579F325",
            "Invesco Physical Gold ETC",
            holdings=[{"name": "Gold", "weight_pct": 100.0}],
        )
        copper_id = self._create_card(
            "GB00B15KXQ89",
            "WisdomTree Copper",
            holdings=[{"name": "TRS Copper", "weight_pct": 100.0}],
        )
        for card_id in (gold_id, copper_id):
            update_instrument_card(
                card_id,
                {"asset_class": "EAA Fund Commodities - Industrial & Broad Metals"},
                {"asset_class"},
            )
            upsert_asset_allocation(
                card_id,
                {
                    "source": "morningstar",
                    "as_of": "2026-05-31",
                    "equity": 0.0,
                    "bond": 0.0,
                    "cash": 0.0,
                    "other": 100.0,
                    "not_classified": 0.0,
                },
            )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Metalli",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(card_id=gold_id, weight_pct=60),
                    PortfolioPositionInput(card_id=copper_id, weight_pct=40),
                ],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        classes = {item.label: item.weight_pct for item in composition.asset_classes}
        self.assertAlmostEqual(classes["Oro"], 60.0, places=4)
        self.assertAlmostEqual(classes["Materie prime"], 40.0, places=4)
        self.assertNotIn("Altro", classes)

    def test_non_commodity_funds_keep_their_other_bucket(self) -> None:
        # Un fondo bilanciato con una quota 'Altro' resta 'Altro': la
        # riclassificazione scatta solo sulla categoria commodities.
        card_id = self._create_card(
            "IE00B4L5Y983",
            "ETF bilanciato con residuo",
            holdings=[{"name": "Titolo A", "weight_pct": 100.0}],
        )
        upsert_asset_allocation(
            card_id,
            {
                "source": "morningstar",
                "as_of": "2026-05-31",
                "equity": 90.0,
                "other": 10.0,
            },
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Bilanciato",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=card_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        classes = {item.label: item.weight_pct for item in composition.asset_classes}
        self.assertAlmostEqual(classes["Azionario"], 90.0, places=4)
        self.assertAlmostEqual(classes["Altro"], 10.0, places=4)

    def test_currency_exposure_comes_from_the_underlying_rows(self) -> None:
        card_id = self._create_card(
            "IE00B4L5Y983",
            "ETF globale",
            holdings=[
                {
                    "name": "Apple",
                    "isin": "XX01",
                    "currency": "USD",
                    "weight_pct": 60.0,
                },
                {
                    "name": "Nestle",
                    "isin": "XX02",
                    "currency": "CHF",
                    "weight_pct": 30.0,
                },
                {"name": "SAP", "isin": "XX03", "currency": "EUR", "weight_pct": 10.0},
            ],
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Pesi",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=card_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        currencies = {item.label: item.weight_pct for item in composition.currencies}
        self.assertAlmostEqual(currencies["USD"], 60.0, places=4)
        self.assertAlmostEqual(currencies["CHF"], 30.0, places=4)
        self.assertAlmostEqual(currencies["EUR"], 10.0, places=4)

    def test_missing_asset_allocation_warns_instead_of_guessing(self) -> None:
        card_id = self._create_card(
            "IE00B4L5Y983",
            "ETF senza allocazione",
            holdings=[{"name": "Titolo A", "isin": "XX01", "weight_pct": 100.0}],
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Pesi",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=card_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        self.assertEqual(composition.asset_classes, [])
        self.assertEqual(composition.asset_class_coverage_pct, 0)
        self.assertTrue(
            any("classe di attivo" in w for w in composition.positions[0].warnings),
            composition.positions[0].warnings,
        )

    def test_concentration_uses_all_holdings_not_only_the_top_companies(self) -> None:
        # 150 titoli minuscoli piu' uno dominante: la lista companies e' troncata
        # a 100, ma HHI e top-10 devono contare tutti i titoli.
        holdings = [
            {"name": f"Titolo {i}", "isin": f"XX{i:08d}", "weight_pct": 0.5}
            for i in range(150)
        ]
        holdings.append({"name": "Gigante", "isin": "XX99999999", "weight_pct": 25.0})
        card_id = self._create_card(
            "IE00B4L5Y983",
            "ETF a coda lunga",
            holdings=holdings,
            snapshot_status="partial",
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Coda lunga",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=card_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        self.assertEqual(len(composition.companies), 100)  # lista troncata
        self.assertEqual(
            composition.concentration.distinct_holdings, 151
        )  # ma conta tutti
        # top-10 = gigante 25% + nove titoli da 0,5% = 29,5.
        self.assertAlmostEqual(
            composition.concentration.top10_weight_pct, 29.5, places=2
        )
        # HHI = 25^2 + 150 * 0.5^2 = 625 + 37,5 = 662,5.
        self.assertAlmostEqual(composition.concentration.hhi, 662.5, places=1)

    def test_single_stock_portfolio_is_maximally_concentrated(self) -> None:
        stock_id = self._create_card("US0378331005", "Apple")
        update_instrument_card(
            stock_id, {"instrument_type": "stock"}, {"instrument_type"}
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Solo Apple",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=stock_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        self.assertEqual(composition.concentration.distinct_holdings, 1)
        self.assertAlmostEqual(composition.concentration.hhi, 10000.0, places=1)
        self.assertAlmostEqual(
            composition.concentration.top10_weight_pct, 100.0, places=2
        )
        self.assertEqual(composition.overlaps, [])

    def test_missing_price_and_snapshot_produce_warnings(self) -> None:
        card_id = self._create_card("IE00B4L5Y983", "Senza dati")
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Incompleto",
                allocation_mode="shares",
                positions=[PortfolioPositionInput(card_id=card_id, shares=5)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        position = composition.positions[0]
        self.assertFalse(position.holdings_available)
        self.assertTrue(any("prezzo" in w.lower() for w in position.warnings))
        self.assertEqual(composition.holdings_coverage_pct, 0)

    def test_unreliable_snapshot_is_flagged_on_the_position(self) -> None:
        card_id = self._create_card(
            "IE00B4L5Y983",
            "Pesi sballati",
            holdings=[
                {"name": "Titolo A", "isin": "XX0000000001", "weight_pct": 3400.0},
                {"name": "Titolo B", "isin": "XX0000000002", "weight_pct": 2300.0},
            ],
            snapshot_status="partial",
        )
        upsert_prices(
            "morningstar",
            "IE00B4L5Y983",
            [
                {
                    "trade_date": "2026-06-08",
                    "close": 100.0,
                    "fetched_at": "2026-06-09T00:00:00+00:00",
                }
            ],
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Snapshot inattendibile",
                allocation_mode="shares",
                positions=[PortfolioPositionInput(card_id=card_id, shares=5)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        position = composition.positions[0]
        self.assertTrue(
            any("partial" in warning for warning in position.warnings),
            position.warnings,
        )


class AssetClassExposureTests(IsolatedPortfolioTestCase):
    """Geografia e settori di una classe di attivo per volta.

    Le distribuzioni del portafoglio intero mescolano azioni e obbligazioni:
    "United States 88%" non dice se sono azioni americane o Treasury. Qui la
    stessa domanda e' posta a una classe sola, e i pesi tornano a base 100 su
    quella classe.
    """

    _EQUITY_EXPOSURES: ClassVar[dict] = {
        "source": "morningstar_aggregate",
        "basis": "equity",
        "sectors": [{"label": "Technology", "weight_pct": 100.0}],
        "countries": [
            {"label": "Japan", "weight_pct": 60.0},
            {"label": "United States", "weight_pct": 40.0},
        ],
        "regions": [{"label": "Greater Asia", "weight_pct": 100.0}],
    }
    _BOND_EXPOSURES: ClassVar[dict] = {
        "source": "morningstar_aggregate",
        "basis": "fixed_income",
        "sectors": [{"label": "Government", "weight_pct": 100.0}],
        "countries": [{"label": "Germany", "weight_pct": 100.0}],
        "regions": [],
    }

    def _by_class(self, composition) -> dict[str, object]:
        return {item.asset_class: item for item in composition.by_asset_class}

    def _mixed_portfolio(self) -> object:
        """Un fondo azionario (80% azioni, 20% liquidita') e uno obbligazionario,
        50 e 50: due classi che le sole distribuzioni d'insieme confonderebbero."""
        equity_id = self._create_card(
            "LU0000000101",
            "Fondo azionario",
            holdings=[
                {
                    "name": "Sony Group",
                    "isin": "JP3435000009",
                    "country": "Japan",
                    "sector": "Technology",
                    "weight_pct": 100.0,
                }
            ],
            exposures=self._EQUITY_EXPOSURES,
            instrument_type="fund",
        )
        upsert_asset_allocation(
            equity_id, {"source": "morningstar", "equity": 80.0, "cash": 20.0}
        )
        bond_id = self._create_card(
            "LU0000000102",
            "Fondo obbligazionario",
            holdings=[
                {
                    "name": "Bund 2033",
                    "isin": "DE0001102481",
                    "country": "Germany",
                    "sector": "Government",
                    "weight_pct": 100.0,
                }
            ],
            exposures=self._BOND_EXPOSURES,
            instrument_type="fund",
        )
        upsert_asset_allocation(bond_id, {"source": "morningstar", "bond": 100.0})
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Bilanciato",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(card_id=equity_id, weight_pct=50),
                    PortfolioPositionInput(card_id=bond_id, weight_pct=50),
                ],
            ),
        )
        return self.service.composition(self.user_id, portfolio.id)

    def test_each_class_carries_its_own_geography_rescaled_to_100(self) -> None:
        composition = self._mixed_portfolio()

        by_class = self._by_class(composition)
        self.assertEqual(set(by_class), {"equity", "bond"})

        equity = by_class["equity"]
        countries = {item.label: item.weight_pct for item in equity.countries}
        # Nella vista d'insieme il Giappone vale 24 (50% x 80% azioni x 60%); qui
        # la domanda e' un'altra -- di che cos'e' fatto l'azionario -- e la
        # risposta e' la ripartizione del fondo, intatta.
        self.assertAlmostEqual(countries["Japan"], 60.0, places=4)
        self.assertAlmostEqual(countries["United States"], 40.0, places=4)
        self.assertAlmostEqual(sum(countries.values()), 100.0, places=4)
        # La liquidita' del fondo azionario non e' geografia dell'azionario: la
        # voce che la raccoglieva nella vista d'insieme qui non ha senso.
        self.assertNotIn("Altre classi di attivo", countries)
        self.assertNotIn("Germany", countries)

        bond = by_class["bond"]
        self.assertEqual(
            {item.label: item.weight_pct for item in bond.countries}, {"Germany": 100.0}
        )

    def test_the_class_weight_matches_the_asset_class_donut(self) -> None:
        composition = self._mixed_portfolio()

        by_class = self._by_class(composition)
        donut = {item.label: item.weight_pct for item in composition.asset_classes}
        # Il selettore e la ciambella devono raccontare lo stesso portafoglio:
        # sono due letture dello stesso numero, e vederle discordare toglierebbe
        # fiducia a entrambe.
        self.assertAlmostEqual(
            by_class["equity"].weight_pct, donut["Azionario"], places=4
        )
        self.assertAlmostEqual(
            by_class["bond"].weight_pct, donut["Obbligazionario"], places=4
        )
        self.assertAlmostEqual(by_class["equity"].weight_pct, 40.0, places=4)
        self.assertAlmostEqual(by_class["bond"].coverage_pct, 100.0, places=2)

    def test_the_overall_distributions_are_left_untouched(self) -> None:
        """Il controllo del controllo: la vista d'insieme non deve cambiare.

        Le viste per classe passano dalla stessa funzione di accumulo, con il
        bucket 'Altre classi di attivo' spento da un parametro. E' il punto in cui
        si romperebbe in silenzio la pagina che c'era prima.
        """
        composition = self._mixed_portfolio()

        countries = {item.label: item.weight_pct for item in composition.countries}
        self.assertAlmostEqual(countries["Japan"], 24.0, places=4)
        self.assertAlmostEqual(countries["United States"], 16.0, places=4)
        self.assertAlmostEqual(countries["Germany"], 50.0, places=4)
        # La liquidita' del fondo azionario: 50% x 20%.
        self.assertAlmostEqual(countries["Altre classi di attivo"], 10.0, places=4)

    def test_without_aggregates_the_rows_say_which_class_they_are(self) -> None:
        """Un fondo che non pubblica ripartizioni per classe non e' perso: sono le
        righe stesse a dichiarare se sono azioni o obbligazioni."""
        card_id = self._create_card(
            "LU0000000103",
            "Bilanciato senza aggregati",
            holdings=[
                {
                    "name": "Apple Inc",
                    "isin": "US0378331005",
                    "country": "United States",
                    "sector": "Technology",
                    "security_type": "ST",
                    "weight_pct": 60.0,
                },
                {
                    "name": "Bund 2033",
                    "isin": "DE0001102481",
                    "country": "Germany",
                    "sector": "Government",
                    "security_type": "Bond",
                    "weight_pct": 40.0,
                },
            ],
            instrument_type="fund",
        )
        upsert_asset_allocation(
            card_id, {"source": "morningstar", "equity": 60.0, "bond": 40.0}
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Righe miste",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=card_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        by_class = self._by_class(composition)
        self.assertEqual(
            {item.label: item.weight_pct for item in by_class["equity"].countries},
            {"United States": 100.0},
        )
        self.assertEqual(
            {item.label: item.weight_pct for item in by_class["bond"].countries},
            {"Germany": 100.0},
        )
        self.assertAlmostEqual(by_class["equity"].coverage_pct, 100.0, places=2)

    def test_an_unrecognised_security_type_lowers_the_coverage(self) -> None:
        """'FO' e 'FC' sono codici del fornitore: indovinarne la classe sarebbe una
        supposizione, quindi quelle righe non si attribuiscono. Il peso pero' non
        sparisce in silenzio -- scende la copertura dichiarata."""
        card_id = self._create_card(
            "LU0000000104",
            "Con righe non riconosciute",
            holdings=[
                {
                    "name": "Apple Inc",
                    "isin": "US0378331005",
                    "country": "United States",
                    "sector": "Technology",
                    "security_type": "ST",
                    "weight_pct": 70.0,
                },
                {
                    "name": "BlackRock ICS USD Liquidity",
                    "isin": "IE00B50QMP13",
                    "country": "Ireland",
                    "security_type": "FO",
                    "weight_pct": 30.0,
                },
            ],
            instrument_type="fund",
        )
        upsert_asset_allocation(card_id, {"source": "morningstar", "equity": 100.0})
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Righe opache",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=card_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        equity = self._by_class(composition)["equity"]
        self.assertAlmostEqual(equity.coverage_pct, 70.0, places=2)
        # Cio' che si mostra resta comunque su base 100: e' la ripartizione della
        # sola parte coperta, e la riga di copertura dice quanto vale.
        self.assertEqual(
            {item.label: item.weight_pct for item in equity.countries},
            {"United States": 100.0},
        )
        self.assertNotIn("Ireland", {item.label for item in equity.countries})

    def test_a_single_stock_is_its_own_asset_class(self) -> None:
        stock_id = self._create_card("US0378331005", "Apple", holdings=None)
        update_instrument_card(
            stock_id,
            {
                "instrument_type": "stock",
                "country": "United States",
                "sector": "Technology",
            },
            {"instrument_type", "country", "sector"},
        )
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Una sola azione",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=stock_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        equity = self._by_class(composition)["equity"]
        self.assertEqual(
            {item.label: item.weight_pct for item in equity.countries},
            {"United States": 100.0},
        )
        self.assertAlmostEqual(equity.coverage_pct, 100.0, places=2)

    def test_a_single_class_portfolio_has_nothing_to_choose(self) -> None:
        """Con una classe sola il selettore non va disegnato: sarebbe una scelta
        finta fra 'tutto' e 'la stessa identica cosa'."""
        card_id = self._create_card(
            "LU0000000105",
            "Solo azionario",
            holdings=[
                {
                    "name": "Apple Inc",
                    "isin": "US0378331005",
                    "country": "United States",
                    "sector": "Technology",
                    "security_type": "ST",
                    "weight_pct": 100.0,
                }
            ],
            instrument_type="etf",
        )
        upsert_asset_allocation(card_id, {"source": "morningstar", "equity": 100.0})
        portfolio = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Puro azionario",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=card_id, weight_pct=100)],
            ),
        )

        composition = self.service.composition(self.user_id, portfolio.id)

        self.assertEqual(
            [item.asset_class for item in composition.by_asset_class], ["equity"]
        )

    def test_cash_and_gold_produce_no_class_view(self) -> None:
        """Liquidita', oro e materie prime non hanno una geografia da mostrare: non
        devono generare una pillola che si apre sul vuoto."""
        composition = self._mixed_portfolio()

        # Il fondo azionario e' per il 20% liquidita', che infatti compare nella
        # ciambella ma non fra le classi selezionabili.
        classes = {item.label for item in composition.asset_classes}
        self.assertIn("Liquidita'", classes)
        self.assertNotIn(
            "cash", {item.asset_class for item in composition.by_asset_class}
        )


class SavedBenchmarkTests(IsolatedPortfolioTestCase):
    """Il benchmark scelto viene ricordato, e non sopravvive a chi lo definiva."""

    def _real(self) -> str:
        return self.service.create(
            self.user_id, PortfolioCreateRequest(name="Reale", kind="real")
        ).id

    def _model(self, card_id: str, name: str = "Modello") -> str:
        return self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name=name,
                kind="benchmark",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=card_id, weight_pct=100)],
            ),
        ).id

    def test_the_choice_survives_a_reload(self) -> None:
        card_id = self._create_card("IE00B4L5Y983", "MSCI World")
        real = self._real()

        self.service.update(
            self.user_id, real, PortfolioUpdateRequest(benchmark_card_id=card_id)
        )

        self.assertEqual(
            self.service.get(self.user_id, real).benchmark_card_id, card_id
        )

    def test_choosing_a_portfolio_clears_the_saved_card(self) -> None:
        card_id = self._create_card("IE00B4L5Y983", "MSCI World")
        real = self._real()
        model = self._model(card_id)

        self.service.update(
            self.user_id, real, PortfolioUpdateRequest(benchmark_card_id=card_id)
        )
        # Sono alternativi: il frontend manda entrambe le chiavi, una a null.
        self.service.update(
            self.user_id,
            real,
            PortfolioUpdateRequest(
                benchmark_card_id=None, benchmark_portfolio_id=model
            ),
        )

        saved = self.service.get(self.user_id, real)
        self.assertIsNone(saved.benchmark_card_id)
        self.assertEqual(saved.benchmark_portfolio_id, model)

    def test_two_benchmarks_at_once_are_refused(self) -> None:
        card_id = self._create_card("IE00B4L5Y983", "MSCI World")
        real = self._real()
        model = self._model(card_id)

        with self.assertRaises(PortfolioError):
            self.service.update(
                self.user_id,
                real,
                PortfolioUpdateRequest(
                    benchmark_card_id=card_id, benchmark_portfolio_id=model
                ),
            )

    def test_a_benchmark_set_one_key_at_a_time_is_still_refused(self) -> None:
        """Il controllo guarda lo stato risultante, non solo cio' che arriva."""
        card_id = self._create_card("IE00B4L5Y983", "MSCI World")
        real = self._real()
        model = self._model(card_id)
        self.service.update(
            self.user_id, real, PortfolioUpdateRequest(benchmark_card_id=card_id)
        )

        with self.assertRaises(PortfolioError):
            self.service.update(
                self.user_id, real, PortfolioUpdateRequest(benchmark_portfolio_id=model)
            )

    def test_a_portfolio_cannot_be_its_own_benchmark(self) -> None:
        real = self._real()

        with self.assertRaises(PortfolioError):
            self.service.update(
                self.user_id, real, PortfolioUpdateRequest(benchmark_portfolio_id=real)
            )

    def test_deleting_the_card_costs_the_comparison_not_the_portfolio(self) -> None:
        card_id = self._create_card("IE00B4L5Y983", "MSCI World")
        real = self._real()
        self.service.update(
            self.user_id, real, PortfolioUpdateRequest(benchmark_card_id=card_id)
        )

        delete_instrument_card(card_id)

        # Il riferimento non resta appeso: senza questo, l'andamento del
        # portafoglio risponderebbe 'scheda non trovata' e la pagina si
        # fermerebbe li', per una scheda che non c'entra col portafoglio.
        saved = self.service.get(self.user_id, real)
        self.assertIsNone(saved.benchmark_card_id)

    def test_deleting_the_benchmark_portfolio_costs_the_comparison(self) -> None:
        card_id = self._create_card("IE00B4L5Y983", "MSCI World")
        real = self._real()
        model = self._model(card_id)
        self.service.update(
            self.user_id, real, PortfolioUpdateRequest(benchmark_portfolio_id=model)
        )

        self.service.delete(self.user_id, model)

        self.assertIsNone(self.service.get(self.user_id, real).benchmark_portfolio_id)

    def test_only_a_real_portfolio_has_a_benchmark(self) -> None:
        card_id = self._create_card("IE00B4L5Y983", "MSCI World")
        model = self._model(card_id, name="Un modello")

        # Un modello non ha un andamento nel tempo da confrontare: accettare la
        # scelta e poi ignorarla sarebbe peggio che rifiutarla.
        with self.assertRaises(PortfolioError):
            self.service.update(
                self.user_id, model, PortfolioUpdateRequest(benchmark_card_id=card_id)
            )

    def test_the_pac_instalment_is_remembered_and_cleared(self) -> None:
        """La rata del PAC si ricorda come benchmark e modello, e si azzera con null."""
        real = self._real()

        self.service.update(
            self.user_id, real, PortfolioUpdateRequest(pac_amount=500.0)
        )
        self.assertEqual(self.service.get(self.user_id, real).pac_amount, 500.0)

        self.service.update(self.user_id, real, PortfolioUpdateRequest(pac_amount=None))
        self.assertIsNone(self.service.get(self.user_id, real).pac_amount)

    def test_only_a_real_portfolio_has_a_pac(self) -> None:
        card_id = self._create_card("IE00B4L5Y983", "MSCI World")
        model = self._model(card_id, name="Un modello")

        with self.assertRaises(PortfolioError):
            self.service.update(
                self.user_id, model, PortfolioUpdateRequest(pac_amount=500.0)
            )


if __name__ == "__main__":
    unittest.main()
