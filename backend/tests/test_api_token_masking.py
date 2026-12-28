"""Mascheratura degli identificativi per l'assistente (giro A2).

Con un token che la chiede (il default), le risposte sotto /api/crypto
arrivano con indirizzi, xpub, hash, riferimenti di origine e IP accorciati;
le note restano leggibili. Fuori dalle Cripto e nel browser niente cambia.
Le scritture non perdono dati: un valore accorciato rimandato com'era lascia
quello salvato, e un export mascherato non si reimporta.
"""

from __future__ import annotations

import json
import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.services import identifier_masking as masking
from test_crypto import _yahoo
from test_crypto_registry import RegistryCase, _at, _days, sample_file

ADDRESS = "0x9f3c4a71b2e8d05f6a1c7b3e92d4f60a8e1b7f3a"
TX_HASH = "0x5c504ed432cb51138bcf09aa5e8a410dd4a1e204ef84bfed1be16dfba1b22060"
SOLANA = "US517G5965aydkZ46HS38QLi7UQiSojurfbQfKCELFx"
NOTE = f"Rimborso da Marco, arrivato su {ADDRESS}"
SECRETS = (ADDRESS, TX_HASH, SOLANA)

#: Le letture delle Cripto senza parametri nel percorso.
CRYPTO_READS = (
    "/api/crypto/overview",
    "/api/crypto/history",
    "/api/crypto/venues",
    "/api/crypto/checks",
    "/api/crypto/operations",
    "/api/crypto/operations/options",
    "/api/crypto/imports",
    "/api/crypto/export",
    "/api/crypto/export?kind=report",
    "/api/crypto/reconcile",
    "/api/crypto/tax",
)


def _unmasked(value, key: str = "") -> list[tuple[str, str]]:
    """Le stringhe con la forma di un identificativo non accorciato.

    I campi dichiarati innocui (contratti dei token, id) non contano: un campo
    nuovo che porta un identificativo fa fallire il test finche' non lo si
    maschera o lo si dichiara.
    """
    found: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for name, item in value.items():
            if not masking._safe(name):
                found.extend(_unmasked(item, name))
    elif isinstance(value, list):
        for item in value:
            found.extend(_unmasked(item, key))
    elif isinstance(value, str) and masking.mask_text(value) != value:
        found.append((key, value))
    return found


