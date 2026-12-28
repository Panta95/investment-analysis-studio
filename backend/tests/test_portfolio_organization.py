"""Organization stays independent from materialized positions and accounting history."""

import sqlite3
import unittest
from uuid import uuid4

from _api_support import ApiTestCase
from app.core.config import settings
from app.db.connection import get_connection
from app.db.instrument_cards import delete_instrument_card, insert_instrument_card
from app.db.transactions import replace_positions


class PortfolioOrganizationTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.card_id = insert_instrument_card(
            {
                "primary_identifier": "TEST",
                "primary_identifier_type": "ticker",
                "instrument_type": "stock",
                "name": "Test",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )["id"]
        self.portfolio = self.make_portfolio()
        self.url = f"/api/portfolios/{self.portfolio}/organization"

    def make_portfolio(self, kind="portfolio"):
        response = self.client.post(
            "/api/portfolios",
            json={
                "name": "Test",
                "kind": kind,
                "positions": [{"card_id": self.card_id, "shares": 10}],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    def save(self, url=None, category="equity", **changes):
        url = url or self.url
        current = self.client.get(url).json()
        payload = {
            **current,
            "expected_revision": current["revision"],
            "assignments": {self.card_id: category},
            **changes,
        }
        return self.client.patch(url, json=payload)

    def test_isolation_persistence_orders_and_revision(self):
        initial = self.client.get(self.url).json()
        self.assertEqual(initial["assignments"], {})
        self.assertEqual(len(initial["categories"]), 8)
        result = self.save(category_sort="weight", position_sort="asc")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["revision"], 1)
        other = self.make_portfolio("benchmark")
        self.assertEqual(
            self.save(f"/api/portfolios/{other}/organization", "bonds").status_code, 200
        )
        replace_positions(self.portfolio, [])
        replace_positions(self.portfolio, [(self.card_id, 25)])
        self.assertEqual(
            self.client.get(self.url).json()["assignments"][self.card_id], "equity"
        )
        self.assertEqual(self.save().status_code, 200)
        stale = self.save(expected_revision=0, category="cash")
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(
            self.client.get(self.url).json()["assignments"][self.card_id], "equity"
        )

    def test_the_card_default_category_fills_what_the_portfolio_leaves_open(self):
        response = self.client.patch(
            f"/api/cards/{self.card_id}", json={"default_category": "diversifiers"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["default_category"], "diversifiers")
        self.assertEqual(
            self.client.patch(
                f"/api/cards/{self.card_id}", json={"default_category": "equity_core"}
            ).status_code,
            422,
        )
        organization = self.client.get(self.url).json()
        self.assertEqual(organization["assignments"], {})
        self.assertEqual(
            organization["default_assignments"], {self.card_id: "diversifiers"}
        )
        # Salvare l'ordine non rende la predefinita una scelta del portafoglio.
        current = self.client.get(self.url).json()
        saved = self.client.patch(
            self.url,
            json={**current, "category_sort": "weight", "expected_revision": 0},
        ).json()
        self.assertEqual(saved["assignments"], {})
        self.assertEqual(saved["default_assignments"], {self.card_id: "diversifiers"})
        chosen = self.save(category="bonds").json()
        self.assertEqual(chosen["assignments"], {self.card_id: "bonds"})
        self.assertEqual(chosen["default_assignments"], {})

    def test_effective_assignments_prefer_the_choice(self):
        from app.schemas.portfolio_organization import PortfolioOrganization

        organization = PortfolioOrganization(
            portfolio_id="p",
            assignments={"a": "bonds"},
            default_assignments={"b": "equity"},
        )
        self.assertEqual(
            organization.effective().assignments, {"a": "bonds", "b": "equity"}
        )

    def test_validation_is_atomic(self):
        self.assertEqual(self.save(category="equity_core").status_code, 422)
        self.assertEqual(self.save(group_order=["cash"] * 5).status_code, 422)
        self.assertEqual(self.save(assignments={"unknown": "cash"}).status_code, 400)
        self.assertEqual(self.client.get(self.url).json()["revision"], 0)
        self.save()
        self.assertEqual(self.save().json()["revision"], 1)  # no-op
        self.assertEqual(self.save(assignments={}).json()["assignments"], {})

    def test_accounting_undo_does_not_remove_classification(self):
        changed = self.client.patch(
            f"/api/portfolios/{self.portfolio}",
            json={
                "positions": [{"card_id": self.card_id, "shares": 20}],
            },
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        before = self.client.get("/api/history").json()
        self.save()
        self.assertEqual(
            self.client.get("/api/history").json()["revision"], before["revision"]
        )
        for direction, expected in [("undo", 10), ("redo", 20)]:
            state = self.client.get("/api/history").json()
            response = self.client.post(
                f"/api/history/{direction}",
                json={
                    "expected_revision": state["revision"],
                    "action_id": state[f"{direction}_action"]["id"],
                },
                headers={"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 200, response.text)
            detail = self.client.get(f"/api/portfolios/{self.portfolio}").json()
            self.assertEqual(detail["positions"][0]["shares"], expected)
            self.assertEqual(
                self.client.get(self.url).json()["assignments"][self.card_id],
                "equity",
            )
        self.client.patch(f"/api/portfolios/{self.portfolio}", json={"positions": []})
        self.client.patch(
            f"/api/portfolios/{self.portfolio}",
            json={"positions": [{"card_id": self.card_id, "shares": 10}]},
        )
        self.assertEqual(
            self.client.get(self.url).json()["assignments"][self.card_id], "equity"
        )

    def test_owner_and_cascades(self):
        self.save()
        with get_connection() as connection:
            user_id = connection.execute(
                "SELECT user_id FROM portfolios WHERE id = ?", (self.portfolio,)
            ).fetchone()[0]
        from app.services.errors import NotFoundError
        from app.services.portfolio_organization import get_organization

        with self.assertRaises(NotFoundError):
            get_organization("another-user", self.portfolio)
        self.assertEqual(get_organization(user_id, self.portfolio).revision, 1)
        delete_instrument_card(self.card_id)
        self.assertEqual(self.client.get(self.url).json()["assignments"], {})
        self.client.delete(f"/api/portfolios/{self.portfolio}")
        with get_connection() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM portfolio_organization"
                ).fetchone()[0],
                0,
            )

    def test_sqlite_backup(self):
        self.save()
        backup = self.test_dir / "copy.sqlite3"
        with (
            sqlite3.connect(settings.db_path) as source,
            sqlite3.connect(backup) as target,
        ):
            source.backup(target)
            self.assertEqual(
                target.execute(
                    "SELECT category_id FROM portfolio_categories"
                ).fetchone()[0],
                "equity",
            )
            from app.db.schema import SCHEMA_VERSION

            self.assertEqual(
                target.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION
            )

    def test_partial_patch_preserves_assignments_and_foreign_user_cannot_read_or_write(
        self,
    ):
        self.save()
        response = self.client.patch(
            self.url, json={"expected_revision": 1, "position_sort": "name"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["assignments"][self.card_id], "equity")
        self.client.post(
            "/api/users", json={"username": "member", "password": "password-member"}
        )
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "member", "password": "password-member"},
        )
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(
            self.client.patch(
                self.url,
                json={"expected_revision": 2, "assignments": {self.card_id: "cash"}},
            ).status_code,
            404,
        )

    def test_real_trades_preserve_category_after_full_sale_and_repurchase(self):
        real = self.client.post(
            "/api/portfolios", json={"name": "Reale categorie", "kind": "real"}
        ).json()["id"]
        trades = f"/api/portfolios/{real}/transactions"
        for kind, date in [
            ("buy", "2026-01-05"),
            ("sell", "2026-02-05"),
            ("buy", "2026-03-05"),
        ]:
            response = self.client.post(
                trades,
                json={
                    "card_id": self.card_id,
                    "type": kind,
                    "trade_date": date,
                    "quantity": 10,
                    "price": 100,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            url = f"/api/portfolios/{real}/organization"
            if date == "2026-01-05":
                self.assertEqual(self.save(url, "cash").status_code, 200)
            self.assertEqual(
                self.client.get(url).json()["assignments"][self.card_id], "cash"
            )

    def test_concurrent_writers_only_one_revision_wins(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from app.schemas.portfolio_organization import OrganizationUpdate
        from app.services.errors import ConflictError
        from app.services.portfolio_organization import update_organization

        with get_connection() as connection:
            user = connection.execute(
                "SELECT user_id FROM portfolios WHERE id = ?", (self.portfolio,)
            ).fetchone()[0]
        barrier = Barrier(2)

        def write(category):
            barrier.wait()
            try:
                return update_organization(
                    user,
                    self.portfolio,
                    OrganizationUpdate(
                        expected_revision=0, assignments={self.card_id: category}
                    ),
                ).revision
            except ConflictError:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(write, ["cash", "bonds"]))
        self.assertCountEqual(results, [1, "conflict"])


class EquivalentGroupCategoryTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.a, self.b = [
            insert_instrument_card(
                {
                    "primary_identifier": isin,
                    "primary_identifier_type": "isin",
                    "isin": isin,
                    "instrument_type": "etf",
                    "name": isin,
                    "currency": "EUR",
                    "status": "active",
                    "morningstar_item_range": 0,
                }
            )["id"]
            for isin in ("IE00B4L5Y983", "IE00BJ0KDQ92")
        ]
        response = self.client.post(
            "/api/portfolios", json={"name": "Reale", "kind": "real"}
        )
        self.portfolio = response.json()["id"]
        for card_id in (self.a, self.b):
            bought = self.client.post(
                f"/api/portfolios/{self.portfolio}/transactions",
                json={
                    "card_id": card_id,
                    "type": "buy",
                    "trade_date": "2026-01-02",
                    "quantity": 1,
                    "price": 100,
                },
            )
            self.assertEqual(bought.status_code, 200, bought.text)
        self.url = f"/api/portfolios/{self.portfolio}/organization"
        group = self.client.post(
            "/api/equivalent-groups",
            json={"name": "MSCI World", "card_ids": [self.a, self.b]},
        )
        self.group = group.json()["id"]

    def patch(self, **changes):
        current = self.client.get(self.url).json()
        return self.client.patch(
            self.url,
            json={**current, "expected_revision": current["revision"], **changes},
        )

    def effective(self):
        from app.schemas.portfolio_organization import PortfolioOrganization

        return PortfolioOrganization(**self.client.get(self.url).json()).effective()

    def test_members_that_agree_give_the_group_its_category(self):
        self.patch(assignments={self.a: "equity"})
        organization = self.client.get(self.url).json()
        self.assertEqual(organization["group_categories"][self.group], "equity")
        self.assertEqual(organization["equivalents"][0]["card_ids"], [self.a, self.b])
        assignments = self.effective().assignments
        self.assertEqual(assignments[self.b], "equity")
        self.assertEqual(assignments[self.group], "equity")

    def test_members_that_disagree_leave_the_group_unclassified_until_chosen(self):
        self.patch(assignments={self.a: "equity", self.b: "tactical"})
        organization = self.client.get(self.url).json()
        self.assertIsNone(organization["group_categories"][self.group])
        self.assertEqual(
            organization["group_conflicts"][self.group], ["equity", "tactical"]
        )
        self.assertNotIn(self.a, self.effective().assignments)

        response = self.patch(group_assignments={self.group: "tactical"})
        self.assertEqual(response.status_code, 200, response.text)
        organization = response.json()
        self.assertEqual(organization["group_assignments"], {self.group: "tactical"})
        self.assertEqual(organization["group_categories"][self.group], "tactical")
        self.assertEqual(organization["group_conflicts"], {})
        self.assertEqual(self.effective().assignments[self.a], "tactical")
        # La scelta del membro resta salvata: torna a valere se esce dal gruppo.
        self.assertEqual(organization["assignments"][self.a], "equity")

    def test_model_portfolios_stay_per_instrument(self):
        model = self.client.post(
            "/api/portfolios",
            json={
                "name": "Modello",
                "kind": "portfolio",
                "positions": [{"card_id": self.a, "shares": 1}],
            },
        ).json()["id"]
        organization = self.client.get(f"/api/portfolios/{model}/organization").json()
        self.assertEqual(organization["equivalents"], [])

    def test_unknown_groups_are_refused_and_deleting_the_group_drops_its_row(self):
        response = self.patch(group_assignments={"equivalenti:altro": "equity"})
        self.assertEqual(response.status_code, 400, response.text)
        self.patch(group_assignments={self.group: "bonds"})
        revision = self.client.get(f"/api/equivalent-groups/{self.group}").json()[
            "revision"
        ]
        self.client.delete(
            f"/api/equivalent-groups/{self.group}",
            params={"expected_revision": revision},
        )
        organization = self.client.get(self.url).json()
        self.assertEqual(organization["group_assignments"], {})
        self.assertEqual(organization["equivalents"], [])


class CertificatesCategoryTests(unittest.TestCase):
    """La categoria «Certificati» e gli ordini salvati prima che esistesse."""

    def test_an_order_saved_with_six_categories_gets_the_new_ones_after_bonds(self):
        from app.schemas.portfolio_organization import OrganizationValues

        old = ["cash", "bonds", "equity", "tactical", "commodities", "diversifiers"]
        values = OrganizationValues(group_order=old)
        self.assertEqual(
            values.group_order,
            [
                "cash",
                "bonds",
                "balanced",
                "certificates",
                "equity",
                "tactical",
                "commodities",
                "diversifiers",
            ],
        )

    def test_an_order_saved_before_balanced_gets_it_after_bonds(self):
        from app.schemas.portfolio_organization import OrganizationValues

        old = ["certificates", "cash", "equity", "bonds", "tactical"]
        old += ["commodities", "diversifiers"]
        values = OrganizationValues(group_order=old)
        self.assertEqual(
            values.group_order,
            [
                "certificates",
                "cash",
                "equity",
                "bonds",
                "balanced",
                "tactical",
                "commodities",
                "diversifiers",
            ],
        )

    def test_a_card_can_default_to_balanced(self):
        from app.schemas.instrument_card import InstrumentCardUpdateRequest

        update = InstrumentCardUpdateRequest(default_category="balanced")
        self.assertEqual(update.default_category, "balanced")

    def test_unknown_or_repeated_categories_are_still_refused(self):
        from pydantic import ValidationError

        from app.schemas.portfolio_organization import GROUP_ORDER, OrganizationValues

        for order in (GROUP_ORDER[:-1] + ["altro"], GROUP_ORDER + ["cash"]):
            with self.subTest(order=order), self.assertRaises(ValidationError):
                OrganizationValues(group_order=order)
