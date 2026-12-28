"""Confini HTTP dell'esportazione: CSV di operazioni e movimenti, JSON completo.

Cio' che conta qui non e' il formato in se' ma le promesse: l'export contiene
TUTTO (anche oltre la prima pagina dei movimenti), esce con un nome file ASCII,
e un utente non esporta i dati di un altro.
"""

from __future__ import annotations

import csv
import io
import unittest
from unittest.mock import patch

from _api_support import ApiTestCase
from _data_support import etf_card

_BOM = "﻿"


def _rows(csv_text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(csv_text.removeprefix(_BOM))))


class ExportApiTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.setup_and_login()

        self.account_id, self.portfolio_id = self.create_real_portfolio("Conto società")

        # La scheda strumento si crea via db: il flusso API di creazione passa
        # dalla ricerca Morningstar, fuori scope per un test offline.
        self.card_id = etf_card("IE00B4L5Y983", "iShares Core MSCI World")

    def _buy(self, trade_date: str, quantity: float, note: str | None = None) -> None:
        response = self.client.post(
            f"/api/portfolios/{self.portfolio_id}/transactions",
            json={
                "card_id": self.card_id,
                "type": "buy",
                "trade_date": trade_date,
                "quantity": quantity,
                "price": 100,
                "note": note,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_transactions_csv_is_complete_and_chronological(self) -> None:
        # Inserite in ordine inverso, con una nota che sfida l'escaping CSV.
        self._buy("2026-02-10", 5, note='virgole, e "virgolette"')
        self._buy("2026-01-05", 10)

        response = self.client.get(
            f"/api/portfolios/{self.portfolio_id}/transactions/export"
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("text/csv", response.headers["content-type"])
        self.assertIn(
            'attachment; filename="operazioni-reale-',
            response.headers["content-disposition"],
        )

        text = response.content.decode("utf-8")
        self.assertTrue(text.startswith(_BOM))
        rows = _rows(text)
        self.assertEqual(rows[0][:3], ["data", "tipo", "strumento"])
        # Cronologico: nel file la prima operazione e' la piu' vecchia,
        # anche se e' stata registrata per seconda.
        self.assertEqual(rows[1][0], "2026-01-05")
        self.assertEqual(rows[2][0], "2026-02-10")
        note_index = rows[0].index("note")
        self.assertEqual(rows[2][note_index], 'virgole, e "virgolette"')

    def test_text_that_a_spreadsheet_would_run_is_neutralized(self) -> None:
        self._buy("2026-01-05", 10, note='=HYPERLINK("http://x","clic")')

        response = self.client.get(
            f"/api/portfolios/{self.portfolio_id}/transactions/export"
        )
        rows = _rows(response.content.decode("utf-8"))

        note_index = rows[0].index("note")
        self.assertEqual(rows[1][note_index], '\'=HYPERLINK("http://x","clic")')
        # I numeri restano numeri, anche negativi.
        amount = rows[1][rows[0].index("flusso_eur")]
        self.assertTrue(amount.startswith("-"), amount)

    def test_movements_csv_covers_every_page_and_labels_origins(self) -> None:
        self._buy("2026-01-05", 10)  # movimento derivato dall'operazione
        for day, amount in [("2026-03-01", 100), ("2026-03-02", -50)]:
            response = self.client.post(
                f"/api/accounts/{self.account_id}/movements",
                json={
                    "movement_date": day,
                    "amount": amount,
                    "category": "altre entrate" if amount > 0 else "altre spese",
                },
            )
            self.assertEqual(response.status_code, 200, response.text)

        # Pagina da 2 con 3 movimenti: se il loop di paginazione si fermasse
        # alla prima pagina, l'export sarebbe un estratto spacciato per registro.
        with patch("app.services.exports._MOVEMENTS_PAGE", 2):
            response = self.client.get(
                f"/api/accounts/{self.account_id}/movements/export"
            )
        self.assertEqual(response.status_code, 200, response.text)
        # Il nome del conto ha una lettera accentata: il nome file resta ASCII.
        self.assertIn(
            'attachment; filename="movimenti-conto-societa-',
            response.headers["content-disposition"],
        )

        rows = _rows(response.content.decode("utf-8"))
        self.assertEqual(len(rows), 4)  # intestazione + 3 movimenti
        origin_index = rows[0].index("origine")
        origins = {row[origin_index] for row in rows[1:]}
        self.assertEqual(origins, {"manuale", "operazione"})
        # Il saldo dopo ogni riga resta giusto anche fra una pagina e l'altra.
        balance_index = rows[0].index("saldo dopo")
        self.assertEqual(
            [float(row[balance_index]) for row in rows[1:]], [9000, 9100, 9050]
        )

    def test_full_json_is_the_logical_backup(self) -> None:
        self._buy("2026-01-05", 10)
        response = self.client.post(
            "/api/portfolios",
            json={
                "name": "Modello",
                "kind": "portfolio",
                "allocation_mode": "weight",
                "positions": [{"card_id": self.card_id, "weight_pct": 100}],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)

        response = self.client.get("/api/export/json")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(
            'attachment; filename="export-dati-',
            response.headers["content-disposition"],
        )

        payload = response.json()
        self.assertEqual(payload["formato"], 1)
        self.assertEqual(payload["utente"], "tester")
        self.assertEqual(len(payload["conti"]), 1)
        self.assertEqual(len(payload["conti"][0]["movimenti"]), 1)

        by_name = {p["name"]: p for p in payload["portafogli"]}
        self.assertEqual(len(by_name["Reale"]["operazioni"]), 1)
        # Un modello non ha operazioni: la chiave non deve nemmeno esserci,
        # perche' una lista vuota direbbe "zero operazioni", che e' un'altra cosa.
        self.assertNotIn("operazioni", by_name["Modello"])

    def test_exports_do_not_cross_users(self) -> None:
        self.switch_to_new_user()

        self.assertEqual(
            self.client.get(
                f"/api/portfolios/{self.portfolio_id}/transactions/export"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"/api/accounts/{self.account_id}/movements/export"
            ).status_code,
            404,
        )
        # L'export JSON dell'ospite esiste ma e' vuoto: niente dati altrui.
        payload = self.client.get("/api/export/json").json()
        self.assertEqual(payload["conti"], [])
        self.assertEqual(payload["portafogli"], [])

    def test_transaction_filters_and_csv_share_criteria(self) -> None:
        self._buy("2026-01-05", 1, note="Società 100%_bonus")
        self._buy("2026-02-10", 2)
        path = f"/api/portfolios/{self.portfolio_id}/transactions"
        cases = [
            ({"query": "  SOCIETÀ 100%_  "}, 1),
            ({"query": "%"}, 1),
            ({"query": "_"}, 1),
            ({"query": "MSCI"}, 2),
            ({"query": "ie00b4l5y983"}, 2),
            ({"query": "   "}, 2),
            ({"query": "missing"}, 0),
            ({"card_id": self.card_id}, 2),
            ({"card_id": "missing"}, 0),
            ({"transaction_type": "sell"}, 0),
            ({"date_from": "2026-02-10", "date_to": "2026-02-10"}, 1),
            (
                {
                    "query": "MSCI",
                    "card_id": self.card_id,
                    "transaction_type": "buy",
                    "date_from": "2026-01-05",
                    "date_to": "2026-01-05",
                },
                1,
            ),
        ]
        for filters, count in cases:
            with self.subTest(filters=filters):
                response = self.client.get(path, params=filters)
                self.assertEqual(response.status_code, 200, response.text)
                listing = response.json()
                self.assertEqual(listing["total"], count)
                exported = self.client.get(path + "/export", params=filters)
                self.assertEqual(exported.status_code, 200, exported.text)
                rows = _rows(exported.text)
                self.assertEqual(len(rows), count + 1)
                self.assertEqual(
                    [r[0] for r in rows[1:]],
                    [t["trade_date"] for t in reversed(listing["results"])],
                )
        self.assertEqual(self.client.get(path).json()["total"], 2)

    def test_movement_search_counts_before_pagination_and_exports_all_matches(
        self,
    ) -> None:
        path = f"/api/accounts/{self.account_id}/movements"
        for i, description in enumerate(
            ["Società 100%_bonus"] * 5 + [None, "Società ordinaria", "100Xbonus"]
        ):
            response = self.client.post(
                path,
                json={
                    "movement_date": f"2026-03-{i + 1:02d}",
                    "amount": 1,
                    "category": "altre entrate",
                    "description": description,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
        filters = {
            "query": "  SOCIETÀ 100%_  ",
            "category": "altre entrate",
            "date_from": "2026-03-01",
            "date_to": "2026-03-05",
        }
        listing = self.client.get(path, params={**filters, "limit": 2}).json()
        self.assertEqual(listing["total"], 5)
        self.assertEqual(len(listing["results"]), 2)
        self.assertEqual(listing["balance"], 10008)
        second = self.client.get(
            path, params={**filters, "limit": 2, "offset": 2}
        ).json()
        self.assertEqual(second["total"], 5)
        self.assertFalse(
            {m["id"] for m in listing["results"]} & {m["id"] for m in second["results"]}
        )
        with patch("app.services.exports._MOVEMENTS_PAGE", 2):
            exported = self.client.get(path + "/export", params=filters)
        self.assertEqual(exported.status_code, 200, exported.text)
        rows = _rows(exported.text)
        self.assertEqual(len(rows), 6)
        self.assertEqual(
            [r[0] for r in rows[1:]], [f"2026-03-{i:02d}" for i in range(1, 6)]
        )
        self.assertEqual(
            self.client.get(path, params={"query": "%"}).json()["total"], 5
        )
        self.assertEqual(
            self.client.get(path, params={"query": "_"}).json()["total"], 5
        )
        self.assertEqual(
            self.client.get(path, params={**filters, "category": "altre spese"}).json()[
                "total"
            ],
            0,
        )
        self.assertEqual(len(_rows(self.client.get(path + "/export").text)), 9)

    def test_invalid_filters_and_filtered_access_control(self) -> None:
        paths = [
            f"/api/portfolios/{self.portfolio_id}/transactions",
            f"/api/accounts/{self.account_id}/movements",
        ]
        for path in paths:
            for suffix in ("", "/export"):
                response = self.client.get(
                    path + suffix,
                    params={"date_from": "2026-03-01", "date_to": "2026-02-01"},
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(
                    self.client.get(
                        path + suffix, params={"date_from": "invalid"}
                    ).status_code,
                    422,
                )
                self.assertEqual(
                    self.client.get(
                        path + suffix, params={"query": "x" * 161}
                    ).status_code,
                    422,
                )
        self.assertEqual(
            self.client.get(
                paths[0], params={"transaction_type": "invalid"}
            ).status_code,
            422,
        )
        response = self.client.post(
            "/api/users",
            json={
                "username": "filter-guest",
                "password": "password-sicura",
                "role": "user",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.client.post("/api/auth/logout")
        self.client.post(
            "/api/auth/login",
            json={"username": "filter-guest", "password": "password-sicura"},
        )
        for path in paths:
            for suffix in ("", "/export"):
                self.assertEqual(
                    self.client.get(path + suffix, params={"query": "%"}).status_code,
                    404,
                )


if __name__ == "__main__":
    unittest.main()
