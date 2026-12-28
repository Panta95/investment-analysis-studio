"""Un asset si somma alla sua moneta base nella Panoramica (0.55.0).

wstETH con ETH, BTCB con BTC: il campo «Si aggrega con» vale un solo livello e
serve solo a raggruppare. La Panoramica porta i gruppi con il valore sommato e
la quantita' equivalente nella base (valore / prezzo della base); il totale e
le righe per asset restano come prima.
"""

from __future__ import annotations

import unittest
from unittest import mock

from test_crypto import CryptoApiCase, FakeCoinGecko


class UnderlyingTests(CryptoApiCase):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(
            mock.patch.dict(
                FakeCoinGecko.COINS,
                {
                    "ethereum": {
                        "symbol": "eth",
                        "name": "Ethereum",
                        "platform": None,
                        "categories": ["Layer 1 (L1)"],
                        "price": 40.0,
                    }
                },
            )
        )
        self.enable()
        self.eth = self.add("ethereum")
        self.wsteth = self.add("wrapped-steth")
        self.btc = self.add("bitcoin")
        self.eur = self.post("/crypto/assets", {"fiat_currency": "EUR"})["asset"]

    def link(self, asset: dict, base: dict | None):
        return self.client.patch(
            f"/api/crypto/assets/{asset['id']}",
            json={"underlying_asset_id": base["id"] if base else None},
        )

    def test_the_overview_groups_an_asset_with_its_base(self) -> None:
        response = self.link(self.wsteth, self.eth)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["underlying_asset_id"], self.eth["id"])
        self.post(
            "/crypto/venues",
            {
                "name": "Ledger",
                "balances": [
                    {"asset_id": self.eth["id"], "quantity": "1"},
                    {"asset_id": self.wsteth["id"], "quantity": "2"},
                    {"asset_id": self.btc["id"], "quantity": "0.5"},
                ],
            },
        )

        overview = self.get("/crypto/overview")

        # ETH 40 $, wstETH 50 $, BTC 100 $, al cambio 0,9.
        self.assertEqual(len(overview["assets"]), 3)
        groups = {g["asset"]["symbol"]: g for g in overview["groups"]}
        self.assertEqual(set(groups), {"ETH", "BTC"})
        eth = groups["ETH"]
        self.assertEqual(set(eth["asset_ids"]), {self.eth["id"], self.wsteth["id"]})
        self.assertAlmostEqual(eth["value_eur"], (40 + 2 * 50) * 0.9)
        # 140 $ di ETH e wstETH valgono 3,5 ETH.
        self.assertAlmostEqual(float(eth["quantity_equivalent"]), 3.5)
        self.assertAlmostEqual(eth["price_eur"], 40 * 0.9)
        self.assertAlmostEqual(eth["weight"], 126 / (126 + 45))
        self.assertEqual(groups["BTC"]["quantity_equivalent"], "0.5")
        self.assertEqual(overview["groups"][0]["asset"]["symbol"], "ETH")
        self.assertAlmostEqual(
            sum(g["value_eur"] for g in overview["groups"]), overview["total_eur"]
        )

    def test_a_base_not_held_still_names_the_group(self) -> None:
        self.link(self.wsteth, self.eth)
        self.post(
            "/crypto/venues",
            {
                "name": "Ledger",
                "balances": [{"asset_id": self.wsteth["id"], "quantity": "4"}],
            },
        )
        (group,) = self.get("/crypto/overview")["groups"]
        self.assertEqual(group["asset"]["symbol"], "ETH")
        self.assertEqual(group["asset_ids"], [self.wsteth["id"]])
        self.assertAlmostEqual(float(group["quantity_equivalent"]), 5)

    def test_only_one_level_and_no_currencies(self) -> None:
        self.assertEqual(self.link(self.wsteth, self.eth).status_code, 200)
        # La base non si aggrega a sua volta, ne' chi fa gia' da base.
        self.assertEqual(self.link(self.btc, self.wsteth).status_code, 400)
        self.assertEqual(self.link(self.eth, self.btc).status_code, 400)
        self.assertEqual(self.link(self.btc, self.btc).status_code, 400)
        self.assertEqual(self.link(self.btc, self.eur).status_code, 400)
        self.assertEqual(self.link(self.eur, self.btc).status_code, 400)
        missing = self.client.patch(
            f"/api/crypto/assets/{self.btc['id']}",
            json={"underlying_asset_id": "nessuno"},
        )
        self.assertEqual(missing.status_code, 404)
        # Tolto il legame, wstETH torna a fare gruppo da solo.
        response = self.link(self.wsteth, None)
        self.assertIsNone(response.json()["underlying_asset_id"])
        self.assertEqual(self.link(self.eth, self.btc).status_code, 200)


if __name__ == "__main__":
    unittest.main()
