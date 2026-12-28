from _api_support import ApiTestCase
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.schemas.portfolio_organization import PortfolioOrganization
from app.schemas.target_models import GOVT_ID, TargetModel
from app.services.errors import ServiceError
from app.services.target_comparison import build_comparison
from app.services.target_weights import card_weights


def _card(identifier: str, instrument_type: str, issuer_type: str | None = None):
    return insert_instrument_card(
        {
            "primary_identifier": identifier,
            "primary_identifier_type": "isin",
            "instrument_type": instrument_type,
            "isin": identifier,
            "name": identifier,
            "currency": "EUR",
            "issuer_type": issuer_type,
            "morningstar_item_range": 0,
            "status": "active",
        }
    )["id"]


class GovernmentPlaceholderTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.equity = _card("IE00B4L5Y983", "etf")
        self.btp = _card("IT0005083057", "bond", "government")
        self.eib = _card("XS0000000001", "bond", "supranational")
        self.corporate = _card("XS0000000002", "bond", "corporate")
        self.values = {
            "name": "Con titoli di stato",
            "categories": [
                {
                    "category_id": "equity",
                    "weight_pct": 40,
                    "instruments": [{"card_id": self.equity, "weight_pct": 100}],
                },
                {
                    "category_id": "bonds",
                    "weight_pct": 60,
                    "instruments": [{"card_id": GOVT_ID, "weight_pct": 100}],
                },
            ],
        }

    def model(self) -> TargetModel:
        response = self.client.post("/api/target-models", json=self.values)
        self.assertEqual(response.status_code, 200, response.text)
        return TargetModel(**response.json())

    @staticmethod
    def position(card_id, value):
        return {"card_id": card_id, "card_name": card_id, "market_value": value}

    @staticmethod
    def organization(**assignments):
        return PortfolioOrganization(portfolio_id="p", assignments=assignments)

    def test_placeholder_is_saved_without_a_catalog_card(self):
        model = self.model()
        self.assertEqual(model.instrument_names[GOVT_ID], "Titoli di stato")
        with get_connection() as connection:
            cards = {
                row["card_id"]
                for row in connection.execute("SELECT card_id FROM target_model_cards")
            }
        self.assertEqual(cards, {self.equity})

    def test_placeholder_only_in_bonds_and_never_leveraged(self):
        misplaced = {
            **self.values,
            "categories": [
                {
                    "category_id": "equity",
                    "weight_pct": 100,
                    "instruments": [{"card_id": GOVT_ID, "weight_pct": 100}],
                }
            ],
        }
        response = self.client.post("/api/target-models", json=misplaced)
        self.assertEqual(response.status_code, 422)
        self.assertIn("Obbligazionario", response.text)
        leveraged = {
            **self.values,
            "measure": "exposure",
            "leveraged": [{"card_id": GOVT_ID, "weight_pct": 100}],
        }
        response = self.client.post("/api/target-models", json=leveraged)
        self.assertEqual(response.status_code, 422)

    def test_weights_split_among_government_bonds_held(self):
        positions = [
            self.position(self.equity, 400),
            self.position(self.btp, 300),
            self.position(self.eib, 100),
        ]
        weights = card_weights(
            positions, self.organization(**{self.equity: "equity"}), self.model()
        ).weights
        self.assertAlmostEqual(weights[self.equity], 40)
        self.assertAlmostEqual(weights[self.btp], 45)
        self.assertAlmostEqual(weights[self.eib], 15)
        self.assertNotIn(GOVT_ID, weights)

    def test_weights_kept_on_the_placeholder_when_not_expanded(self):
        weights = card_weights(
            [self.position(self.equity, 400)],
            self.organization(**{self.equity: "equity"}),
            self.model(),
            expand_government=False,
        ).weights
        self.assertEqual(weights, {self.equity: 40, GOVT_ID: 60})

    def test_no_government_bond_held_means_no_advice(self):
        positions = [
            self.position(self.equity, 400),
            self.position(self.corporate, 100),
        ]
        organization = self.organization(
            **{self.equity: "equity", self.corporate: "bonds"}
        )
        with self.assertRaisesRegex(ServiceError, "titoli di stato"):
            card_weights(positions, organization, self.model())

    def test_comparison_shows_one_row_for_the_bonds_it_pools(self):
        positions = [
            self.position(self.equity, 400),
            self.position(self.btp, 300),
            self.position(self.eib, 300),
        ]
        comparison = build_comparison(
            "p", positions, self.organization(**{self.equity: "equity"}), self.model()
        )
        rows = {row.id: row for row in comparison.rows}
        self.assertNotIn(self.btp, rows)
        self.assertEqual(rows[GOVT_ID].label, "Titoli di stato")
        self.assertEqual(rows[GOVT_ID].market_value, 600)
        self.assertEqual(rows[GOVT_ID].status, "no_band")
        self.assertEqual(rows["bonds"].market_value, 600)
        self.assertFalse(
            any("da classificare" in w.lower() for w in comparison.warnings)
        )

    def test_a_bond_placed_in_another_category_stays_out_of_the_pool(self):
        positions = [self.position(self.equity, 400), self.position(self.btp, 600)]
        comparison = build_comparison(
            "p",
            positions,
            self.organization(**{self.equity: "equity", self.btp: "cash"}),
            self.model(),
        )
        rows = {row.id: row for row in comparison.rows}
        self.assertEqual(rows[self.btp].category_id, "cash")
        self.assertEqual(rows[GOVT_ID].market_value, 0)

    def test_free_share_elsewhere_does_not_redirect_the_government_weight(self):
        # Una quota libera nell'Azionario si divide fra gli ETF posseduti e non
        # elencati: i titoli di stato restano dei titoli di stato.
        other = _card("IE00BK5BQT80", "etf")
        self.values["categories"][0]["instruments"][0]["weight_pct"] = 50
        positions = [
            self.position(self.equity, 200),
            self.position(other, 200),
            self.position(self.btp, 600),
        ]
        weights = card_weights(
            positions,
            self.organization(**{self.equity: "equity", other: "equity"}),
            self.model(),
        ).weights
        self.assertAlmostEqual(weights[self.equity], 20)
        self.assertAlmostEqual(weights[other], 20)
        self.assertAlmostEqual(weights[self.btp], 60)
