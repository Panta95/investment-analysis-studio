"""Un obiettivo che parte dalle posizioni di oggi di un portafoglio reale."""

from _api_support import ApiTestCase
from app.schemas.equivalents import EquivalentRef
from app.schemas.portfolio_organization import PortfolioOrganization
from app.schemas.target_models import TargetModelValues
from app.services.target_proposal import propose_categories, tenths


def _organization(assignments, equivalents=()):
    return PortfolioOrganization(
        portfolio_id="p", assignments=assignments, equivalents=list(equivalents)
    )


class TargetProposalTests(ApiTestCase):
    def test_tenths_sum_exactly_to_one_hundred(self):
        self.assertEqual(tenths([1, 1, 1]), [33.4, 33.3, 33.3])
        self.assertEqual(tenths([]), [])
        self.assertEqual(tenths([0.0, 0.0]), [0.0, 0.0])
        shares = tenths([724.4, 162.1, 59.3, 54.2])
        self.assertAlmostEqual(sum(shares), 100, places=9)

    def test_categories_items_groups_cash_and_exclusions(self):
        positions = [
            {"card_id": "swda", "card_name": "SWDA", "market_value": 6000},
            {"card_id": "iwda", "card_name": "IWDA", "market_value": 1000},
            {"card_id": "vwce", "card_name": "VWCE", "market_value": 3000},
            {"card_id": "iega", "card_name": "IEGA", "market_value": 2000},
            {
                "card_id": "liquidita",
                "card_name": "Liquidità del conto · Directa",
                "market_value": 500,
            },
            {"card_id": "nuovo", "card_name": "Senza prezzo", "market_value": None},
            {"card_id": "strano", "card_name": "Da classificare", "market_value": 100},
            {"card_id": "venduto", "card_name": "Chiuso", "market_value": 0},
        ]
        group = EquivalentRef(
            id="eq:world", name="MSCI World", card_ids=["swda", "iwda"]
        )
        organization = _organization(
            {
                "eq:world": "equity",
                "swda": "equity",
                "iwda": "equity",
                "vwce": "equity",
                "iega": "bonds",
                "liquidita": "cash",
                "nuovo": "equity",
            },
            [group],
        )
        categories, value, names, excluded = propose_categories(positions, organization)
        self.assertEqual(value, 12500)
        by_id = {c.category_id: c for c in categories}
        # Tutte le categorie, nell'ordine del catalogo: le assenti a zero.
        self.assertEqual(
            list(by_id),
            [
                "equity",
                "bonds",
                "balanced",
                "certificates",
                "diversifiers",
                "commodities",
                "tactical",
                "cash",
            ],
        )
        self.assertEqual(by_id["equity"].weight_pct, 80)
        self.assertEqual(by_id["bonds"].weight_pct, 16)
        self.assertEqual(by_id["cash"].weight_pct, 4)
        # Il gruppo e' una voce sola, prima perche' vale di piu'.
        self.assertEqual(
            [(i.card_id, i.weight_pct) for i in by_id["equity"].instruments],
            [("eq:world", 70), ("vwce", 30)],
        )
        self.assertEqual([i.card_id for i in by_id["cash"].instruments], ["liquidita"])
        self.assertTrue(
            all(i.tolerance_pp is None for c in categories for i in c.instruments)
        )
        self.assertEqual(names["eq:world"], "MSCI World")
        self.assertEqual(
            [(e.label, e.reason) for e in excluded],
            [("Senza prezzo", "unvalued"), ("Da classificare", "unclassified")],
        )
        # La proposta si salva cosi' com'e'.
        TargetModelValues(name="Dalle posizioni", categories=categories)

    def test_http_needs_a_real_portfolio_with_values(self):
        self.setup_and_login()
        real = self.client.post(
            "/api/portfolios", json={"name": "Vuoto", "kind": "real"}
        ).json()["id"]
        response = self.client.get(f"/api/portfolios/{real}/target-proposal")
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("Vuoto non ha posizioni valorizzate", response.text)
        model = self.client.post(
            "/api/portfolios",
            json={
                "name": "Modello",
                "kind": "portfolio",
                "allocation_mode": "weight",
                "positions": [],
            },
        ).json()["id"]
        response = self.client.get(f"/api/portfolios/{model}/target-proposal")
        self.assertEqual(response.status_code, 400, response.text)
