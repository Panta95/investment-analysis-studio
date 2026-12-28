from _api_support import ApiTestCase
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card, upsert_exposure_override
from app.schemas.equivalents import GROUP_PREFIX, EquivalentRef
from app.schemas.portfolio_organization import PortfolioOrganization
from app.schemas.target_models import GOVT_ID, TargetModel
from app.services.target_comparison import build_comparison
from app.services.target_weights import card_weights


def _card(isin: str, name: str, instrument_type: str = "etf") -> str:
    return insert_instrument_card(
        {
            "primary_identifier": isin,
            "primary_identifier_type": "isin",
            "instrument_type": instrument_type,
            "isin": isin,
            "name": name,
            "currency": "EUR",
            "morningstar_item_range": 0,
            "status": "active",
        }
    )["id"]


class EquivalentGroupTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.iwda = _card("IE00B4L5Y983", "iShares Core MSCI World")
        self.swda = _card("IE00BJ0KDQ92", "Xtrackers MSCI World")
        self.vwce = _card("IE00BK5BQT80", "Vanguard FTSE All-World")

    def create(self, name="MSCI World", card_ids=None, status=200):
        response = self.client.post(
            "/api/equivalent-groups",
            json={"name": name, "card_ids": card_ids or [self.iwda, self.swda]},
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def target(self, instruments, status=200):
        response = self.client.post(
            "/api/target-models",
            json={
                "name": "Obiettivo",
                "categories": [
                    {
                        "category_id": "equity",
                        "weight_pct": 100,
                        "instruments": instruments,
                    }
                ],
            },
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_create_read_update_and_delete(self):
        group = self.create()
        self.assertTrue(group["id"].startswith(GROUP_PREFIX))
        self.assertEqual(
            [m["card_id"] for m in group["members"]], [self.iwda, self.swda]
        )
        listed = self.client.get("/api/equivalent-groups").json()
        self.assertEqual([g["id"] for g in listed], [group["id"]])

        response = self.client.put(
            f"/api/equivalent-groups/{group['id']}",
            json={
                "name": "Mondo sviluppato",
                "card_ids": [self.swda, self.iwda],
                "expected_revision": group["revision"],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()
        self.assertEqual(updated["revision"], group["revision"] + 1)
        self.assertEqual(updated["members"][0]["card_id"], self.swda)

        stale = self.client.put(
            f"/api/equivalent-groups/{group['id']}",
            json={
                "name": "Vecchio",
                "card_ids": [self.iwda, self.swda],
                "expected_revision": group["revision"],
            },
        )
        self.assertEqual(stale.status_code, 409, stale.text)

        deleted = self.client.delete(
            f"/api/equivalent-groups/{group['id']}",
            params={"expected_revision": updated["revision"]},
        )
        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertEqual(self.client.get("/api/equivalent-groups").json(), [])

    def test_catalog_card_ids_cannot_look_like_groups(self):
        with get_connection() as connection:
            ids = [
                row[0] for row in connection.execute("SELECT id FROM instrument_cards")
            ]
        self.assertTrue(ids)
        self.assertFalse(any(":" in i for i in ids))

    def test_members_are_real_distinct_unleveraged_and_in_one_group_only(self):
        self.create(card_ids=[self.iwda], status=422)
        self.create(card_ids=[self.iwda, self.iwda], status=422)
        self.create(card_ids=[self.iwda, "liquidita"], status=400)
        index = _card("IX0000000001", "Indice", "index")
        self.create(card_ids=[self.iwda, index], status=400)
        leveraged = _card("US0000000001", "NTSG")
        upsert_exposure_override(
            leveraged, {"equity": 90, "bond": 60, "cash": -50}, None, None
        )
        error = self.create(card_ids=[self.iwda, leveraged], status=400)
        self.assertIn("a leva", error["detail"])

        self.create()
        error = self.create("Altro", [self.swda, self.vwce], status=400)
        self.assertIn("è già nel gruppo «MSCI World»", error["detail"])
        error = self.create("msci world", [self.vwce, _card("X1", "X")], status=400)
        self.assertIn("Esiste già", error["detail"])

    def test_a_target_names_a_group_once(self):
        group = self.create()
        target = self.target([{"card_id": group["id"], "weight_pct": 100}])
        self.assertEqual(target["instrument_names"][group["id"]], "MSCI World")
        with get_connection() as connection:
            self.assertEqual(
                [
                    tuple(r)
                    for r in connection.execute(
                        "SELECT model_id, group_id FROM target_model_groups"
                    )
                ],
                [(target["id"], group["id"])],
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM target_model_cards"
                ).fetchone()[0],
                0,
            )
        error = self.target(
            [
                {"card_id": self.iwda, "weight_pct": 50},
                {"card_id": self.swda, "weight_pct": 50},
            ],
            status=400,
        )
        self.assertIn("«MSCI World»", error["detail"])
        self.target(
            [
                {"card_id": group["id"], "weight_pct": 50},
                {"card_id": self.iwda, "weight_pct": 50},
            ],
            status=400,
        )
        unknown = self.target(
            [{"card_id": f"{GROUP_PREFIX}nessuno", "weight_pct": 100}], status=400
        )
        self.assertIn("non trovato", unknown["detail"])

    def test_group_save_refuses_to_double_count_an_existing_target(self):
        self.target(
            [
                {"card_id": self.iwda, "weight_pct": 50},
                {"card_id": self.swda, "weight_pct": 50},
            ]
        )
        response = self.client.post(
            "/api/equivalent-groups",
            json={"name": "MSCI World", "card_ids": [self.iwda, self.swda]},
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(
            response.json()["detail"]["code"],
            "equivalent_target_conflict",
            response.text,
        )

    def test_a_member_named_by_a_target_links_it_and_removal_warns(self):
        group = self.create(card_ids=[self.iwda, self.swda, self.vwce])
        self.target([{"card_id": self.vwce, "weight_pct": 100}])
        self.assertEqual(
            [
                t["name"]
                for t in self.client.get("/api/equivalent-groups").json()[0]["targets"]
            ],
            ["Obiettivo"],
        )
        response = self.client.put(
            f"/api/equivalent-groups/{group['id']}",
            json={
                "name": "MSCI World",
                "card_ids": [self.iwda, self.swda],
                "expected_revision": group["revision"],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["warnings"]), 1)
        self.assertIn("ora conta da solo", response.json()["warnings"][0])

    def test_members_say_where_they_are_held_and_where_the_group_counts(self):
        group = self.create(card_ids=[self.iwda, self.swda, self.vwce])
        self.target([{"card_id": self.swda, "weight_pct": 65}])
        portfolio = self.client.post(
            "/api/portfolios", json={"name": "Core ETF", "kind": "real"}
        ).json()["id"]
        for kind, quantity in [("buy", 10), ("buy", 5), ("sell", 3)]:
            response = self.client.post(
                f"/api/portfolios/{portfolio}/transactions",
                json={
                    "card_id": self.iwda,
                    "type": kind,
                    "trade_date": "2026-10-27",
                    "quantity": quantity,
                    "price": 100,
                    "fees": 0,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
        (listed,) = self.client.get("/api/equivalent-groups").json()
        held = {m["card_id"]: m["holdings"] for m in listed["members"]}
        self.assertEqual(
            held[self.iwda],
            [{"portfolio_id": portfolio, "portfolio_name": "Core ETF", "quantity": 12}],
        )
        self.assertEqual(held[self.swda], [])
        (target,) = listed["targets"]
        self.assertEqual(
            (target["category_id"], target["weight_pct"], target["via_card_id"]),
            ("equity", 65, self.swda),
        )
        single = self.client.get(f"/api/equivalent-groups/{group['id']}").json()
        self.assertEqual(single["members"][0]["holdings"][0]["quantity"], 12)

    def test_a_group_used_by_a_target_cannot_be_deleted(self):
        group = self.create()
        self.target([{"card_id": group["id"], "weight_pct": 100}])
        response = self.client.delete(
            f"/api/equivalent-groups/{group['id']}",
            params={"expected_revision": group["revision"]},
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["targets"], ["Obiettivo"])

    def test_deleting_a_member_hands_its_target_entry_to_the_group(self):
        group = self.create()
        target = self.target([{"card_id": self.iwda, "weight_pct": 100}])
        usage = self.client.get(f"/api/cards/{self.iwda}/usage").json()
        self.assertIn("equivalent", {u["kind"] for u in usage["uses"]})
        self.assertTrue(usage["can_delete"], usage)
        preview = self.client.post(f"/api/cards/{self.iwda}/deletion-preview")
        self.assertEqual(preview.status_code, 200, preview.text)
        response = self.client.delete(
            f"/api/cards/{self.iwda}",
            headers={"X-Card-Preview-Token": preview.json()["preview_token"]},
        )
        self.assertEqual(response.status_code, 204, response.text)
        changed = self.client.get(f"/api/target-models/{target['id']}").json()
        self.assertEqual(
            changed["categories"][0]["instruments"][0]["card_id"], group["id"]
        )
        self.assertEqual(changed["instrument_names"][group["id"]], "MSCI World")
        remaining = self.client.get("/api/equivalent-groups").json()[0]
        self.assertEqual([m["card_id"] for m in remaining["members"]], [self.swda])


class EquivalentPoolingTests(ApiTestCase):
    """Confronto e pesi obiettivo vedono un gruppo come una posizione sola."""

    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.iwda = _card("IE00B4L5Y983", "iShares Core MSCI World")
        self.swda = _card("IE00BJ0KDQ92", "Xtrackers MSCI World")
        self.agg = _card("IE00B3DKXQ41", "Aggregate Bond")
        self.ref = EquivalentRef(
            id=f"{GROUP_PREFIX}w", name="MSCI World", card_ids=[self.iwda, self.swda]
        )

    def organization(self, **assignments):
        return PortfolioOrganization(
            portfolio_id="p",
            equivalents=[self.ref],
            group_categories={self.ref.id: "equity"},
            assignments=assignments,
        ).effective()

    def model(self, equity_items, bonds_items=None):
        values = {
            "name": "Obiettivo",
            "categories": [
                {
                    "category_id": "equity",
                    "weight_pct": 60,
                    "instruments": equity_items,
                },
                {
                    "category_id": "bonds",
                    "weight_pct": 40,
                    "instruments": bonds_items
                    or [{"card_id": self.agg, "weight_pct": 100}],
                },
            ],
        }
        return TargetModel(
            id="m",
            revision=1,
            created_at="x",
            updated_at="x",
            linked_portfolios=[],
            instrument_names={},
            **values,
        )

    @staticmethod
    def position(card_id, value, name=None):
        return {"card_id": card_id, "card_name": name or card_id, "market_value": value}

    def positions(self):
        return [
            self.position(self.iwda, 300, "iShares Core MSCI World"),
            self.position(self.swda, 200, "Xtrackers MSCI World"),
            self.position(self.agg, 500),
        ]

    def test_comparison_shows_one_row_with_the_members_value(self):
        model = self.model([{"card_id": self.ref.id, "weight_pct": 100}])
        comparison = build_comparison(
            "p", self.positions(), self.organization(**{self.agg: "bonds"}), model
        )
        rows = {r.id: r for r in comparison.rows}
        self.assertNotIn(self.iwda, rows)
        group = rows[self.ref.id]
        self.assertTrue(group.is_group)
        self.assertEqual(group.label, "MSCI World")
        self.assertEqual(group.market_value, 500)
        self.assertEqual(
            group.members, ["iShares Core MSCI World", "Xtrackers MSCI World"]
        )
        self.assertAlmostEqual(group.target_portfolio_pct, 60)
        self.assertAlmostEqual(group.delta_value, 100)

    def test_a_target_naming_a_member_means_the_group(self):
        model = self.model([{"card_id": self.swda, "weight_pct": 100}])
        weights = card_weights(
            self.positions(), self.organization(**{self.agg: "bonds"}), model
        ).weights
        self.assertEqual(weights, {self.ref.id: 60, self.agg: 40})

    def test_an_unlisted_group_fills_the_free_share_as_one_position(self):
        other = _card("IE00BK5BQT80", "Vanguard FTSE All-World")
        model = self.model([{"card_id": other, "weight_pct": 50}])
        positions = [*self.positions(), self.position(other, 500)]
        weights = card_weights(
            positions,
            self.organization(**{self.agg: "bonds", other: "equity"}),
            model,
        ).weights
        # La quota libera (50% dell'azionario) va a cio' che il target non elenca:
        # tutta al gruppo, che e' una posizione sola anche con due membri.
        self.assertAlmostEqual(weights[other], 30)
        self.assertAlmostEqual(weights[self.ref.id], 30)
        self.assertNotIn(self.iwda, weights)

    def test_a_group_of_government_bonds_fills_the_government_entry(self):
        btp = _card("IT0005083057", "BTP", "bond")
        btp2 = _card("IT0005083058", "BTP bis", "bond")
        with get_connection() as connection:
            connection.execute(
                "UPDATE instrument_cards SET issuer_type='government' WHERE id IN (?, ?)",
                (btp, btp2),
            )
        ref = EquivalentRef(
            id=f"{GROUP_PREFIX}b", name="BTP 2030", card_ids=[btp, btp2]
        )
        organization = PortfolioOrganization(
            portfolio_id="p",
            equivalents=[self.ref, ref],
            group_categories={self.ref.id: "equity", ref.id: "bonds"},
        ).effective()
        model = self.model(
            [{"card_id": self.ref.id, "weight_pct": 100}],
            [{"card_id": GOVT_ID, "weight_pct": 100}],
        )
        positions = [
            self.position(self.iwda, 600),
            self.position(btp, 250),
            self.position(btp2, 150),
        ]
        weights = card_weights(positions, organization, model).weights
        self.assertEqual(weights, {self.ref.id: 60, ref.id: 40})
        comparison = build_comparison("p", positions, organization, model)
        rows = {r.id: r for r in comparison.rows}
        self.assertEqual(rows[GOVT_ID].market_value, 400)

    def test_an_instrument_model_sums_the_members_weights(self):
        legacy = self.client.post(
            "/api/portfolios",
            json={
                "name": "Modello",
                "kind": "portfolio",
                "allocation_mode": "weight",
                "positions": [
                    {"card_id": self.iwda, "weight_pct": 30},
                    {"card_id": self.swda, "weight_pct": 30},
                    {"card_id": self.agg, "weight_pct": 40},
                ],
            },
        ).json()
        target = card_weights([], self.organization(), instrument_model=legacy)
        self.assertEqual(target.weights, {self.ref.id: 60, self.agg: 40})
        self.assertEqual(target.names[self.ref.id], "MSCI World")
