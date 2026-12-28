"""Custom model allocation: math, persistence, compatibility and consumers."""

import copy
import json
import unittest
from datetime import date
from unittest.mock import patch

from pydantic import ValidationError

from _portfolio_support import IsolatedPortfolioTestCase
from app.db.connection import get_connection
from app.db.history_models import model_snapshot, normalize_model_snapshot
from app.db.portfolios import enabled_positions, get_portfolio
from app.schemas.portfolio import PortfolioCreateRequest, PortfolioUpdateRequest
from app.services.errors import ServiceError
from app.services.market_data import AnalysisService
from app.services.model_allocation import (
    require_complete,
    resolve_allocation,
    validate_structure,
)
from app.services.target_weights import card_weights


def category(identifier, weight, parent=None, name=None):
    return {
        "id": identifier,
        "name": name or identifier,
        "weight_pct": weight,
        "parent_id": parent,
        "sort_order": 0,
    }


def example():
    return {
        "construction_mode": "categories",
        "allocation_mode": "weight",
        "categories": [
            category("equity", 60, name="Azionario"),
            category("bonds", 40, name="Obbligazionario"),
        ],
        "positions": [
            {
                "card_id": key,
                "category_id": group,
                "relative_weight_pct": weight,
                "enabled": True,
            }
            for key, group, weight in [
                ("a", "equity", 40),
                ("b", "equity", 40),
                ("c", "equity", 20),
                ("d", "bonds", 100),
            ]
        ],
    }


class AllocationMathTests(unittest.TestCase):
    def test_listing_merge_preserves_relative_weights_and_rejects_cross_category(self):
        from app.services.card_lifecycle import _merge_positions

        rows = [
            {
                "id": key,
                "portfolio_id": "p",
                "card_id": key,
                "enabled": True,
                "category_id": "core",
                "relative_weight_pct": weight,
                "sort_order": index,
            }
            for index, (key, weight) in enumerate([("a", 60), ("b", 40)])
        ]
        merged = _merge_positions(copy.deepcopy(rows), "a", "b", {"p": "Modello"})
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["relative_weight_pct"], 100)
        self.assertEqual(merged[0]["category_id"], "core")
        rows[1]["category_id"] = "satellite"
        with self.assertRaisesRegex(ServiceError, "stessa categoria"):
            _merge_positions(rows, "a", "b", {"p": "Modello"})

    def test_relative_weights_and_disabled_positions(self):
        model = example()
        self.assertEqual(
            resolve_allocation(model)["weights"], {"a": 24, "b": 24, "c": 12, "d": 40}
        )
        model["positions"][0]["enabled"] = False
        result = resolve_allocation(model)
        self.assertTrue(result["complete"])
        for key, weight in {"a": 0, "b": 40, "c": 20, "d": 40}.items():
            self.assertAlmostEqual(result["weights"][key], weight)
        self.assertEqual(model["positions"][0]["relative_weight_pct"], 40)

    def test_a_disabled_category_leaves_the_others_in_proportion(self):
        model = example()
        model["categories"][1]["enabled"] = False
        result = resolve_allocation(model)
        self.assertTrue(result["complete"])
        self.assertEqual(result["input_total"], 60)
        # Azionario resta solo e diventa il 100%: 40/40/20 al suo interno.
        for key, weight in {"a": 40, "b": 40, "c": 20, "d": 0}.items():
            self.assertAlmostEqual(result["weights"][key], weight)
        # Spenta, una categoria senza strumenti attivi non rende incompleto il modello.
        model["positions"][3]["enabled"] = False
        self.assertTrue(resolve_allocation(model)["complete"])
        model["categories"][0]["enabled"] = False
        self.assertIn(
            "Inserisci almeno una categoria con peso positivo.",
            resolve_allocation(model)["issues"],
        )

    def test_absolute_weight_becomes_relative_to_its_category(self):
        # Azionario al 50%: A relativo 50, B assoluto 25 -> B e' il 50% della
        # categoria, quindi entrambi pesano il 25% del portafoglio.
        model = example()
        model["categories"][0]["weight_pct"] = 50
        model["categories"][1]["weight_pct"] = 50
        model["positions"] = [
            {"card_id": "a", "category_id": "equity", "relative_weight_pct": 50},
            {"card_id": "b", "category_id": "equity", "absolute_weight_pct": 25},
            {"card_id": "d", "category_id": "bonds", "relative_weight_pct": 100},
        ]
        result = resolve_allocation(model)
        self.assertTrue(result["complete"])
        self.assertEqual(result["weights"], {"a": 25, "b": 25, "d": 50})
        self.assertEqual(result["category_input_totals"], {"equity": 100, "bonds": 100})
        # La categoria cambia peso: l'assoluto resta tale e si riconverte.
        model["categories"][0]["weight_pct"] = 100
        model["categories"][1]["weight_pct"] = 100
        self.assertEqual(resolve_allocation(model)["input_total"], 200)
        self.assertEqual(resolve_allocation(model)["weights"]["b"], 25)

    def test_input_totals_are_reported_before_normalization(self):
        model = example()
        model["categories"][0]["weight_pct"] = 70
        model["positions"][3]["relative_weight_pct"] = 90
        result = resolve_allocation(model)
        self.assertEqual(result["input_total"], 110)
        self.assertEqual(result["category_input_totals"], {"equity": 100, "bonds": 90})
        self.assertAlmostEqual(result["weights"]["d"], 40 / 110 * 100)

    def test_normalizes_at_each_level_and_does_not_fill_holes(self):
        model = example()
        model["categories"][0]["weight_pct"] = 30
        model["categories"][1]["weight_pct"] = 15
        self.assertAlmostEqual(resolve_allocation(model)["weights"]["d"], 100 / 3)
        model["positions"] = [p for p in model["positions"] if p["card_id"] != "d"]
        result = resolve_allocation(model)
        self.assertFalse(result["complete"])
        self.assertAlmostEqual(sum(result["weights"].values()), 200 / 3)
        with self.assertRaisesRegex(ServiceError, "Obbligazionario"):
            require_complete(model)
        model["categories"][1]["weight_pct"] = 0
        self.assertTrue(resolve_allocation(model)["complete"])

    def test_absolute_weight_in_an_empty_category_and_empty_model(self):
        model = example()
        model["categories"][1]["weight_pct"] = 0
        model["positions"][3] = {
            "card_id": "d",
            "category_id": "bonds",
            "absolute_weight_pct": 10,
        }
        self.assertIn("Obbligazionario", " ".join(resolve_allocation(model)["issues"]))
        self.assertFalse(resolve_allocation({})["complete"])

    def test_invalid_structure_and_numbers(self):
        for modify in [
            lambda m: m["categories"].append(category("Core", 10)),
            lambda m: m["categories"].append(category("cash", 10, "equity")),
            lambda m: m["categories"].append(category("equity", 10)),
            lambda m: m["positions"][0].update(category_id="missing"),
            lambda m: m["positions"][0].update(absolute_weight_pct=10),
        ]:
            model = example()
            modify(model)
            with self.assertRaises(ServiceError):
                validate_structure(model)
        instruments = {
            "positions": [{"card_id": "a", "weight_pct": 100, "absolute_weight_pct": 5}]
        }
        with self.assertRaises(ServiceError):
            validate_structure(instruments)
        for value in [float("nan"), float("inf"), -1, 101]:
            model = example()
            model["categories"][0]["weight_pct"] = value
            with self.assertRaises(ValidationError):
                PortfolioCreateRequest(name="Test", **model)


