"""Esposizione economica degli strumenti a leva e target misurati in esposizione.

L'esempio e' NTSG: 90% azioni, 60% Treasury con futures, -50% di finanziamento.
"""

from __future__ import annotations

from _api_support import ApiTestCase
from _portfolio_support import RebalanceTestCase
from app.db.instrument_cards import insert_instrument_card, upsert_asset_allocation
from app.schemas.portfolio import (
    PortfolioCreateRequest,
    PortfolioPositionInput,
    PortfolioUpdateRequest,
)
from app.schemas.portfolio_organization import OrganizationUpdate
from app.schemas.target_models import TargetModelValues
from app.services.errors import ServiceError
from app.services.exposure import (
    effective_allocation,
    exposure_legs,
    save_override,
)
from app.services.portfolio_organization import update_organization
from app.services.target_comparison import get_comparison
from app.services.target_models import save_target_model

NTSG = {"source": "morningstar", "equity": 90.0, "bond": 60.0, "cash": -50.0}


class EffectiveAllocationTests(RebalanceTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.card = self._card("IE000663OC03", "NTSG", price=100.0)

    def test_the_financing_of_a_leveraged_fund_is_kept(self) -> None:
        upsert_asset_allocation(self.card, NTSG)
        allocation = effective_allocation(self.card)
        self.assertEqual(allocation.shares["cash"], -50.0)
        self.assertTrue(allocation.leveraged)
        self.assertAlmostEqual(allocation.leverage, 1.5)
        legs = {
            leg.asset_class: leg.amount
            for leg in exposure_legs(10000, allocation, "equity")
        }
        self.assertEqual(legs, {"equity": 9000, "bond": 6000, "cash": -5000})

    def test_a_small_negative_cash_is_not_leverage(self) -> None:
        upsert_asset_allocation(
            self.card, {"source": "morningstar", "equity": 100.4, "cash": -0.4}
        )
        allocation = effective_allocation(self.card)
        self.assertNotIn("cash", allocation.shares)
        self.assertFalse(allocation.leveraged)

    def test_the_manual_allocation_wins_and_survives_the_provider(self) -> None:
        upsert_asset_allocation(self.card, {"source": "morningstar", "equity": 100.0})
        save_override(self.card, {"equity": 90, "bond": 60, "cash": -50}, None, None)
        upsert_asset_allocation(self.card, {"source": "morningstar", "equity": 99.0})
        allocation = effective_allocation(self.card)
        self.assertEqual(allocation.source, "manual")
        self.assertEqual(allocation.shares, {"equity": 90, "bond": 60, "cash": -50})

    def test_the_manual_allocation_is_checked(self) -> None:
        for shares, message in [
            ({"equity": 90, "bond": 60}, "sommare al 100%"),
            ({"equity": 110, "bond": -10}, "Solo la liquidità"),
            ({"equity": 102, "cash": -2}, "non è leva"),
        ]:
            with self.subTest(shares=shares):
                with self.assertRaisesRegex(ServiceError, message):
                    save_override(self.card, shares, None, None)


class LeveragedCompositionTests(RebalanceTestCase):
    def test_the_portfolio_shows_the_extra_bonds_and_the_financing(self) -> None:
        ntsg = self._card("IE000663OC03", "NTSG", price=100.0)
        upsert_asset_allocation(ntsg, NTSG)
        portfolio = self.portfolios.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Pesi",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=ntsg, weight_pct=100)],
            ),
        )
        composition = self.portfolios.composition(self.user_id, portfolio.id)
        classes = {item.label: item.weight_pct for item in composition.asset_classes}
        self.assertEqual(classes, {"Azionario": 90.0, "Obbligazionario": 60.0})
        self.assertEqual(composition.financing_pct, 50.0)
        self.assertEqual(composition.asset_class_coverage_pct, 100.0)