class MaskingCase(RegistryCase):
    def setUp(self) -> None:
        super().setUp()
        _yahoo("BTC-USD", dict.fromkeys(_days(10), 100.0))
        registry = sample_file()
        registry["operations"][0]["source_ref"] = TX_HASH
        registry["operations"][0]["note"] = NOTE
        self.import_all(registry)
        self.post(
            "/crypto/venues",
            {
                "name": "Metamask",
                "kind": "wallet",
                "family": "evm",
                "note": f"principale, {ADDRESS}",
                "addresses": [{"value": ADDRESS, "networks": ["ethereum"]}],
            },
        )
        self.post(
            "/crypto/venues",
            {
                "name": "Phantom",
                "kind": "wallet",
                "family": "solana",
                "addresses": [{"value": SOLANA}],
            },
        )
        self.bot = TestClient(app, raise_server_exceptions=False)
        self.addCleanup(self.bot.close)

    def token(self, **fields) -> str:
        payload = {"name": "Claude", "areas": {"cripto": "write", "patrimonio": "read"}}
        created = self.post("/auth/tokens", {**payload, **fields})
        response = self.client.put(
            f"/api/auth/tokens/{created['item']['id']}/access", json={"open_for": "1h"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return created["token"]

    def as_token(self, token: str, method: str, path: str, **kwargs):
        response = self.bot.request(
            method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs
        )
        self.assertLess(response.status_code, 300, f"{path}: {response.text}")
        return response


class MaskedResponsesTests(MaskingCase):
    def test_no_identifier_leaves_the_crypto_responses(self) -> None:
        token = self.token()
        operations = self.as_token(token, "GET", "/api/crypto/operations").json()
        paths = [*CRYPTO_READS]
        paths += [f"/api/crypto/operations/{op['id']}" for op in operations["results"]]
        paths += [
            f"/api/crypto/imports/{b['id']}"
            for b in self.get("/crypto/imports")["results"]
        ]
        for path in paths:
            body = self.as_token(token, "GET", path).text
            for secret in SECRETS:
                self.assertNotIn(secret, body, path)
            self.assertEqual(_unmasked(json.loads(body)), [], path)

    def test_identifiers_are_shortened_and_notes_stay_readable(self) -> None:
        token = self.token()
        venues = self.as_token(token, "GET", "/api/crypto/venues").json()["results"]
        metamask = next(v for v in venues if v["name"] == "Metamask")
        self.assertEqual(metamask["addresses"][0]["display"], "0x9f3c…7f3a")
        self.assertEqual(metamask["note"], "principale, 0x9f3c…7f3a")
        operations = self.as_token(token, "GET", "/api/crypto/operations").json()
        refs = {op["source_ref"] for op in operations["results"]}
        self.assertIn("0x5c50…2060", refs)
        self.assertIn("Trasf#…0001", refs)
        notes = {op.get("note") for op in operations["results"]}
        self.assertIn("Rimborso da Marco, arrivato su 0x9f3c…7f3a", notes)

    def test_with_identifiers_in_clear_nothing_changes(self) -> None:
        token = self.token(mask_identifiers=False)
        for path in ("/api/crypto/venues", "/api/crypto/operations"):
            self.assertEqual(
                self.as_token(token, "GET", path).json(), self.client.get(path).json()
            )
        listed = self.get("/auth/tokens")["results"]
        self.assertEqual([t["mask_identifiers"] for t in listed], [False])

    def test_the_browser_sees_everything(self) -> None:
        self.token()
        body = self.client.get("/api/crypto/venues").text
        self.assertIn(ADDRESS, body)
        self.assertIn(SOLANA, body)

    def test_outside_the_crypto_section_responses_are_identical(self) -> None:
        self.post("/accounts", {"name": f"Conto {TX_HASH}"})
        token = self.token()
        for path in ("/api/accounts", "/api/portfolios", "/api/wealth/summary"):
            browser = self.client.get(path)
            if browser.status_code != 200:
                continue
            self.assertEqual(self.as_token(token, "GET", path).json(), browser.json())


class MaskedWritesTests(MaskingCase):
    def test_a_note_sent_back_shortened_keeps_the_saved_one(self) -> None:
        token = self.token()
        venue = next(
            v for v in self.get("/crypto/venues")["results"] if v["name"] == "Metamask"
        )
        masked = self.as_token(token, "GET", "/api/crypto/venues").json()["results"]
        note = next(v for v in masked if v["id"] == venue["id"])["note"]
        self.as_token(
            token, "PATCH", f"/api/crypto/venues/{venue['id']}", json={"note": note}
        )
        saved = next(
            v for v in self.get("/crypto/venues")["results"] if v["id"] == venue["id"]
        )
        self.assertEqual(saved["note"], f"principale, {ADDRESS}")

        # Una nota nuova si scrive com'e'.
        self.as_token(
            token, "PATCH", f"/api/crypto/venues/{venue['id']}", json={"note": "altra"}
        )
        saved = next(
            v for v in self.get("/crypto/venues")["results"] if v["id"] == venue["id"]
        )
        self.assertEqual(saved["note"], "altra")

    def test_an_operation_note_sent_back_shortened_keeps_the_saved_one(self) -> None:
        btc = next(
            a for a in self.get("/crypto/assets")["results"] if a["symbol"] == "BTC"
        )
        ledger = next(
            v for v in self.get("/crypto/venues")["results"] if v["name"] == "Ledger"
        )
        payload = {
            "kind": "reward",
            "at": _at(3),
            "note": NOTE,
            "legs": [
                {
                    "venue_id": ledger["id"],
                    "asset_id": btc["id"],
                    "quantity": "0.001",
                    "role": "in",
                }
            ],
        }
        created = self.post("/crypto/operations", payload)
        token = self.token()
        seen = self.as_token(
            token, "GET", f"/api/crypto/operations/{created['id']}"
        ).json()
        self.assertNotIn(ADDRESS, json.dumps(seen))
        self.as_token(
            token,
            "PUT",
            f"/api/crypto/operations/{created['id']}",
            json={**payload, "note": seen["note"]},
        )
        saved = self.get(f"/crypto/operations/{created['id']}")
        self.assertEqual(saved["note"], NOTE)

    def test_a_masked_export_cannot_be_imported(self) -> None:
        token = self.token()
        exported = self.as_token(token, "GET", "/api/crypto/export").text
        self.assertIn(masking.MARK, exported)
        response = self.client.post(
            "/api/crypto/imports", json={"filename": "r.json", "content": exported}
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("accorciati", response.json()["detail"])


class MaskingRulesTests(unittest.TestCase):
    def test_shapes_found_in_free_text(self) -> None:
        text = (
            "su 0x9f3C4a71b2E8d05F6a1c7B3e92D4f60a8E1b7f3a, IP 93.41.207.18,"
            " cosmos1qypqxpq9qcrsszg2pvxq6rs0zqg3yyc5lzv7xu e"
            " bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
        )
        self.assertEqual(
            masking.mask_text(text),
            "su 0x9f3C…7f3a, IP 93.….18, cosmos…v7xu e bc1qcr…6fyu",
        )

    def test_ordinary_text_numbers_and_ids_stay(self) -> None:
        for text in (
            "versione 0.57.0 del 26.11.2026, quantità 1.234",
            "abc123def456abc123def456abc123de",
            "Swap#2/sc00001",
            "staking su Kraken",
        ):
            self.assertEqual(masking.mask_text(text), text)

    def test_fields_are_shortened_whatever_their_shape(self) -> None:
        masked = masking.mask_json(
            {
                "source_ref": "binance:123456789",
                "ips": ["93.41.207.18"],
                "contract": ADDRESS,
                "venue_id": "a" * 64,
                "addresses": [{"family": "solana", "value": SOLANA, "label": "uno"}],
            }
        )
        self.assertEqual(masked["source_ref"], "binanc…6789")
        self.assertEqual(masked["ips"], ["93.….18"])
        self.assertEqual(masked["contract"], ADDRESS)
        self.assertEqual(masked["venue_id"], "a" * 64)
        self.assertEqual(masked["addresses"][0]["value"], "US517G…ELFx")
        self.assertEqual(masked["addresses"][0]["label"], "uno")

    def test_csv_by_column(self) -> None:
        text = "data,source_ref,note\r\n2024-01-01,estratto#12,su 93.41.207.18\r\n"
        self.assertEqual(
            masking.mask_csv(text),
            "data,source_ref,note\r\n2024-01-01,es…12,su 93.….18\r\n",
        )

    def test_restore_only_the_shortened_version_of_the_saved_value(self) -> None:
        self.assertEqual(masking.restore(masking.mask_text(NOTE), NOTE), NOTE)
        self.assertEqual(masking.restore("nuova", NOTE), "nuova")
        self.assertEqual(masking.restore("a…b", NOTE), "a…b")
        self.assertIsNone(masking.restore(None, NOTE))

    def test_already_shortened_values_stay(self) -> None:
        self.assertEqual(
            masking.mask_identifier("zpub6rFR7y4Q…ZYs"), "zpub6rFR7y4Q…ZYs"
        )


if __name__ == "__main__":
    unittest.main()