class AllocationPersistenceTests(IsolatedPortfolioTestCase):
    def setUp(self):
        super().setUp()
        self.cards = [
            self._create_card(f"TEST{i}", f"Titolo {i}", instrument_type="stock")
            for i in range(4)
        ]
        self.values = example()
        for i, p in enumerate(self.values["positions"]):
            p.update(card_id=self.cards[i], sort_order=i)
        self.model = self.service.create(
            self.user_id, PortfolioCreateRequest(name="Categorie", **self.values)
        )

    def test_derived_weights_never_trust_client_and_preserve_inputs(self):
        body = copy.deepcopy(self.values)
        body["positions"][0]["weight_pct"] = 99
        body["positions"][0]["relative_weight_pct"] = 25
        saved = self.service.update(
            self.user_id, self.model.id, PortfolioUpdateRequest(**body)
        )
        self.assertAlmostEqual(saved.positions[0].weight_pct, 60 * 25 / 85)
        self.assertEqual(saved.positions[0].relative_weight_pct, 25)
        with get_connection() as db:
            self.assertIsNone(
                db.execute(
                    "SELECT weight_pct FROM portfolio_positions WHERE card_id=?",
                    (self.cards[0],),
                ).fetchone()[0]
            )
        self.assertTrue(saved.allocation_complete)
        snapshot = model_snapshot(self.model.id)
        self.assertEqual(normalize_model_snapshot(snapshot), snapshot)
        old = copy.deepcopy(snapshot)
        for key in (
            "construction_mode",
            "categories_json",
            "category_sort",
            "position_sort",
        ):
            old["model"].pop(key)
        for row in old["positions"]:
            for key in ("category_id", "relative_weight_pct", "sort_order"):
                row.pop(key)
        self.assertEqual(
            normalize_model_snapshot(old)["model"]["construction_mode"], "instruments"
        )

    def test_a_disabled_category_is_saved_and_weighs_nothing(self):
        body = copy.deepcopy(self.values)
        body["categories"][1]["enabled"] = False
        saved = self.service.update(
            self.user_id, self.model.id, PortfolioUpdateRequest(**body)
        )
        self.assertEqual([c.enabled for c in saved.categories], [True, False])
        self.assertAlmostEqual(sum(p.weight_pct for p in saved.positions), 100)
        self.assertEqual(
            [p.weight_pct for p in saved.positions if p.category_id == "bonds"], [0]
        )

    def test_absolute_weight_and_target_amount_are_saved(self):
        body = copy.deepcopy(self.values)
        body["positions"][2].pop("relative_weight_pct")
        body["positions"][2]["absolute_weight_pct"] = 30
        saved = self.service.update(
            self.user_id,
            self.model.id,
            PortfolioUpdateRequest(**body, target_amount=50000),
        )
        self.assertEqual(saved.target_amount, 50000)
        third = next(p for p in saved.positions if p.card_id == self.cards[2])
        self.assertEqual(third.absolute_weight_pct, 30)
        self.assertIsNone(third.relative_weight_pct)
        # 30 su 60 di Azionario = 50 relativo, contro 40 + 40 degli altri.
        self.assertAlmostEqual(third.weight_pct, 60 * 50 / 130)
        self.assertEqual(saved.allocation_input_total, 100)
        self.assertEqual(saved.category_input_totals, {"equity": 130, "bonds": 100})
        reread = self.service.get(self.user_id, self.model.id)
        self.assertEqual(reread.target_amount, 50000)
        cleared = self.service.update(
            self.user_id, self.model.id, PortfolioUpdateRequest(target_amount=None)
        )
        self.assertIsNone(cleared.target_amount)

    def test_equivalent_composition_series_and_rebalance_targets(self):
        flat = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Strumenti",
                allocation_mode="weight",
                positions=[
                    {"card_id": p.card_id, "weight_pct": p.weight_pct}
                    for p in self.model.positions
                ],
            ),
        )
        a = self.service.composition(self.user_id, self.model.id)
        b = self.service.composition(self.user_id, flat.id)
        self.assertEqual(
            {p.card_id: p.weight_pct for p in a.positions},
            {p.card_id: p.weight_pct for p in b.positions},
        )

        def targets(identifier):
            legacy = get_portfolio(identifier, self.user_id)
            return card_weights([], None, instrument_model=legacy).weights

        self.assertEqual(targets(self.model.id), targets(flat.id))

        def prices(position, *_args):
            slope = self.cards.index(position["card_id"]) + 1
            return [
                {"date": date(2024, 1, day), "price": 100 + slope * day * day}
                for day in range(1, 5)
            ]

        service = AnalysisService()
        with patch.object(service, "_composite_position_prices", side_effect=prices):
            frames = [
                service._build_composite_series(
                    get_portfolio(identifier, self.user_id),
                    analysis_key="test",
                    start_date=date(2024, 1, 1),
                    end_date=date(2024, 1, 4),
                )[0]
                for identifier in [self.model.id, flat.id]
            ]
        self.assertTrue(frames[0].equals(frames[1]))

    def test_incomplete_saved_but_consumers_reject_and_zero_branch_is_ignored(self):
        positions = self.values["positions"][:-1]
        saved = self.service.update(
            self.user_id, self.model.id, PortfolioUpdateRequest(positions=positions)
        )
        self.assertFalse(saved.allocation_complete)
        model = get_portfolio(self.model.id, self.user_id)
        for call in [
            lambda: enabled_positions(model),
            lambda: self.service.composition(self.user_id, self.model.id),
            lambda: card_weights([], None, instrument_model=model),
            lambda: AnalysisService()._build_composite_series(
                model,
                analysis_key="test",
                start_date=date(2024, 1, 1),
                end_date=date(2024, 1, 4),
            ),
        ]:
            with self.assertRaisesRegex(ServiceError, "Modello incompleto"):
                call()
        categories = copy.deepcopy(self.values["categories"])
        categories[1]["weight_pct"] = 0
        saved = self.service.update(
            self.user_id, self.model.id, PortfolioUpdateRequest(categories=categories)
        )
        self.assertTrue(saved.allocation_complete)
        self.assertAlmostEqual(sum(p.weight_pct for p in saved.positions), 100)

    def test_reordering_persists_and_mode_cannot_change(self):
        positions = copy.deepcopy(self.values["positions"])
        positions[0]["sort_order"], positions[1]["sort_order"] = 1, 0
        saved = self.service.update(
            self.user_id,
            self.model.id,
            PortfolioUpdateRequest(positions=positions, position_sort="weight"),
        )
        self.assertEqual(saved.positions[0].card_id, self.cards[1])
        self.assertEqual(saved.position_sort, "weight")
        with self.assertRaises(ServiceError):
            self.service.update(
                self.user_id,
                self.model.id,
                PortfolioUpdateRequest(construction_mode="instruments"),
            )
        self.assertEqual(
            json.loads(model_snapshot(self.model.id)["model"]["categories_json"])[0][
                "name"
            ],
            "Azionario",
        )
