from _api_support import ApiTestCase
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.schemas.target_models import GOVT_ID
from app.services.card_usage import public_usage
from app.services.exposure import save_override


def _card(identifier, instrument_type="etf", price=100.0, **extra):
    card_id = insert_instrument_card(
        {
            "primary_identifier": identifier,
            "primary_identifier_type": "isin",
            "instrument_type": instrument_type,
            "isin": identifier,
            "name": identifier,
            "currency": "EUR",
            "morningstar_item_range": 0,
            "status": "active",
            **extra,
        }
    )["id"]
    if price is not None:
        upsert_prices(
            "manual",
            card_id,
            [
                {
                    "trade_date": "2026-10-27",
                    "close": price,
                    "adj_close": price,
                    "fetched_at": "2026-10-27T18:00:00Z",
                }
            ],
        )
    return card_id


class PortfolioStatesTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.profile = self.client.post(
            "/api/profiles", json={"display_name": "Mario Rossi"}
        ).json()["id"]
        self.client.post("/api/auth/acting", json={"user_id": self.profile})
        self.swda = _card("IE00B4L5Y983", price=100.0)
        self.corp = _card("IE00CORP0001", price=200.0)
        self.btp = _card("IT0005083057", "bond", price=99.0, issuer_type="government")
        self.ntsg = _card("IE000NTSG001", price=40.0)
        save_override(self.ntsg, {"equity": 90, "bond": 60, "cash": -50}, None, None)

    def state(self, rows, cash=0.0, as_of="2026-10-28"):
        response = self.client.post(
            "/api/portfolio-states",
            json={"as_of": as_of, "cash": cash, "rows": rows},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def target(self, values):
        response = self.client.post("/api/target-models", json=values)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    def plan(self, state_id, model_id, **params):
        return self.client.get(
            f"/api/portfolio-states/{state_id}/plan",
            params={"target_model_id": model_id, "start_date": "2026-11-02", **params},
        )

    def test_only_managed_profiles_use_states(self):
        self.client.post("/api/auth/acting", json={"user_id": None})
        self.assertEqual(self.client.get("/api/portfolio-states").status_code, 403)
        self.client.post("/api/auth/acting", json={"user_id": self.profile})
        self.assertEqual(self.client.get("/api/portfolio-states").json(), [])

    def test_crud_valuation_and_revisions(self):
        state = self.state(
            [
                {"card_id": self.swda, "quantity": 10},
                {"card_id": self.btp, "quantity": 2000},
            ],
            cash=20,
        )
        rows = {r["card_id"]: r for r in state["rows"]}
        self.assertEqual(rows[self.swda]["market_value"], 1000)
        # Il corso dell'obbligazione e' in percentuale del nominale.
        self.assertEqual(rows[self.btp]["market_value"], 1980)
        self.assertEqual(state["instruments_value"], 2980)
        self.assertEqual(state["total_value"], 3000)
        url = f"/api/portfolio-states/{state['id']}"
        body = {"as_of": "2026-11-30", "cash": 0, "rows": [], "expected_revision": 1}
        self.assertEqual(self.client.put(url, json=body).json()["revision"], 2)
        self.assertEqual(self.client.put(url, json=body).status_code, 409)
        listed = self.client.get("/api/portfolio-states").json()
        self.assertEqual([s["as_of"] for s in listed], ["2026-11-30"])
        self.assertEqual(
            self.client.delete(url, params={"expected_revision": 1}).status_code, 409
        )
        self.assertEqual(
            self.client.delete(url, params={"expected_revision": 2}).status_code, 204
        )
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_invalid_rows_are_refused(self):
        duplicate = [
            {"card_id": self.swda, "quantity": 1},
            {"card_id": self.swda, "quantity": 2},
        ]
        for rows, status in (
            (duplicate, 422),
            ([{"card_id": self.swda, "quantity": 0}], 422),
            ([{"card_id": "sconosciuta", "quantity": 1}], 400),
        ):
            with self.subTest(rows=rows):
                response = self.client.post(
                    "/api/portfolio-states",
                    json={"as_of": "2026-10-28", "rows": rows},
                )
                self.assertEqual(response.status_code, status, response.text)

    def test_states_belong_to_the_profile_and_hold_their_cards(self):
        state = self.state([{"card_id": self.swda, "quantity": 1}])
        self.assertFalse(public_usage(self.swda, self.profile)["can_delete"])
        self.client.post("/api/auth/acting", json={"user_id": None})
        self.client.delete(f"/api/profiles/{self.profile}")
        self.assertTrue(public_usage(self.swda, self.profile)["can_delete"])
        self.assertNotIn(state["id"], str(public_usage(self.swda, "x")))

    def test_plan_sells_now_and_buys_over_six_months(self):
        state = self.state(
            [
                {"card_id": self.swda, "quantity": 10},
                {"card_id": self.btp, "quantity": 2000},
                {"card_id": self.corp, "quantity": 5},
            ],
            cash=20,
        )
        model = self.target(
            {
                "name": "Prudente",
                "categories": [
                    {
                        "category_id": "equity",
                        "weight_pct": 40,
                        "instruments": [{"card_id": self.swda, "weight_pct": 100}],
                    },
                    {
                        "category_id": "bonds",
                        "weight_pct": 60,
                        "instruments": [{"card_id": GOVT_ID, "weight_pct": 100}],
                    },
                ],
            }
        )
        response = self.plan(state["id"], model, buy_months=6, sell_months=0)
        self.assertEqual(response.status_code, 200, response.text)
        plan = response.json()
        self.assertEqual(plan["total"], 4000)
        rows = {r["card_id"]: r for r in plan["rows"]}
        self.assertTrue(rows[self.corp]["full_exit"])
        self.assertEqual(rows[self.corp]["quantity"], 5)
        self.assertEqual(
            (rows[self.swda]["side"], rows[self.swda]["quantity"]), ("buy", 6)
        )
        # I titoli di stato posseduti restano; la differenza si compra in euro.
        self.assertEqual(rows[self.btp]["side"], "hold")
        self.assertTrue(rows[GOVT_ID]["is_placeholder"])
        self.assertEqual(rows[GOVT_ID]["trade_value"], 420)
        self.assertIsNone(rows[GOVT_ID]["quantity"])
        self.assertEqual(len(plan["steps"]), 6)
        first = plan["steps"][0]
        self.assertEqual(first["date"], "2026-11-02")
        self.assertEqual(first["orders"][0]["card_id"], self.corp)
        self.assertEqual(first["sells"], 1000)
        swda = [
            o for s in plan["steps"] for o in s["orders"] if o["card_id"] == self.swda
        ]
        self.assertEqual([o["quantity"] for o in swda], [1] * 6)
        self.assertEqual(plan["cash_after"], 0)
        # Le vendite di oggi pagano tutti gli acquisti: il saldo non scende sotto zero.
        self.assertEqual(plan["min_cash"], 0)
        self.assertFalse(any("liquidità scende" in w for w in plan["warnings"]))
        self.assertTrue(any("vendere per intero" in w for w in plan["warnings"]))

    def test_buying_before_selling_is_flagged(self):
        state = self.state([{"card_id": self.corp, "quantity": 10}])
        model = self.target(
            {
                "name": "Solo SWDA",
                "categories": [
                    {
                        "category_id": "equity",
                        "weight_pct": 100,
                        "instruments": [{"card_id": self.swda, "weight_pct": 100}],
                    }
                ],
            }
        )
        plan = self.plan(state["id"], model, buy_months=0, sell_months=4).json()
        # Si compra tutto subito (2.000) e si vendono 10 quote in 4 rate: 3 il primo
        # giorno, 600 euro.
        self.assertEqual(plan["min_cash"], -1400)
        self.assertEqual(plan["min_cash_date"], "2026-11-02")
        self.assertTrue(any("scende a -1.400,00 €" in w for w in plan["warnings"]))

    def test_leveraged_bond_etf_carries_its_exposure(self):
        state = self.state([{"card_id": self.swda, "quantity": 10}], cash=9000)
        model = self.target(
            {
                "name": "Con NTSG",
                "measure": "exposure",
                "leveraged": [{"card_id": self.ntsg, "weight_pct": 100}],
                "categories": [
                    {
                        "category_id": "equity",
                        "weight_pct": 80,
                        "instruments": [{"card_id": self.swda, "weight_pct": 100}],
                    },
                    {
                        "category_id": "bonds",
                        "weight_pct": 40,
                        "instruments": [{"card_id": GOVT_ID, "weight_pct": 100}],
                    },
                ],
            }
        )
        response = self.plan(state["id"], model, buy_months=0)
        self.assertEqual(response.status_code, 200, response.text)
        rows = {r["card_id"]: r for r in response.json()["rows"]}
        # Finanziamento 20%: NTSG ne porta 0,5 per euro, quindi il 40% del capitale,
        # che espone 36 di azionario e 24 di obbligazionario.
        self.assertAlmostEqual(rows[self.ntsg]["target_pct"], 40)
        self.assertEqual(rows[self.ntsg]["quantity"], 100)
        self.assertAlmostEqual(rows[self.swda]["target_pct"], 44)
        self.assertEqual(rows[self.swda]["quantity"], 34)
        self.assertAlmostEqual(rows[GOVT_ID]["target_pct"], 16)
        self.assertEqual(rows[GOVT_ID]["trade_value"], 1600)

    def test_rows_keep_their_category_or_the_card_default(self):
        self.client.patch(f"/api/cards/{self.corp}", json={"default_category": "bonds"})
        state = self.state(
            [
                {"card_id": self.swda, "quantity": 10, "category_id": "equity"},
                {"card_id": self.corp, "quantity": 5},
            ]
        )
        rows = {r["card_id"]: r for r in state["rows"]}
        self.assertEqual(rows[self.swda]["category_id"], "equity")
        self.assertIsNone(rows[self.swda]["default_category"])
        self.assertIsNone(rows[self.corp]["category_id"])
        self.assertEqual(rows[self.corp]["default_category"], "bonds")
        response = self.client.post(
            "/api/portfolio-states",
            json={
                "as_of": "2026-10-28",
                "rows": [{"card_id": self.swda, "quantity": 1, "category_id": "x"}],
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_the_free_share_goes_to_the_state_instruments_of_that_category(self):
        other = _card("IE00OTHER001", price=50.0, default_category="equity")
        loose = _card("IE00LOOSE001", price=10.0)
        state = self.state(
            [
                {"card_id": self.swda, "quantity": 10},
                {"card_id": other, "quantity": 20},
                # La riga decide sulla scheda: qui il Corp e' azionario.
                {"card_id": self.corp, "quantity": 5, "category_id": "equity"},
                {"card_id": loose, "quantity": 10},
            ],
            cash=900.0,
        )
        model = self.target(
            {
                "name": "Libero",
                "categories": [
                    {
                        "category_id": "equity",
                        "weight_pct": 100,
                        "instruments": [{"card_id": self.swda, "weight_pct": 50}],
                    }
                ],
            }
        )
        response = self.plan(state["id"], model)
        self.assertEqual(response.status_code, 200, response.text)
        plan = response.json()
        rows = {r["card_id"]: r for r in plan["rows"]}
        # 4.000 EUR: meta' allo SWDA, l'altra meta' divisa fra i due azionari
        # posseduti in proporzione al valore (1.000 e 1.000).
        self.assertAlmostEqual(rows[self.swda]["target_pct"], 50)
        self.assertAlmostEqual(rows[other]["target_pct"], 25)
        self.assertAlmostEqual(rows[self.corp]["target_pct"], 25)
        self.assertTrue(rows[other]["in_target"])
        # Senza categoria esce per intero, come prima.
        self.assertTrue(rows[loose]["full_exit"])
        self.assertIn("Fuori dall'obiettivo", " ".join(plan["warnings"]))
        self.assertNotIn("IE00OTHER001", " ".join(plan["warnings"]))

    def test_a_free_share_or_a_missing_price_refuse_the_plan(self):
        state = self.state([{"card_id": self.swda, "quantity": 10}])
        model = self.target(
            {
                "name": "Libero",
                "categories": [
                    {
                        "category_id": "equity",
                        "weight_pct": 100,
                        "instruments": [{"card_id": self.swda, "weight_pct": 50}],
                    }
                ],
            }
        )
        response = self.plan(state["id"], model)
        self.assertEqual(response.status_code, 400)
        self.assertIn("senza strumenti da comprare: Azionario (50,00%)", response.text)
        unpriced = _card("IE00NOPRICE1", price=None)
        state = self.state([{"card_id": unpriced, "quantity": 1}])
        self.assertIsNone(state["total_value"])
        response = self.plan(state["id"], model)
        self.assertEqual(response.status_code, 400)
        self.assertIn("Manca la valorizzazione", response.text)

    def model(self, values):
        response = self.client.post("/api/portfolios", json=values)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    def test_plan_toward_a_weighted_model(self):
        state = self.state(
            [
                {"card_id": self.swda, "quantity": 10},
                {"card_id": self.btp, "quantity": 2000},
            ],
            cash=1020,
        )
        model = self.model(
            {
                "name": "Modello 75/25",
                "allocation_mode": "weight",
                "positions": [
                    {"card_id": self.swda, "weight_pct": 75},
                    {"card_id": self.corp, "weight_pct": 25},
                ],
            }
        )
        response = self.client.get(
            f"/api/portfolio-states/{state['id']}/plan",
            params={
                "model_portfolio_id": model,
                "start_date": "2026-11-02",
                "buy_months": 0,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        plan = response.json()
        self.assertEqual(
            (plan["model_name"], plan["model_kind"]), ("Modello 75/25", "instruments")
        )
        rows = {r["card_id"]: r for r in plan["rows"]}
        # 1000 + 1980 + 1020 = 4000: la liquidita' si investe, il BTP esce.
        self.assertEqual(plan["total"], 4000)
        self.assertAlmostEqual(rows[self.swda]["target_pct"], 75)
        self.assertEqual(rows[self.swda]["final_quantity"], 30)
        self.assertEqual(rows[self.corp]["final_quantity"], 5)
        self.assertTrue(rows[self.btp]["full_exit"])

    def test_a_model_target_must_have_weights(self):
        state = self.state([{"card_id": self.swda, "quantity": 10}])
        url = f"/api/portfolio-states/{state['id']}/plan"
        shares = self.model(
            {"name": "A quote", "positions": [{"card_id": self.swda, "shares": 3}]}
        )
        cases = (
            ({"model_portfolio_id": shares}, 400, "definito a quote"),
            ({"model_portfolio_id": "missing"}, 404, "Modello non trovato"),
            ({}, 400, "Scegli un obiettivo"),
            (
                {"model_portfolio_id": shares, "target_model_id": "x"},
                400,
                "Scegli un obiettivo",
            ),
        )
        for params, status, text in cases:
            with self.subTest(params=params):
                response = self.client.get(url, params=params)
                self.assertEqual(response.status_code, status, response.text)
                self.assertIn(text, response.text)

    def test_a_state_is_valued_at_its_date_and_today(self):
        upsert_prices(
            "manual",
            self.swda,
            [
                {
                    "trade_date": "2026-09-01",
                    "close": 90.0,
                    "adj_close": 90.0,
                    "fetched_at": "2026-09-01T18:00:00Z",
                }
            ],
        )
        rows = [{"card_id": self.swda, "quantity": 10}]
        state = self.state(rows, cash=5, as_of="2026-09-02")
        row = state["rows"][0]
        self.assertEqual((row["market_value"], row["as_of_market_value"]), (1000, 900))
        self.assertEqual(row["as_of_price_date"], "2026-09-01")
        self.assertEqual(
            (state["total_value"], state["as_of_total_value"]), (1005, 905)
        )
        # Nessun prezzo nei dieci giorni prima: alla data non c'e' valore.
        state = self.state(rows, as_of="2026-08-01")
        self.assertIsNone(state["as_of_total_value"])
        self.assertFalse(state["as_of_complete"])
        self.assertIn(
            "Nessun prezzo nei 10 giorni prima del 01/08/2026",
            state["rows"][0]["as_of_warning"],
        )
        # Una data futura vale ai prezzi di oggi.
        state = self.state(rows, as_of="2099-01-01")
        self.assertEqual(state["as_of_total_value"], state["total_value"])

    def test_plan_toward_a_category_model(self):
        state = self.state([{"card_id": self.swda, "quantity": 10}], cash=1000)

        def categories_model(weight):
            return self.model(
                {
                    "name": f"Per categorie {weight}",
                    "construction_mode": "categories",
                    "allocation_mode": "weight",
                    "categories": [
                        {
                            "id": "equity",
                            "name": "Azionario",
                            "weight_pct": 100,
                            "parent_id": None,
                            "sort_order": 0,
                        }
                    ],
                    "positions": [
                        {
                            "card_id": self.corp,
                            "category_id": "equity",
                            "relative_weight_pct": weight,
                            "enabled": True,
                        }
                    ],
                }
            )

        url = f"/api/portfolio-states/{state['id']}/plan"
        plan = self.client.get(
            url, params={"model_portfolio_id": categories_model(100), "buy_months": 0}
        ).json()
        rows = {r["card_id"]: r for r in plan["rows"]}
        self.assertEqual(rows[self.corp]["final_quantity"], 10)
        self.assertTrue(rows[self.swda]["full_exit"])
        response = self.client.get(
            url, params={"model_portfolio_id": categories_model(0)}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("incompleto", response.text)


class EquivalentGroupPlanTests(PortfolioStatesTests):
    """Nel Piano un gruppo di equivalenti si pesa come una posizione sola."""

    def setUp(self):
        super().setUp()
        self.xd = _card("IE00BJ0KDQ92", price=100.0)
        response = self.client.post(
            "/api/equivalent-groups",
            json={"name": "MSCI World", "card_ids": [self.swda, self.xd]},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.group = response.json()["id"]

    def held(self):
        return self.state(
            [
                {"card_id": self.swda, "quantity": 10, "category_id": "equity"},
                {"card_id": self.xd, "quantity": 5, "category_id": "equity"},
            ],
            cash=500,
        )["id"]

    def equity(self, weight):
        categories = [
            {
                "category_id": "equity",
                "weight_pct": weight,
                "instruments": [{"card_id": self.group, "weight_pct": 100}],
            }
        ]
        if weight < 100:
            categories.append(
                {
                    "category_id": "bonds",
                    "weight_pct": 100 - weight,
                    "instruments": [{"card_id": self.corp, "weight_pct": 100}],
                }
            )
        return self.target({"name": f"Azionario {weight}", "categories": categories})

    def rows(self, plan):
        return {r["card_id"]: r for r in plan["rows"]}

    def test_a_group_buy_goes_to_the_most_held_or_the_chosen_member(self):
        model, held = self.equity(100), self.held()
        plan = self.plan(held, model, buy_months=0).json()
        rows = self.rows(plan)
        self.assertEqual(rows[self.swda]["delta_value"], 500)
        self.assertEqual(rows[self.xd]["delta_value"], 0)
        self.assertEqual(rows[self.swda]["group_id"], self.group)
        self.assertEqual(
            plan["groups"][0] | {"card_ids": None},
            {
                "id": self.group,
                "name": "MSCI World",
                "card_ids": None,
                "card_names": ["IE00B4L5Y983", "IE00BJ0KDQ92"],
                "side": "buy",
                "buy_card_id": self.swda,
                "sell_card_id": None,
            },
        )
        chosen = self.plan(held, model, buy_months=0, buy_with=[self.xd]).json()
        self.assertEqual(self.rows(chosen)[self.xd]["delta_value"], 500)
        self.assertEqual(self.rows(chosen)[self.swda]["delta_value"], 0)

    def test_a_group_sale_is_proportional_unless_a_member_is_chosen(self):
        model, held = self.equity(50), self.held()
        rows = self.rows(self.plan(held, model, buy_months=0).json())
        self.assertAlmostEqual(rows[self.swda]["target_value"], 1000 * 2 / 3, 1)
        self.assertAlmostEqual(rows[self.xd]["target_value"], 500 * 2 / 3, 1)
        chosen = self.rows(
            self.plan(held, model, buy_months=0, sell_with=[self.xd]).json()
        )
        self.assertTrue(chosen[self.xd]["full_exit"])
        self.assertEqual(chosen[self.swda]["delta_value"], 0)

    def test_rows_of_one_group_in_different_categories_are_refused(self):
        state = self.state(
            [
                {"card_id": self.swda, "quantity": 10, "category_id": "equity"},
                {"card_id": self.xd, "quantity": 5, "category_id": "tactical"},
            ]
        )
        model = self.target(
            {
                "name": "Solo obbligazioni",
                "categories": [
                    {"category_id": "equity", "weight_pct": 50},
                    {
                        "category_id": "bonds",
                        "weight_pct": 50,
                        "instruments": [{"card_id": self.corp, "weight_pct": 100}],
                    },
                ],
            }
        )
        response = self.plan(state["id"], model)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("categorie diverse", response.text)
