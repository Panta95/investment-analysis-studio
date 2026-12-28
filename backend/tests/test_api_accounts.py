"""Confini HTTP di conti, movimenti e giroconti."""

from __future__ import annotations

from unittest import mock

import app.services.accounts as accounts_service_module
from _api_support import ApiTestCase


class AccountApiTests(ApiTestCase):
    def _create_account(self, name: str, opening: float = 0) -> str:
        response = self.client.post(
            "/api/accounts", json={"name": name, "opening_balance": opening}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return str(response.json()["id"])

    def test_account_and_movement_crud(self) -> None:
        self.setup_and_login()
        account_id = self._create_account("Conto principale", opening=1000)

        listed = self.client.get("/api/accounts").json()
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["results"][0]["balance"], 1000)

        response = self.client.post(
            f"/api/accounts/{account_id}/movements",
            json={
                "movement_date": "2026-03-01",
                "amount": -50,
                "category": "altre spese",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)

        account = self.client.get(f"/api/accounts/{account_id}").json()
        self.assertEqual(account["balance"], 950)

        movements = self.client.get(f"/api/accounts/{account_id}/movements").json()
        self.assertEqual(movements["total"], 1)

    def test_transfer_via_http(self) -> None:
        self.setup_and_login()
        source_id = self._create_account("Conto A", opening=500)
        target_id = self._create_account("Conto B")

        response = self.client.post(
            "/api/accounts/transfers",
            json={
                "from_account_id": source_id,
                "to_account_id": target_id,
                "movement_date": "2026-03-01",
                "amount": 200,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["movements"]), 2)

        self.assertEqual(
            self.client.get(f"/api/accounts/{source_id}").json()["balance"], 300
        )
        self.assertEqual(
            self.client.get(f"/api/accounts/{target_id}").json()["balance"], 200
        )
        transfers = self.client.get(
            f"/api/accounts/{source_id}/movements", params={"origin": "transfer"}
        ).json()
        self.assertEqual(transfers["results"][0]["transfer_account_name"], "Conto B")
        self.assertEqual(
            self.client.get(
                f"/api/accounts/{source_id}/movements", params={"origin": "altro"}
            ).status_code,
            422,
        )
        history = self.client.get(
            f"/api/accounts/{target_id}/balance-history",
            params={"date_from": "2026-01-01"},
        ).json()
        self.assertEqual(
            history["points"],
            [
                {"date": "2026-01-01", "balance": 0},
                {"date": "2026-03-01", "balance": 200},
            ],
        )

    def test_transfer_atomicity_over_http(self) -> None:
        """Un guasto sulla seconda gamba: 500 in risposta e saldi intatti."""
        self.setup_and_login()
        source_id = self._create_account("Conto A", opening=500)
        target_id = self._create_account("Conto B")

        real_insert = accounts_service_module.insert_movement
        calls = {"count": 0}

        def failing_second_insert(account_id: str, data: dict):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("guasto simulato sulla seconda scrittura")
            return real_insert(account_id, data)

        with mock.patch.object(
            accounts_service_module, "insert_movement", failing_second_insert
        ):
            response = self.client.post(
                "/api/accounts/transfers",
                json={
                    "from_account_id": source_id,
                    "to_account_id": target_id,
                    "movement_date": "2026-03-01",
                    "amount": 200,
                },
            )
        self.assertEqual(response.status_code, 500)

        # Rollback completo, visibile dal confine HTTP.
        self.assertEqual(
            self.client.get(f"/api/accounts/{source_id}").json()["balance"], 500
        )
        self.assertEqual(
            self.client.get(f"/api/accounts/{target_id}").json()["balance"], 0
        )
        movements = self.client.get(f"/api/accounts/{source_id}/movements").json()
        self.assertEqual(movements["total"], 0)

    def test_nan_amount_is_422_and_nothing_is_written(self) -> None:
        self.setup_and_login()
        account_id = self._create_account("Conto", opening=100)
        # JSON grezzo: json.dumps rifiuterebbe NaN, ma un client ostile no.
        response = self.client.post(
            f"/api/accounts/{account_id}/movements",
            content=b'{"movement_date": "2026-03-01", "amount": NaN}',
            headers={"content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 422)
        movements = self.client.get(f"/api/accounts/{account_id}/movements").json()
        self.assertEqual(movements["total"], 0)

    def test_infinity_opening_balance_is_422(self) -> None:
        self.setup_and_login()
        response = self.client.post(
            "/api/accounts",
            content=b'{"name": "Conto", "opening_balance": Infinity}',
            headers={"content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get("/api/accounts").json()["total"], 0)
