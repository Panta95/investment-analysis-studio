import copy
import sqlite3
from unittest.mock import patch

import _temp
from _api_support import ApiTestCase
from app.core.config import settings
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.db.schema import init_db
from app.schemas.portfolio_organization import PortfolioOrganization
from app.schemas.target_models import TargetModel
from app.services.target_comparison import build_comparison


class TargetModelsTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.card = insert_instrument_card(
            {
                "primary_identifier": "SWDA",
                "primary_identifier_type": "ticker",
                "instrument_type": "stock",
                "name": "SWDA",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )["id"]
        self.values = {
            "name": "Obiettivo",
            "categories": [
                {
                    "category_id": "equity",
                    "weight_pct": 40,
                    "tolerance_pp": 5,
                    "instruments": [
                        {"card_id": self.card, "weight_pct": 50, "tolerance_pp": 5}
                    ],
                },
                {"category_id": "bonds", "weight_pct": 60},
            ],
        }
        response = self.client.post("/api/target-models", json=self.values)
        self.assertEqual(response.status_code, 200, response.text)
        self.model = response.json()
        self.url = f"/api/target-models/{self.model['id']}"
        self.portfolio = self.client.post(
            "/api/portfolios", json={"name": "Reale", "kind": "real"}
        ).json()["id"]
        self.portfolio_url = f"/api/portfolios/{self.portfolio}"

    def test_crud_revision_and_association(self):
        response = self.client.patch(
            self.portfolio_url, json={"target_model_id": self.model["id"]}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["model_portfolio_id"])
        read = self.client.get(self.url).json()
        self.assertEqual(
            read["linked_portfolios"], [{"id": self.portfolio, "name": "Reale"}]
        )
        unchanged = self.client.put(
            self.url, json={**self.values, "expected_revision": 1}
        )
        self.assertEqual(unchanged.json()["revision"], 1)
        saved = self.client.put(
            self.url, json={**self.values, "name": "Nuovo nome", "expected_revision": 1}
        )
        self.assertEqual(saved.json()["revision"], 2)
        stale = self.client.put(self.url, json={**self.values, "expected_revision": 1})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(
            self.client.delete(self.url, params={"expected_revision": 2}).status_code,
            409,
        )
        self.client.patch(self.portfolio_url, json={"target_model_id": None})
        self.assertEqual(
            self.client.delete(self.url, params={"expected_revision": 1}).status_code,
            409,
        )
        self.assertEqual(
            self.client.delete(self.url, params={"expected_revision": 2}).status_code,
            204,
        )

    def test_switch_from_legacy_is_atomic_and_invalid_target_preserves_link(self):
        legacy = self.client.post(
            "/api/portfolios",
            json={
                "name": "Classico",
                "allocation_mode": "weight",
                "positions": [{"card_id": self.card, "weight_pct": 100}],
            },
        ).json()["id"]
        self.client.patch(self.portfolio_url, json={"model_portfolio_id": legacy})
        bad = self.client.patch(self.portfolio_url, json={"target_model_id": "missing"})
        self.assertEqual(bad.status_code, 404)
        self.assertEqual(
            self.client.get(self.portfolio_url).json()["model_portfolio_id"], legacy
        )
        switch = self.client.patch(
            self.portfolio_url, json={"target_model_id": self.model["id"]}
        )
        self.assertIsNone(switch.json()["model_portfolio_id"])
        both = self.client.patch(
            self.portfolio_url,
            json={"target_model_id": self.model["id"], "model_portfolio_id": legacy},
        )
        self.assertEqual(both.status_code, 400)
        back = self.client.patch(
            self.portfolio_url, json={"model_portfolio_id": legacy}
        )
        self.assertIsNone(back.json()["target_model_id"])
        self.assertEqual(back.json()["model_portfolio_id"], legacy)
        self.assertEqual(
            self.client.patch(
                f"/api/portfolios/{legacy}", json={"target_model_id": self.model["id"]}
            ).status_code,
            400,
        )

    def test_validation_and_rollback(self):
        for mutate in [
            lambda v: v["categories"][0].update(weight_pct=41),
            lambda v: v["categories"][0]["instruments"].append(
                {"card_id": self.card, "weight_pct": 20}
            ),
            lambda v: v["categories"][0]["instruments"][0].update(weight_pct=101),
            lambda v: v["categories"][0].update(tolerance_pp=-1),
            lambda v: v["categories"][0].update(category_id="unknown"),
            lambda v: v["categories"][0].update(category_id="equity_core"),
        ]:
            values = copy.deepcopy(self.values)
            mutate(values)
            response = self.client.put(
                self.url, json={**values, "expected_revision": 1}
            )
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(self.client.get(self.url).json()["revision"], 1)
        values = copy.deepcopy(self.values)
        values["categories"][0]["instruments"][0]["card_id"] = "missing"
        self.assertEqual(
            self.client.put(
                self.url, json={**values, "expected_revision": 1}
            ).status_code,
            400,
        )
        with get_connection() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM target_model_cards"
                ).fetchone()[0],
                1,
            )

    def comparison(self, values=None, model=None, assignments=None):
        positions = (
            values
            if values is not None
            else [
                {"card_id": self.card, "card_name": "SWDA", "market_value": 200},
                {"card_id": "other-equity", "market_value": 200},
                {"card_id": "bond", "market_value": 600},
            ]
        )
        organization = PortfolioOrganization(
            portfolio_id=self.portfolio,
            assignments=assignments
            or {
                self.card: "equity",
                "other-equity": "equity",
                "bond": "bonds",
            },
        )
        return build_comparison(
            self.portfolio,
            positions,
            organization,
            TargetModel(**(model or self.model)),
        )

    def test_conditional_weights_free_residue_and_money(self):
        result = self.comparison()
        rows = {r.id: r for r in result.rows}
        self.assertEqual(result.total_market_value, 1000)
        self.assertEqual(rows[self.card].target_portfolio_pct, 20)
        self.assertEqual(rows[self.card].actual_pct, 50)
        self.assertEqual(rows[self.card].delta_value, 0)
        self.assertEqual(rows[self.card].status, "within")
        self.assertEqual(rows["equity"].free_pct, 50)
        self.assertIsNone(rows["other-equity"].target_pct)
        self.assertEqual(rows["other-equity"].denominator, "Azionario")
        self.assertEqual(rows["other-equity"].actual_pct, 50)

    def test_inclusive_bands_and_null_versus_zero(self):
        for amount, status in [
            (180, "within"),
            (220, "within"),
            (179.99, "below"),
            (220.01, "above"),
        ]:
            rows = {
                r.id: r
                for r in self.comparison(
                    values=[
                        {"card_id": self.card, "market_value": amount},
                        {"card_id": "other-equity", "market_value": 400 - amount},
                        {"card_id": "bond", "market_value": 600},
                    ]
                ).rows
            }
            self.assertEqual(rows[self.card].status, status)
        model = copy.deepcopy(self.model)
        model["categories"][0]["instruments"][0]["tolerance_pp"] = 0
        self.assertEqual(
            next(
                r for r in self.comparison(model=model).rows if r.id == self.card
            ).status,
            "within",
        )
        model["categories"][0]["instruments"][0]["tolerance_pp"] = None
        self.assertEqual(
            next(
                r for r in self.comparison(model=model).rows if r.id == self.card
            ).status,
            "no_band",
        )

    def test_the_narrower_of_absolute_and_relative_band_wins(self):
        from app.services.target_models import effective_band

        self.assertEqual(effective_band(10, 2, 25), (2, "absolute"))
        self.assertEqual(effective_band(4, 2, 25), (1, "relative"))
        self.assertEqual(effective_band(8, 2, 25), (2, "absolute"))
        self.assertEqual(effective_band(40, None, 10), (4, "relative"))
        self.assertEqual(effective_band(40, 5, None), (5, "absolute"))
        self.assertEqual(effective_band(40, None, None), (None, None))

    def test_relative_band_is_measured_on_the_local_target(self):
        model = copy.deepcopy(self.model)
        # Strumento al 50% dell'Azionario: 10% del target sono ±5 p.p., ma
        # l'assoluta e' 3 p.p., piu' stretta. Categoria al 40%: 5% sono ±2 p.p.
        model["categories"][0]["tolerance_pp"] = None
        model["categories"][0]["tolerance_rel_pct"] = 5
        model["categories"][0]["instruments"][0]["tolerance_pp"] = 3
        model["categories"][0]["instruments"][0]["tolerance_rel_pct"] = 10
        rows = {
            r.id: r
            for r in self.comparison(
                model=model,
                values=[
                    {"card_id": self.card, "market_value": 215},
                    {"card_id": "other-equity", "market_value": 185},
                    {"card_id": "bond", "market_value": 600},
                ],
            ).rows
        }
        instrument, category = rows[self.card], rows["equity"]
        self.assertEqual((instrument.band_pp, instrument.band_source), (3, "absolute"))
        self.assertEqual((instrument.lower_pct, instrument.upper_pct), (47, 53))
        self.assertEqual(instrument.status, "above")
        self.assertEqual((category.band_pp, category.band_source), (2, "relative"))
        self.assertEqual((category.lower_pct, category.upper_pct), (38, 42))
        self.assertEqual(category.status, "within")

    def test_relative_band_is_saved_and_old_models_read_as_before(self):
        values = copy.deepcopy(self.values)
        values["categories"][0]["tolerance_rel_pct"] = 20
        saved = self.client.put(
            self.url,
            json={**values, "expected_revision": self.model["revision"]},
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["categories"][0]["tolerance_rel_pct"], 20)
        # Un modello salvato prima non ha il campo: vale None, e la banda e' la sua.
        self.assertIsNone(self.model["categories"][0].get("tolerance_rel_pct"))

    def test_target_amount_is_saved_and_old_models_have_none(self):
        self.assertIsNone(self.model["target_amount"])
        saved = self.client.put(
            self.url,
            json={
                **self.values,
                "target_amount": 120000,
                "expected_revision": self.model["revision"],
            },
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["target_amount"], 120000)
        self.assertEqual(saved.json()["revision"], self.model["revision"] + 1)
        self.assertEqual(self.client.get(self.url).json()["target_amount"], 120000)
        rejected = self.client.put(
            self.url,
            json={
                **self.values,
                "target_amount": 0,
                "expected_revision": saved.json()["revision"],
            },
        )
        self.assertEqual(rejected.status_code, 422)

    def test_missing_valuation_zero_and_mismatched_categories(self):
        missing = self.comparison(
            values=[
                {"card_id": self.card, "market_value": None},
                {"card_id": "bond", "market_value": 600},
            ]
        )
        self.assertFalse(missing.complete)
        self.assertFalse(any(r.status == "within" for r in missing.rows))
        self.assertTrue(all(r.delta_value is None for r in missing.rows))
        empty = self.comparison(values=[])
        instrument = next(r for r in empty.rows if r.id == self.card)
        self.assertEqual(instrument.market_value, 0)
        self.assertIsNone(instrument.actual_pct)
        self.assertEqual(instrument.status, "unavailable")
        absent = self.comparison(
            values=[
                {"card_id": "other-equity", "market_value": 400},
                {"card_id": "bond", "market_value": 600},
            ]
        )
        instrument = next(r for r in absent.rows if r.id == self.card)
        self.assertEqual(instrument.status, "below")
        self.assertEqual(instrument.delta_value, 200)
        mismatch = self.comparison(assignments={self.card: "bonds", "bond": "bonds"})
        instrument = next(r for r in mismatch.rows if r.id == self.card)
        self.assertEqual(instrument.status, "mismatch")
        self.assertIsNone(instrument.delta_value)
        self.assertTrue(mismatch.warnings)

    def test_http_comparison_real_empty_and_legacy(self):
        self.client.patch(
            self.portfolio_url, json={"target_model_id": self.model["id"]}
        )
        response = self.client.get(self.portfolio_url + "/target-comparison")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["model_kind"], "categories")
        self.assertEqual(response.json()["total_market_value"], 0)
        self.assertEqual(
            next(r for r in response.json()["rows"] if r["id"] == self.card)[
                "target_portfolio_pct"
            ],
            20,
        )
        legacy = {
            "id": "legacy",
            "name": "Classico",
            "positions": [
                {"card_id": self.card, "weight_pct": 20},
                {"card_id": "disabled", "weight_pct": 80, "enabled": False},
            ],
        }
        result = build_comparison(
            self.portfolio,
            [{"card_id": self.card, "market_value": 100}],
            PortfolioOrganization(portfolio_id=self.portfolio),
            instrument_model=legacy,
        )
        self.assertEqual(
            next(r for r in result.rows if r.id == self.card).target_pct, 100
        )
        self.assertNotIn("disabled", [r.id for r in result.rows])

    def test_legacy_targets_exclude_unlisted_holdings_without_free_residue(self):
        result = build_comparison(
            self.portfolio,
            [
                {"card_id": self.card, "market_value": 400},
                {"card_id": "outside", "market_value": 600},
            ],
            PortfolioOrganization(portfolio_id=self.portfolio),
            instrument_model={
                "id": "legacy",
                "name": "Classico",
                "positions": [{"card_id": self.card, "weight_pct": 40}],
            },
        )
        rows = {r.id: r for r in result.rows}
        self.assertEqual(rows["outside"].target_pct, 0)
        self.assertEqual(rows["outside"].delta_value, -600)
        self.assertEqual(rows[self.card].target_pct, 100)

    def test_foreign_owner_and_delete_permission(self):
        self.switch_to_new_user("other", "password-sicura", role="member")
        self.assertEqual(self.client.get("/api/target-models").json(), [])
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(
            self.client.put(
                self.url, json={**self.values, "expected_revision": 1}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(self.portfolio_url + "/target-comparison").status_code, 404
        )
        self.assertEqual(
            self.client.delete(self.url, params={"expected_revision": 1}).status_code,
            403,
        )
        own = self.client.post(
            "/api/portfolios", json={"name": "Altro", "kind": "real"}
        ).json()["id"]
        self.assertEqual(
            self.client.patch(
                f"/api/portfolios/{own}", json={"target_model_id": self.model["id"]}
            ).status_code,
            404,
        )

    def test_sqlite_backup_preserves_targets(self):
        self.client.patch(
            self.portfolio_url, json={"target_model_id": self.model["id"]}
        )
        backup = self.test_dir / "backup.sqlite3"
        with (
            sqlite3.connect(settings.db_path) as source,
            sqlite3.connect(backup) as dest,
        ):
            source.backup(dest)
        with sqlite3.connect(backup) as db:
            self.assertEqual(
                db.execute(
                    "SELECT target_model_id FROM portfolios WHERE id=?",
                    (self.portfolio,),
                ).fetchone()[0],
                self.model["id"],
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM target_model_cards").fetchone()[0], 1
            )
        restored_path = self.test_dir / "restored.sqlite3"
        with sqlite3.connect(backup) as source, sqlite3.connect(restored_path) as dest:
            source.backup(dest)
        with _temp.overridden_settings(db_path=restored_path):
            init_db()
            restored = self.client.get(self.url)
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertEqual(restored.json()["categories"], self.model["categories"])
            self.assertEqual(
                restored.json()["linked_portfolios"][0]["id"], self.portfolio
            )

    def test_referenced_instrument_cannot_be_deleted_and_owner_can_be_removed(self):
        denied = self.client.delete(f"/api/cards/{self.card}")
        self.assertEqual(denied.status_code, 409, denied.text)
        preview = self.client.post(f"/api/cards/{self.card}/deletion-preview").json()
        self.assertEqual(preview["counts"]["target"], 1)
        self.assertTrue(preview["can_delete"])
        self.client.patch(
            self.portfolio_url, json={"target_model_id": self.model["id"]}
        )
        with get_connection() as db:
            user_id = db.execute(
                "SELECT user_id FROM target_models WHERE id=?", (self.model["id"],)
            ).fetchone()[0]
            db.execute("DELETE FROM users WHERE id=?", (user_id,))
            self.assertEqual(
                db.execute("SELECT count(*) FROM target_models").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM portfolios").fetchone()[0], 0
            )

    def test_sorting_and_mismatch_never_produce_a_false_local_weight(self):
        org = PortfolioOrganization(
            portfolio_id=self.portfolio,
            category_sort="weight",
            position_sort="asc",
            assignments={self.card: "bonds", "other": "equity"},
        )
        result = build_comparison(
            self.portfolio,
            [
                {"card_id": self.card, "market_value": 600},
                {"card_id": "other", "market_value": 100},
            ],
            org,
            TargetModel(**self.model),
        )
        self.assertEqual(result.rows[0].id, "bonds")
        instruments = [r for r in result.rows if r.kind == "instrument"]
        self.assertEqual(instruments[0].id, "other")
        mismatch = next(r for r in instruments if r.id == self.card)
        self.assertEqual(mismatch.status, "mismatch")
        self.assertIsNone(mismatch.actual_pct)
        self.assertAlmostEqual(mismatch.portfolio_pct, 600 / 700 * 100)

    def test_write_failure_rolls_back_entire_model(self):
        with patch(
            "app.services.target_models.get_target_model",
            side_effect=RuntimeError("readback failed"),
        ):
            failed = self.client.post(
                "/api/target-models", json={**self.values, "name": "Fallito"}
            )
        self.assertEqual(failed.status_code, 500)
        self.assertEqual(len(self.client.get("/api/target-models").json()), 1)