class ExposureTargetTests(RebalanceTestCase):
    """NTSG, un ETF azionario e uno obbligazionario, 10.000 euro ciascuno."""

    def setUp(self) -> None:
        super().setUp()
        self.ntsg = self._card("IE000663OC03", "NTSG", price=100.0)
        self.equity = self._card("IE00B4L5Y983", "Azionario", price=100.0)
        self.bonds = self._card("IE00BDBRDM35", "Obbligazionario", price=100.0)
        upsert_asset_allocation(self.ntsg, NTSG)
        for card_id in (self.ntsg, self.equity, self.bonds):
            self._buy(card_id, 100, 100.0)
        update_organization(
            self.user_id,
            self.portfolio_id,
            OrganizationUpdate(
                assignments={
                    self.ntsg: "equity",
                    self.equity: "equity",
                    self.bonds: "bonds",
                },
                expected_revision=0,
            ),
        )

    def _target(self, equity: float, bonds: float, **values) -> str:
        model = save_target_model(
            self.user_id,
            TargetModelValues(
                name="Efficient core",
                measure="exposure",
                categories=[
                    {"category_id": "equity", "weight_pct": equity},
                    {"category_id": "bonds", "weight_pct": bonds},
                ],
                **values,
            ),
        )
        self.portfolios.update(
            self.user_id,
            self.portfolio_id,
            PortfolioUpdateRequest(target_model_id=model.id),
        )
        return model.id

    def test_the_leverage_decides_how_much_of_the_leveraged_fund(self) -> None:
        # 70 + 50 = 120: 20 di finanziamento, cioe' 40 di NTSG (che finanzia
        # 0,5 per euro). NTSG porta 36 di azioni e 24 di obbligazioni: il resto
        # (34 e 26) lo riempiono gli altri due.
        self._target(70, 50)
        result = self.service.build(self.user_id, self.portfolio_id)
        weights = {row.card_id: row.target_weight_pct for row in result.rows}
        self.assertAlmostEqual(weights[self.ntsg], 40.0)
        self.assertAlmostEqual(weights[self.equity], 34.0)
        self.assertAlmostEqual(weights[self.bonds], 26.0)

    def test_the_comparison_measures_exposure_and_leverage(self) -> None:
        self._target(70, 50)
        comparison = get_comparison(self.user_id, self.portfolio_id)
        rows = {row.id: row for row in comparison.rows}
        self.assertEqual(comparison.measure, "exposure")
        # Oggi un terzo ciascuno: NTSG porta 30 di azioni e 20 di obbligazioni.
        self.assertAlmostEqual(rows["equity"].actual_pct, 100 / 3 + 30)
        self.assertAlmostEqual(rows["bonds"].actual_pct, 100 / 3 + 20)
        self.assertAlmostEqual(rows["leveraged"].actual_pct, 100 / 3)
        self.assertAlmostEqual(rows["leveraged"].target_pct, 40.0)
        self.assertEqual(rows[self.ntsg].parent_id, "leveraged")
        self.assertAlmostEqual(rows[self.ntsg].target_portfolio_pct, 40.0)
        self.assertAlmostEqual(rows[self.equity].actual_pct, 100.0)
        self.assertAlmostEqual(comparison.financing_pct, 100 / 6)
        self.assertAlmostEqual(comparison.target_financing_pct, 20.0)
        self.assertAlmostEqual(comparison.target_exposure_pct, 120.0)
        self.assertEqual(comparison.warnings, [])

    def test_a_target_the_leveraged_fund_overshoots_is_refused(self) -> None:
        # 30 + 90 = 120: servono 40 di NTSG, che da soli portano 36 di azioni.
        self._target(30, 90)
        with self.assertRaisesRegex(ServiceError, "oltre il target"):
            self.service.build(self.user_id, self.portfolio_id)
        comparison = get_comparison(self.user_id, self.portfolio_id)
        self.assertTrue(any("oltre il target" in w for w in comparison.warnings))

    def test_leverage_without_a_leveraged_fund_is_refused(self) -> None:
        upsert_asset_allocation(self.ntsg, {"source": "morningstar", "equity": 100.0})
        self._target(70, 50)
        with self.assertRaisesRegex(ServiceError, "strumento a leva"):
            self.service.build(self.user_id, self.portfolio_id)

    def test_no_leverage_means_selling_the_leveraged_fund(self) -> None:
        self._target(60, 40)
        result = self.service.build(self.user_id, self.portfolio_id)
        weights = {row.card_id: row.target_weight_pct for row in result.rows}
        self.assertAlmostEqual(weights[self.ntsg], 0.0)
        self.assertAlmostEqual(weights[self.equity], 60.0)
        self.assertAlmostEqual(weights[self.bonds], 40.0)

    def test_where_a_leveraged_fund_may_stay_is_checked(self) -> None:
        with self.assertRaisesRegex(ServiceError, "è a leva"):
            save_target_model(
                self.user_id,
                TargetModelValues(
                    name="Sbagliato",
                    measure="exposure",
                    categories=[
                        {
                            "category_id": "equity",
                            "weight_pct": 100,
                            "instruments": [{"card_id": self.ntsg, "weight_pct": 100}],
                        }
                    ],
                ),
            )
        upsert_asset_allocation(self.equity, {"source": "morningstar", "equity": 100.0})
        with self.assertRaisesRegex(ServiceError, "non è a leva"):
            self._target(
                70, 50, leveraged=[{"card_id": self.equity, "weight_pct": 100}]
            )
        with self.assertRaisesRegex(ValueError, "solo nei target misurati"):
            TargetModelValues(
                name="Capitale",
                categories=[{"category_id": "equity", "weight_pct": 100}],
                leveraged=[{"card_id": self.ntsg, "weight_pct": 100}],
            )
        with self.assertRaisesRegex(ValueError, "almeno al 100%"):
            TargetModelValues(
                name="Corto",
                measure="exposure",
                categories=[{"category_id": "equity", "weight_pct": 90}],
            )

    def test_the_leveraged_share_is_saved_and_read_back(self) -> None:
        model_id = self._target(
            70, 50, leveraged=[{"card_id": self.ntsg, "weight_pct": 100}]
        )
        comparison = get_comparison(self.user_id, self.portfolio_id)
        self.assertEqual(comparison.model_id, model_id)
        rows = {row.id: row for row in comparison.rows}
        self.assertAlmostEqual(rows[self.ntsg].target_pct, 100.0)
        self.assertAlmostEqual(rows[self.ntsg].target_portfolio_pct, 40.0)


class ExposureApiTests(ApiTestCase):
    def test_the_card_shows_saves_and_clears_the_manual_allocation(self) -> None:
        self.setup_and_login()
        card = insert_instrument_card(
            {
                "primary_identifier": "IE000663OC03",
                "primary_identifier_type": "isin",
                "instrument_type": "etf",
                "isin": "IE000663OC03",
                "name": "NTSG",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )["id"]
        url = f"/api/cards/{card}/exposure"
        saved = self.client.put(
            url, json={"equity": 90, "bond": 60, "cash": -50, "notes": "KID"}
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        exposure = saved.json()["exposure"]
        self.assertEqual(exposure["source"], "manual")
        self.assertEqual(exposure["leverage"], 1.5)
        self.assertEqual(saved.json()["exposure_override"]["notes"], "KID")
        refused = self.client.put(url, json={"equity": 90, "bond": 60})
        self.assertEqual(refused.status_code, 400, refused.text)
        cleared = self.client.delete(url)
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(cleared.json()["exposure"])
