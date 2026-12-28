"""Il throttle del login vede anche l'ORIGINE, non solo lo username.

Prima il blocco era per solo username: chi conosceva "tester" poteva tenerne
fuori il titolare con 5 tentativi ogni 15 minuti, da qualunque punto della
rete. Ora la coppia username+origine isola i budget (l'attaccante esaurisce il
suo, il titolare entra col suo), e un tetto per sola origine ferma chi spruzza
tentativi su molti username. X-Forwarded-For conta solo se il peer TCP e' un
proxy dichiarato fidato: l'header lo scrive chiunque.
"""

from __future__ import annotations

import unittest

import _temp
from _api_support import ApiTestCase

_ATTACKER = "192.0.2.66"
_OWNER = "198.51.100.10"


class LoginOriginThrottleTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.setup_and_login()
        self.client.post("/api/auth/logout")
        # Il peer del TestClient e' sempre "testclient": dichiararlo proxy
        # fidato permette di impersonare origini diverse via X-Forwarded-For.
        self.enterContext(_temp.overridden_settings(trusted_proxies=("testclient",)))

    def _attempt(self, username: str, password: str, origin: str) -> int:
        response = self.client.post(
            "/api/auth/login",
            json={"username": username, "password": password},
            headers={"X-Forwarded-For": origin},
        )
        return response.status_code

    def test_attacker_ip_does_not_lock_out_the_owner(self) -> None:
        for _ in range(5):
            self.assertEqual(self._attempt("tester", "sbagliata", _ATTACKER), 401)
        # L'attaccante ha esaurito il SUO budget sulla coppia...
        self.assertEqual(self._attempt("tester", "password-sicura", _ATTACKER), 429)
        # ...ma il titolare, dalla sua origine, entra: prima era chiuso fuori.
        self.assertEqual(self._attempt("tester", "password-sicura", _OWNER), 200)

    def test_forwarded_header_is_ignored_without_trusted_proxy(self) -> None:
        self.enterContext(_temp.overridden_settings(trusted_proxies=()))
        # Origini "diverse" solo sulla carta: senza proxy fidato l'header non
        # conta, il peer e' sempre lo stesso, e la coppia si esaurisce.
        for index in range(5):
            self.assertEqual(
                self._attempt("tester", "sbagliata", f"192.0.2.{index}"), 401
            )
        self.assertEqual(self._attempt("tester", "password-sicura", "192.0.2.99"), 429)

    def test_one_origin_cannot_spray_many_usernames(self) -> None:
        # 15 username diversi, un fallimento ciascuno: nessuna coppia supera il
        # suo budget, ma l'origine si'. Senza il tetto per origine questo
        # attacco sarebbe invisibile: ogni username nuovo azzererebbe il conto.
        for index in range(15):
            self.assertEqual(
                self._attempt(f"utente-{index}", "sbagliata", _ATTACKER), 401
            )
        self.assertEqual(self._attempt("tester", "password-sicura", _ATTACKER), 429)
        # Un'altra origine non e' toccata dal tetto di quella.
        self.assertEqual(self._attempt("tester", "password-sicura", _OWNER), 200)


if __name__ == "__main__":
    unittest.main()
