from _api_support import ApiTestCase
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.db.users import insert_user
from app.services.auth import hash_password


class SharedCardPermissionsTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.card_id = insert_instrument_card(
            {
                "primary_identifier": "IE00B4L5Y983",
                "primary_identifier_type": "isin",
                "instrument_type": "etf",
                "isin": "IE00B4L5Y983",
                "name": "Shared ETF",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
                "notes": "Nota condivisa amministratore",
            }
        )["id"]
        account = self.client.post(
            "/api/accounts", json={"name": "Privato admin"}
        ).json()
        self.admin_account_id = account["id"]
        insert_user(
            username="reader",
            password_hash=hash_password("password-sicura"),
            role="member",
            can_delete=True,
        )

    def login_reader(self):
        self.client.cookies.clear()
        response = self.client.post(
            "/api/auth/login",
            json={"username": "reader", "password": "password-sicura"},
        )
        self.assertEqual(response.status_code, 200)

    def test_reader_sees_shared_card_but_not_another_users_accounts(self):
        self.login_reader()
        response = self.client.get(f"/api/cards/{self.card_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["notes"], "Nota condivisa amministratore")
        self.assertEqual(
            self.client.get(f"/api/accounts/{self.admin_account_id}").status_code, 404
        )
        self.assertEqual(self.client.get("/api/accounts").json()["total"], 0)
        created = self.client.post("/api/accounts", json={"name": "Conto personale"})
        self.assertEqual(created.status_code, 200)

    def test_delete_permission_does_not_grant_shared_data_write_permission(self):
        self.login_reader()
        mutations = [
            ("post", "/cards", {}),
            (
                "patch",
                f"/cards/{self.card_id}",
                {"name": "Modified", "notes": "override"},
            ),
            ("delete", f"/cards/{self.card_id}", None),
            ("post", f"/cards/{self.card_id}/metadata/refresh", {}),
            ("post", f"/cards/{self.card_id}/prices/manual", {}),
            ("post", f"/cards/{self.card_id}/prices/exclusions", {}),
            (
                "delete",
                f"/cards/{self.card_id}/prices/exclusions/yahoo/2026-01-01",
                None,
            ),
            ("post", f"/cards/{self.card_id}/holdings/refresh", {}),
            ("post", f"/cards/{self.card_id}/holdings/snapshots/any/select", {}),
            ("post", "/morningstar/session/refresh", {}),
        ]
        for method, path, payload in mutations:
            with self.subTest(path=path):
                response = self.client.request(method, "/api" + path, json=payload)
                self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(
            self.client.get(f"/api/cards/{self.card_id}").json()["name"], "Shared ETF"
        )

    def test_admin_edit_is_shared_and_execution_reclassification_is_409(self):
        response = self.client.patch(
            f"/api/cards/{self.card_id}", json={"name": "Updated by admin"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        admin_id = self.client.get("/api/auth/me").json()["id"]
        with get_connection() as connection:
            audit = connection.execute("SELECT * FROM card_change_log").fetchall()
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["actor_id"], admin_id)
        self.assertIn("Shared ETF", audit[0]["before_json"])
        self.assertIn("Updated by admin", audit[0]["after_json"])
        portfolio = self.client.post(
            "/api/portfolios",
            json={"name": "Real", "kind": "real", "account_id": self.admin_account_id},
        ).json()
        response = self.client.post(
            f"/api/portfolios/{portfolio['id']}/transactions",
            json={
                "card_id": self.card_id,
                "type": "buy",
                "trade_date": "2026-01-05",
                "quantity": 10,
                "price": 100,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        response = self.client.patch(
            f"/api/cards/{self.card_id}", json={"instrument_type": "bond"}
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "card_has_transactions")
        with get_connection() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM card_change_log").fetchone()[
                    0
                ],
                1,
            )
        self.login_reader()
        self.assertEqual(
            self.client.get(f"/api/cards/{self.card_id}").json()["name"],
            "Updated by admin",
        )

    def test_personal_notes_are_separate_even_from_the_admin(self):
        path = f"/api/cards/{self.card_id}/private-note"
        response = self.client.put(path, json={"note": "Nota privata admin"})
        self.assertEqual(response.status_code, 200, response.text)
        self.login_reader()
        self.assertEqual(self.client.get(path).json()["note"], "")
        self.assertEqual(
            self.client.put(path, json={"note": "Nota privata reader"}).status_code, 200
        )
        self.assertEqual(self.client.get(path).json()["note"], "Nota privata reader")
        self.client.cookies.clear()
        self.client.post(
            "/api/auth/login",
            json={"username": "tester", "password": "password-sicura"},
        )
        self.assertEqual(self.client.get(path).json()["note"], "Nota privata admin")
        self.assertEqual(
            self.client.get(f"/api/cards/{self.card_id}").json()["notes"],
            "Nota condivisa amministratore",
        )
        self.client.put(path, json={"note": ""})
        self.assertEqual(self.client.get(path).json()["note"], "")
        self.login_reader()
        self.assertEqual(self.client.get(path).json()["note"], "Nota privata reader")
