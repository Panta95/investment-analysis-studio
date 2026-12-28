"""Confini HTTP dei portafogli reali: operazioni e movimenti derivati."""

from __future__ import annotations

from _api_support import ApiTestCase
from _data_support import etf_card


class PortfolioTransactionApiTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.setup_and_login()

        self.account_id, self.portfolio_id = self.create_real_portfolio(
            "Conto investimenti"
        )

        # La scheda strumento si crea via db: il flusso API di creazione passa
        # dalla ricerca Morningstar, fuori scope per un test offline.
        self.card_id = etf_card("IE00B4L5Y983", "iShares Core MSCI World")

    def _movements_total(self) -> int:
        response = self.client.get(f"/api/accounts/{self.account_id}/movements")
        return int(response.json()["total"])

    def test_transaction_lifecycle_with_derived_movement(self) -> None:
        # Acquisto: crea l'operazione e il movimento derivato sul conto.
        response = self.client.post(
            f"/api/portfolios/{self.portfolio_id}/transactions",
            json={
                "card_id": self.card_id,
                "type": "buy",
                "trade_date": "2026-01-05",
                "quantity": 10,
                "price": 100,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        transaction_id = str(response.json()["id"])
        self.assertEqual(self._movements_total(), 1)

        account = self.client.get(f"/api/accounts/{self.account_id}").json()
        self.assertEqual(account["balance"], 9000)

        # Modifica: il movimento derivato segue l'operazione.
        response = self.client.patch(
            f"/api/portfolios/{self.portfolio_id}/transactions/{transaction_id}",
            json={"quantity": 5, "price": 100},
        )
        self.assertEqual(response.status_code, 200, response.text)
        account = self.client.get(f"/api/accounts/{self.account_id}").json()
        self.assertEqual(account["balance"], 9500)
        self.assertEqual(self._movements_total(), 1)

        # Cancellazione: sparisce l'operazione e anche il movimento derivato.
        response = self.client.delete(
            f"/api/portfolios/{self.portfolio_id}/transactions/{transaction_id}"
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self._movements_total(), 0)
        listed = self.client.get(
            f"/api/portfolios/{self.portfolio_id}/transactions"
        ).json()
        self.assertEqual(listed["total"], 0)

    def test_a_position_can_be_switched_off_and_back_on(self) -> None:
        response = self.client.post(
            "/api/portfolios",
            json={
                "name": "Modello",
                "kind": "benchmark",
                "positions": [{"card_id": self.card_id, "weight_pct": 100}],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        model_id = str(response.json()["id"])
        # Chi non manda il campo salva posizioni accese.
        self.assertTrue(response.json()["positions"][0]["enabled"])
        self.assertEqual(response.json()["enabled_position_count"], 1)

        response = self.client.patch(
            f"/api/portfolios/{model_id}",
            json={
                "positions": [
                    {"card_id": self.card_id, "weight_pct": 100, "enabled": False}
                ]
            },
        )
        self.assertEqual(response.status_code, 200, response.text)

        # Lo spegnimento sopravvive alla rilettura: e' salvato, non un filtro.
        reloaded = self.client.get(f"/api/portfolios/{model_id}").json()
        self.assertFalse(reloaded["positions"][0]["enabled"])
        self.assertEqual(reloaded["position_count"], 1)
        self.assertEqual(reloaded["enabled_position_count"], 0)

        response = self.client.patch(
            f"/api/portfolios/{model_id}",
            json={
                "positions": [
                    {"card_id": self.card_id, "weight_pct": 100, "enabled": True}
                ]
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["enabled_position_count"], 1)

    def test_other_users_portfolio_is_404(self) -> None:
        # Un secondo utente non deve nemmeno sapere che il portafoglio esiste.
        self.switch_to_new_user()

        response = self.client.get(f"/api/portfolios/{self.portfolio_id}/transactions")
        self.assertEqual(response.status_code, 404)
