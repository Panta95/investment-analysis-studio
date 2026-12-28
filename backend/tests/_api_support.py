"""Base comune dei test HTTP (tests/test_api_*.py).

Il nome non inizia con 'test': unittest discover non lo raccoglie. Ogni caso
usa un database temporaneo isolato (stesso pattern dei test di servizio) e un
TestClient FastAPI che attraversa router, dependency, middleware e
serializzazione: sono i confini che i test di servizio non toccano.

TestClient(app) e' usato senza 'with': il lifespan (init_db + preload_mstarpy)
non gira, quindi init_db e' chiamato esplicitamente e mstarpy non viene
caricato. Il client conserva i cookie fra le richieste, come un browser.
"""

from __future__ import annotations

import unittest
from uuid import uuid4

from fastapi.testclient import TestClient

import _temp
from app.api.deps import auth_service
from app.main import app


class ApiTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.test_dir = _temp.isolate(self, "api")
        # Il throttle del login vive nel singleton auth_service del processo:
        # i fallimenti provocati da un test (es. quello del 429) bloccherebbero
        # lo stesso username nei casi successivi, che usano un DB nuovo. Vale
        # doppio per il contatore per origine: il TestClient ha sempre lo
        # stesso peer, e senza reset i 429 arriverebbero a grappolo.
        auth_service._throttle._failures.clear()
        auth_service._ip_throttle._failures.clear()
        # raise_server_exceptions=False: un errore non gestito deve diventare
        # una risposta 500, come in produzione, non far esplodere il test.
        self.client = TestClient(app, raise_server_exceptions=False)

    def tearDown(self) -> None:
        self.client.close()

    def setup_and_login(
        self, username: str = "tester", password: str = "password-sicura"
    ) -> None:
        """Setup iniziale dell'utente principale: setta anche il cookie di sessione."""
        response = self.client.post(
            "/api/auth/setup", json={"username": username, "password": password}
        )
        assert response.status_code == 200, response.text

    def switch_to_new_user(
        self, username: str = "ospite", password: str = "password-ospite", **fields
    ) -> None:
        """Crea un secondo utente e rientra con lui: le sue richieste vedono solo i suoi dati."""
        response = self.client.post(
            "/api/users", json={"username": username, "password": password, **fields}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.client.post("/api/auth/logout")
        response = self.client.post(
            "/api/auth/login", json={"username": username, "password": password}
        )
        self.assertEqual(response.status_code, 200, response.text)

    def post(self, path: str, data):
        """POST JSON su /api: si aspetta 200 e restituisce il corpo."""
        response = self.client.post("/api" + path, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def get(self, path: str, **params):
        """GET su /api: si aspetta 200 e restituisce il corpo."""
        response = self.client.get("/api" + path, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def create_real_portfolio(
        self, account_name: str = "Conto", opening_balance: float = 10000
    ) -> tuple[str, str]:
        """Un conto con il suo portafoglio reale «Reale»: (id del conto, id del portafoglio)."""
        account = self.post(
            "/accounts", {"name": account_name, "opening_balance": opening_balance}
        )
        portfolio = self.post(
            "/portfolios",
            {"name": "Reale", "kind": "real", "account_id": account["id"]},
        )
        return str(account["id"]), str(portfolio["id"])

    def refresh_card_prices(self, card_id: str):
        """Il pulsante "Aggiorna prezzi" della scheda, forzato: la fonte la sceglie la scheda."""
        return self.client.post(f"/api/cards/{card_id}/prices/refresh?force=true")


class HistoryApi:
    """Cronologia via HTTP, per un ApiTestCase: va prima di lui nelle basi."""

    def state(self):
        return self.get("/history")

    def headers(self, key: str | None = None) -> dict[str, str]:
        """Le intestazioni di una modifica registrata: chiave nuova e revisione attuale."""
        return {
            "Idempotency-Key": key or str(uuid4()),
            "X-History-Revision": str(self.state()["revision"]),
        }

    def command(self, direction: str, **overrides):
        """Annulla o ripete l'ultima azione; `overrides` cambia il corpo della richiesta."""
        state = self.state()
        payload = {
            "expected_revision": state["revision"],
            "action_id": state[f"{direction}_action"]["id"],
            **overrides,
        }
        return self.client.post(
            f"/api/history/{direction}",
            json=payload,
            headers={"Idempotency-Key": str(uuid4())},
        )

    def run_command(self, direction: str):
        response = self.command(direction)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def assert_conflict(self, response, code: str) -> None:
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], code)
