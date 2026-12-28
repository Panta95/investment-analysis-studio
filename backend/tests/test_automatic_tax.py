import base64
import json
from unittest.mock import patch
from uuid import uuid4

from _api_support import ApiTestCase
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.services.tax.accounting import next_month_end, synchronize_user
from app.services.tax.engine import resolve_profile


class AutomaticTaxTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.account = self.post(
            "/accounts", {"name": "Conto", "opening_balance": 10000}
        )["id"]
        self.portfolio = self.post(
            "/portfolios",
            {"name": "Titoli", "kind": "real", "account_id": self.account},
        )["id"]
        self.card = insert_instrument_card(
            {
                "primary_identifier": "TAXAUTO",
                "primary_identifier_type": "ticker",
                "instrument_type": "stock",
                "name": "Titolo fiscale",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )["id"]
        self.buy = self.trade("buy", 20, 100, "2025-01-02")
        self.wallet = self.post(
            "/tax-wallets",
            {
                "name": "Fineco",
                "portfolio_ids": [self.portfolio],
                "snapshots": [
                    {"as_of": "2024-12-31", "buckets": [{"year": 2023, "amount": 600}]}
                ],
            },
        )
        self.path = f"/tax-wallets/{self.wallet['id']}"

    def ledger(self):
        """La proiezione fiscale come la legge la pagina: dentro lo zainetto."""
        return self.get(self.path)["ledger"]

    def trade(self, kind, quantity, price, day, **kwargs):
        return self.post(
            f"/portfolios/{self.portfolio}/transactions",
            {
                "card_id": self.card,
                "type": kind,
                "quantity": quantity,
                "price": price,
                "trade_date": day,
                **kwargs,
            },
        )

    def activate(self, origin=False):
        values = {
            "account_id": self.account,
            "from_origin": origin,
            "confirmed_zero": origin,
        }
        preview = self.post(self.path + "/activation-preview", values)
        self.post(
            self.path + "/activate",
            {**values, "source_fingerprint": preview["source_fingerprint"]},
        )

    def test_wallet_covers_every_portfolio_of_its_account(self):
        # One carry-forward per bank account: a loss in a portfolio created later
        # on the same account still enters the wallet.
        other = self.post(
            "/portfolios",
            {"name": "Altri titoli", "kind": "real", "account_id": self.account},
        )["id"]
        for kind, price, day in (
            ("buy", 100, "2025-03-03"),
            ("sell", 50, "2025-03-10"),
        ):
            self.post(
                f"/portfolios/{other}/transactions",
                {
                    "card_id": self.card,
                    "type": kind,
                    "quantity": 10,
                    "price": price,
                    "trade_date": day,
                },
            )
        workspace = self.get(self.path)
        self.assertEqual(
            sorted(workspace["wallet"]["portfolio_ids"]),
            sorted([self.portfolio, other]),
        )
        self.assertEqual(self.ledger()["state"]["balance"], 1100)
        preview = self.post(
            f"/portfolios/{other}/tax-preview",
            {
                "transactions": [
                    {
                        "card_id": self.card,
                        "type": "sell",
                        "trade_date": "2025-04-01",
                        "quantity": 5,
                        "price": 300,
                    }
                ]
            },
        )
        self.assertTrue(preview["configured"])
        second = self.post("/accounts", {"name": "Altra banca", "opening_balance": 0})
        elsewhere = self.post(
            "/portfolios",
            {"name": "Altrove", "kind": "real", "account_id": second["id"]},
        )["id"]
        r = self.client.post(
            "/api/tax-wallets",
            json={"name": "Misto", "portfolio_ids": [elsewhere, other]},
        )
        self.assertEqual(r.status_code, 400, r.text)
        r = self.client.post(
            "/api/tax-wallets", json={"name": "Doppio", "portfolio_ids": [other]}
        )
        self.assertEqual(r.status_code, 409, r.text)

    def test_activation_and_replay_preserve_cash_and_no_double_tax(self):
        manual = self.post(
            f"/accounts/{self.account}/movements",
            {"movement_date": "2025-01-02", "amount": -30, "category": "altre spese"},
        )
        sale = self.trade("sell", 10, 200, "2025-02-03")
        before = self.get(f"/accounts/{self.account}")["balance"]
        self.assertEqual(before, 9970)
        self.activate()
        ledger = self.ledger()
        self.assertEqual(ledger["state"]["balance"], 0)
        self.assertEqual(ledger["summary"]["booked"], 104)
        self.assertEqual(ledger["settlements"][0]["payment_date"], "2025-03-31")
        self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], before - 104)
        with get_connection() as c:
            user = c.execute(
                "SELECT user_id FROM portfolios WHERE id=?", (self.portfolio,)
            ).fetchone()[0]
            saved = dict(
                c.execute(
                    "SELECT * FROM account_movements WHERE id=?", (manual["id"],)
                ).fetchone()
            )
        synchronize_user(user)
        synchronize_user(user)
        with get_connection() as c:
            self.assertEqual(
                saved,
                dict(
                    c.execute(
                        "SELECT * FROM account_movements WHERE id=?", (manual["id"],)
                    ).fetchone()
                ),
            )
            self.assertEqual(
                c.execute(
                    "SELECT count(*) FROM account_movements WHERE tax_settlement_id IS NOT NULL"
                ).fetchone()[0],
                1,
            )
        tx = self.get(f"/portfolios/{self.portfolio}/transactions")["results"][0]
        self.assertEqual(tx["id"], sale["id"])
        self.assertEqual(tx["tax"], 0)
        self.assertEqual(tx["amount_eur"], 2000)
        self.assertEqual(tx["fiscal"]["operative_tax"], 104)
        detail = tx["fiscal"]["settlement_details"][0]
        self.assertEqual(detail["status"], "booked")
        self.assertEqual(detail["amount"], 104)
        self.assertEqual(detail["account_id"], self.account)
        self.assertEqual(detail["payment_date"], "2025-03-31")
        self.assertFalse(detail["inline"])
        self.assertEqual(tx["fiscal"]["loss_components"], {"result": 0, "fees": 0})

    def test_display_pending_suspended_and_explicit_zero(self):
        sale = self.trade("sell", 10, 200, "2025-02-03")
        self.activate()
        settlement = self.ledger()["settlements"][0]
        # A future settlement is planned, not already charged.
        r = self.client.patch(
            "/api" + self.path + "/settlements/" + settlement["id"],
            json={
                "expected_revision": settlement["revision"],
                "payment_date": "2099-01-01",
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        path = f"/portfolios/{self.portfolio}/transactions"
        tx = next(t for t in self.get(path)["results"] if t["id"] == sale["id"])
        self.assertEqual(tx["fiscal"]["settlement_details"][0]["status"], "pending")
        # Persisted suspended groups have parts but deliberately no allocations.
        with get_connection() as c:
            row = c.execute(
                "SELECT values_json FROM tax_settlements WHERE id=?",
                (settlement["id"],),
            ).fetchone()
            values = json.loads(row[0])
            values.update(status="suspended", allocations={}, movement_id=None)
            c.execute(
                "UPDATE tax_settlements SET values_json=? WHERE id=?",
                (json.dumps(values), settlement["id"]),
            )
            c.commit()
        before = self.get(f"/accounts/{self.account}")["balance"]
        tx = next(t for t in self.get(path)["results"] if t["id"] == sale["id"])
        detail = tx["fiscal"]["settlement_details"][0]
        self.assertEqual(detail["status"], "suspended")
        self.assertIsNone(detail["amount"])
        self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], before)
        for source in ("manual", "document"):
            r = self.client.patch(
                "/api" + path + "/" + sale["id"], json={"tax": 0, "tax_source": source}
            )
            self.assertEqual(r.status_code, 200, r.text)
            tx = next(t for t in self.get(path)["results"] if t["id"] == sale["id"])
            self.assertEqual(tx["fiscal"]["operative_tax"], 0)
            self.assertTrue(tx["fiscal"]["settlement_details"][0]["inline"])
            self.assertEqual(tx["fiscal"]["settlement_details"][0]["amount"], 0)

    def test_document_withholding_is_counted_once(self):
        self.trade("sell", 10, 200, "2025-02-03", tax=75, tax_source="document")
        before = self.get(f"/accounts/{self.account}")["balance"]
        self.activate()
        self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], before)
        ledger = self.ledger()
        self.assertEqual(ledger["state"]["events"][0]["tax"], 104)
        self.assertEqual(ledger["state"]["events"][0]["operative_tax"], 75)
        self.assertTrue(ledger["settlements"][0]["inline"])
        # 29 euro di scarto non sono arrotondamento: si dice, sull'evento e
        # sullo zainetto.
        self.assertTrue(
            any(
                "La banca ha trattenuto 75,00 €, il calcolo dà 104,00 €" in w
                for w in ledger["state"]["events"][0]["warnings"]
            )
        )
        self.assertTrue(
            any("dal calcolo: 1." in w for w in ledger["state"]["warnings"])
        )

    def test_matching_document_withholding_is_not_flagged(self):
        self.trade("sell", 10, 200, "2025-02-03", tax=103.5, tax_source="document")
        self.activate()
        ledger = self.ledger()
        self.assertFalse(
            any("La banca ha" in w for w in ledger["state"]["events"][0]["warnings"])
        )

    def test_superseded_settlement_is_not_a_suspended_charge(self):
        sale = self.trade("sell", 10, 200, "2025-02-03")
        self.activate()
        path = f"/portfolios/{self.portfolio}/transactions"
        for fields, inline_count in (
            ({"tax": 0, "tax_source": "manual"}, 1),
            ({"tax": 0, "tax_source": "unknown", "price": 50}, 0),
        ):
            r = self.client.patch("/api" + path + "/" + sale["id"], json=fields)
            self.assertEqual(r.status_code, 200, r.text)
            tx = next(t for t in self.get(path)["results"] if t["id"] == sale["id"])
            details = tx["fiscal"]["settlement_details"]
            self.assertEqual(len(details), inline_count)
            self.assertTrue(
                all(s["inline"] and s["status"] == "booked" for s in details)
            )
            self.assertEqual(tx["fiscal"]["operative_tax"], 0)

    def test_automatic_wallet_is_deleted_with_its_charges_and_undone(self):
        """Uno zainetto automatico teneva il portafoglio per sempre: non si
        eliminava e nessun altro zainetto poteva associarlo."""
        self.trade("sell", 10, 200, "2025-02-03")
        self.activate()
        s = self.ledger()["settlements"][0]
        r = self.client.patch(
            "/api" + self.path + "/settlements/" + s["id"],
            json={"expected_revision": s["revision"], "amount": 100, "verified": True},
        )
        self.assertEqual(r.status_code, 200, r.text)
        balance = self.get(f"/accounts/{self.account}")["balance"]
        wallet = self.get(self.path)["wallet"]
        r = self.client.delete(
            f"/api{self.path}?expected_revision={wallet['revision']}"
        )
        self.assertEqual(r.status_code, 204, r.text)
        # The charge leaves the account with the wallet.
        self.assertEqual(
            self.get(f"/accounts/{self.account}")["balance"], balance + 100
        )
        other = self.post("/tax-wallets", {"name": "Nuovo", "portfolio_ids": []})
        r = self.client.put(
            f"/api/tax-wallets/{other['id']}",
            json={
                "name": "Nuovo",
                "portfolio_ids": [self.portfolio],
                "expected_revision": other["revision"],
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        # Undo the association, the new wallet and the deletion.
        for _ in range(3):
            history = self.get("/history")
            r = self.client.post(
                "/api/history/undo",
                json={
                    "expected_revision": history["revision"],
                    "action_id": history["undo_action"]["id"],
                },
                headers={"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(r.status_code, 200, r.text)
        # Wallet, charge and its correction are back.
        s = self.ledger()["settlements"][0]
        self.assertEqual((s["amount"], s["verified"]), (100, True))
        self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], balance)

    def test_manual_amount_survives_replay_and_reset(self):
        sale = self.trade("sell", 10, 200, "2025-02-03")
        self.activate()
        s = self.ledger()["settlements"][0]
        r = self.client.patch(
            "/api" + self.path + "/settlements/" + s["id"],
            json={
                "expected_revision": s["revision"],
                "amount": 100,
                "payment_date": "2025-04-01",
                "verified": True,
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.patch(
            f"/api/portfolios/{self.portfolio}/transactions/{sale['id']}",
            json={"price": 210},
        )
        self.assertEqual(r.status_code, 200, r.text)
        ledger = self.ledger()
        s = ledger["settlements"][0]
        self.assertEqual(
            (s["amount"], s["calculated_amount"], s["payment_date"]),
            (100, 130, "2025-04-01"),
        )
        # What was typed, so that "verified" can be resent without changing it.
        self.assertEqual((s["manual_amount"], s["manual_date"]), (100, "2025-04-01"))
        # Taxes by year of payment; the 600 of losses used avoided 156 of tax.
        year = ledger["years"][0]
        self.assertEqual(
            (year["year"], year["capital_gain"], year["total"]), (2025, 100, 100)
        )
        self.assertEqual((year["used"], year["avoided"]), (600, 156))
        self.assertEqual(year["offsetting_gains"], 1)
        self.assertEqual(self.ledger()["state"]["balance"], 0)
        r = self.client.patch(
            "/api" + self.path + "/settlements/" + s["id"],
            json={"expected_revision": s["revision"], "reset": True},
        )
        self.assertEqual(r.status_code, 200, r.text)
        s = self.ledger()["settlements"][0]
        self.assertEqual((s["amount"], s["payment_date"]), (130, "2025-03-31"))
        self.assertEqual((s["manual_amount"], s["manual_date"]), (None, None))

    def test_certificate_income_is_proposed_as_diverse(self):
        certificate = insert_instrument_card(
            {
                "primary_identifier": "XS0000000CERT",
                "primary_identifier_type": "isin",
                "isin": "XS0000000CERT",
                "instrument_type": "certificate",
                "name": "Certificato anonimo",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )["id"]
        profile = self.client.get(f"/api/cards/{certificate}/tax-profile").json()
        self.assertEqual(
            (profile["kind"], profile["income_kind"], profile["suggested"]),
            ("diverse", "diverse", True),
        )
        stock = self.client.get(f"/api/cards/{self.card}/tax-profile").json()
        self.assertEqual(stock["income_kind"], "capital")

    def test_gross_diverse_coupon_is_taxed_with_the_month(self):
        certificate = insert_instrument_card(
            {
                "primary_identifier": "XS0000000CLN1",
                "primary_identifier_type": "isin",
                "isin": "XS0000000CLN1",
                "instrument_type": "certificate",
                "name": "Credit linked anonimo",
                "currency": "EUR",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )["id"]
        self.post(
            f"/portfolios/{self.portfolio}/transactions",
            {
                "card_id": certificate,
                "type": "buy",
                "quantity": 10,
                "price": 100,
                "trade_date": "2025-01-02",
            },
        )
        # Cedola pagata lorda: la contabile dice ritenuta zero, ma è un reddito
        # diverso e la banca la tassa con le plusvalenze del mese (600 di minus
        # assorbono la prima parte).
        for card, amount in ((certificate, 1000), (self.card, 100)):
            self.post(
                f"/portfolios/{self.portfolio}/transactions",
                {
                    "card_id": card,
                    "type": "dividend",
                    "trade_date": "2025-05-15",
                    "amount": amount,
                    "tax": 0,
                    "tax_source": "document",
                },
            )
        self.activate()
        settlements = self.ledger()["settlements"]
        monthly = [s for s in settlements if s["kind"] == "diverse"]
        self.assertEqual(
            [(s["period"], s["payment_date"], s["amount"]) for s in monthly],
            [("2025-05", "2025-06-30", 104)],
        )
        # Il dividendo dell'azione (reddito di capitale) resta quello del documento.
        self.assertEqual(sorted(s["amount"] for s in settlements if s["inline"]), [0])

    def test_variable_profile_fallback_and_historical_periods(self):
        path = f"/api/cards/{self.card}/tax-profile"
        profile = {
            "expected_revision": 0,
            "kind": "fund",
            "mode": "variable",
            "income_kind": "capital",
            "periods": [
                {
                    "start": "2025-01-01",
                    "end": "2025-06-30",
                    "rate_mode": "effective",
                    "rate": 15,
                }
            ],
        }
        r = self.client.put(path, json=profile)
        self.assertEqual(r.status_code, 200, r.text)
        self.trade("sell", 5, 200, "2025-02-03")
        self.trade("sell", 5, 200, "2025-08-03")
        self.activate()
        events = self.ledger()["state"]["events"]
        self.assertEqual([e["tax"] for e in events], [75, 75])
        self.assertTrue(events[1]["profile"]["provisional"])
        profile["expected_revision"] = 1
        profile["periods"].append(
            {
                "start": "2025-07-01",
                "end": "2025-12-31",
                "rate_mode": "effective",
                "rate": 20,
            }
        )
        r = self.client.put(path, json=profile)
        self.assertEqual(r.status_code, 200, r.text)
        events = self.ledger()["state"]["events"]
        self.assertEqual([e["tax"] for e in events], [75, 100])
        self.assertEqual(self.ledger()["state"]["balance"], 600)
        self.assertEqual(resolve_profile(profile, "2024-12-31")["kind"], "unsupported")

    def test_dividend_automatic_and_origin_comparison(self):
        self.post(
            f"/portfolios/{self.portfolio}/transactions",
            {
                "card_id": self.card,
                "type": "dividend",
                "trade_date": "2025-05-01",
                "amount": 100,
            },
        )
        self.activate(origin=True)
        ledger = self.ledger()
        self.assertEqual(ledger["summary"]["booked"], 26)
        self.assertEqual(ledger["comparisons"][0]["bank_balance"], 600)
        self.assertEqual(ledger["state"]["balance"], 0)

    def test_profile_validation_and_activation_fingerprint(self):
        profile = {
            "kind": "fund",
            "mode": "variable",
            "periods": [
                {"start": "2025-01-01", "end": "2025-06-30"},
                {"start": "2025-06-30", "end": "2025-12-31"},
            ],
        }
        self.assertEqual(
            self.client.put(
                f"/api/cards/{self.card}/tax-profile", json=profile
            ).status_code,
            422,
        )
        preview = self.post(
            self.path + "/activation-preview", {"account_id": self.account}
        )
        self.trade("sell", 10, 200, "2025-02-03")
        response = self.client.post(
            "/api" + self.path + "/activate",
            json={
                "account_id": self.account,
                "source_fingerprint": preview["source_fingerprint"],
            },
        )
        self.assertEqual(response.status_code, 409)
        # Ultimo giorno lavorativo: il 31/01/2026 è sabato, il 31/05/2026 domenica.
        self.assertEqual(next_month_end("2025-12-01"), "2026-01-30")
        self.assertEqual(next_month_end("2025-03-31"), "2025-04-30")
        self.assertEqual(next_month_end("2026-04-15"), "2026-05-29")

    def test_undo_sale_reconciles_and_restores_same_payment(self):
        self.activate()
        self.trade("sell", 10, 200, "2025-02-03")
        payment = self.ledger()["settlements"][0]["movement_id"]
        for direction, amount in [("undo", 8000), ("redo", 9896)]:
            h = self.get("/history")
            self.post_history(direction, h)
            self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], amount)
        self.assertEqual(self.ledger()["settlements"][0]["movement_id"], payment)

    def post_history(self, direction, history):
        r = self.client.post(
            f"/api/history/{direction}",
            json={
                "expected_revision": history["revision"],
                "action_id": history[f"{direction}_action"]["id"],
            },
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(r.status_code, 200, r.text)

    def test_due_payments_recovered_by_clock_and_reads_are_readonly(self):
        self.trade("sell", 10, 200, "2025-02-03")
        # Settled on 2025-02-05 (T+2): the tax is due from that day on.
        with patch("app.services.tax.wallets.today", return_value="2025-02-05"):
            self.activate()
            self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], 10000)
            self.assertEqual(self.ledger()["summary"]["pending"], 104)
        from app.services.tax.scheduler import TaxScheduler

        with patch("app.services.tax.wallets.today", return_value="2025-03-31"):
            TaxScheduler().reconcile()
            self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], 9896)
            with get_connection() as c:
                before = [tuple(r) for r in c.execute("SELECT * FROM tax_settlements")]
                movements = [
                    tuple(r)
                    for r in c.execute("SELECT * FROM account_movements ORDER BY id")
                ]
            self.ledger()
            self.get(self.path)
            with get_connection() as c:
                self.assertEqual(
                    before,
                    [tuple(r) for r in c.execute("SELECT * FROM tax_settlements")],
                )
                self.assertEqual(
                    movements,
                    [
                        tuple(r)
                        for r in c.execute(
                            "SELECT * FROM account_movements ORDER BY id"
                        )
                    ],
                )

    def test_net_performance_and_wealth_count_payment_once(self):
        self.trade("sell", 20, 200, "2025-02-03")
        self.activate()
        performance = self.get(f"/portfolios/{self.portfolio}/performance")
        self.assertEqual(performance["totals"]["realized_pnl_gross"], 2000)
        self.assertEqual(performance["totals"]["realized_pnl"], 1636)
        self.assertEqual(performance["totals"]["taxes_accrued"], 364)
        self.assertEqual(performance["totals"]["taxes_paid"], 364)
        self.assertEqual(performance["totals"]["taxes_pending"], 0)
        overview = self.get(f"/accounts/{self.account}/overview")
        self.assertEqual(overview["total_wealth"], 11636)
        self.assertEqual(overview["totals"]["total_pnl"], 1636)
        from datetime import date

        from app.services.tax.accounting import portfolio_effects
        from app.services.xirr import calculate_xirr

        with get_connection() as c:
            user = c.execute(
                "SELECT user_id FROM portfolios WHERE id=?", (self.portfolio,)
            ).fetchone()[0]
        flows = portfolio_effects(user, self.portfolio)[1]
        self.assertEqual(
            [(f["trade_date"], f["amount_eur"]) for f in flows], [("2025-03-31", -364)]
        )
        expected = calculate_xirr(
            [
                (date(2025, 1, 2), -2000),
                (date(2025, 2, 3), 4000),
                (date(2025, 3, 31), -364),
            ]
        )
        self.assertEqual(
            performance["xirr_pct"],
            round(expected.rate * 100, 2) if expected.rate is not None else None,
        )

    def test_link_existing_debit_and_manual_correction_undo(self):
        self.trade("sell", 10, 200, "2025-02-03")
        self.activate()
        manual = self.post(
            f"/accounts/{self.account}/movements",
            {"movement_date": "2025-04-01", "amount": -100, "category": "imposte"},
        )
        settlement = self.ledger()["settlements"][0]
        r = self.client.patch(
            "/api" + self.path + "/settlements/" + settlement["id"],
            json={
                "expected_revision": settlement["revision"],
                "linked_movement_id": manual["id"],
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], 9900)
        self.assertEqual(self.ledger()["settlements"][0]["amount"], 100)
        self.post_history("undo", self.get("/history"))
        self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], 9796)
        self.post_history("redo", self.get("/history"))
        self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], 9900)

    def test_shared_listing_profile_is_personal_and_idempotent(self):
        with get_connection() as c:
            c.execute(
                "UPDATE instrument_cards SET isin='IT0000000001' WHERE id=?",
                (self.card,),
            )
        second = insert_instrument_card(
            {
                "primary_identifier": "TAXSECOND",
                "primary_identifier_type": "ticker",
                "instrument_type": "stock",
                "name": "Second listing",
                "currency": "EUR",
                "isin": "IT0000000001",
                "status": "active",
                "morningstar_item_range": 0,
            }
        )["id"]
        body = {
            "kind": "diverse",
            "mode": "fixed",
            "periods": [{"start": "1900-01-01", "rate": 20}],
        }
        headers = {
            "Idempotency-Key": str(uuid4()),
            "X-History-Revision": str(self.get("/history")["revision"]),
        }
        a = self.client.put(
            f"/api/cards/{self.card}/tax-profile", json=body, headers=headers
        )
        b = self.client.put(
            f"/api/cards/{self.card}/tax-profile", json=body, headers=headers
        )
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(a.json(), b.json())
        self.assertEqual(
            self.get(f"/cards/{second}/tax-profile")["periods"][0]["rate"], "20"
        )
        self.post(
            "/users",
            {"username": "other", "password": "password-sicura", "role": "member"},
        )
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 204)
        self.post("/auth/login", {"username": "other", "password": "password-sicura"})
        self.assertTrue(self.get(f"/cards/{self.card}/tax-profile")["suggested"])
        self.assertEqual(self.client.get("/api" + self.path).status_code, 404)

    def test_pdf_gross_sale_commit_uses_shared_fiscal_engine(self):
        from _broker_import_support import ISIN, cells, pdf

        with get_connection() as c:
            c.execute(
                "UPDATE instrument_cards SET isin=? WHERE id=?", (ISIN, self.card)
            )
        self.trade("buy", 3, 100, "2025-01-03")
        self.activate()
        uploaded = self.post(
            f"/portfolios/{self.portfolio}/imports",
            {
                "filename": "sale.pdf",
                "content_base64": base64.b64encode(pdf(cells("sell"))).decode(),
            },
        )
        preview = self.get(f"/imports/{uploaded['batch_id']}")
        row = preview["rows"][0]
        self.assertEqual(row["payload"]["tax_source"], "unknown")
        self.assertEqual(row["status"], "ready")
        for fields, expected in (
            ({"note": "Nota aggiornata"}, "unknown"),
            ({"tax": 0}, "manual"),
            ({"note": "Zero confermato conservato"}, "manual"),
            ({"tax": 0, "tax_source": "unknown"}, "unknown"),
            ({"note": "Automatico conservato"}, "unknown"),
        ):
            response = self.client.patch(
                f"/api/import-rows/{row['id']}",
                json={"version": row["version"], "fields": fields},
            )
            self.assertEqual(response.status_code, 200, response.text)
            preview = self.get(f"/imports/{uploaded['batch_id']}")
            row = preview["rows"][0]
            self.assertEqual(row["payload"]["tax_source"], expected)
            self.assertEqual(row["cash_amount"], 2287.37)
        r = self.client.post(
            f"/api/imports/{uploaded['batch_id']}/commit",
            json={
                "rows": [{"id": row["id"], "version": row["version"]}],
                "preview_token": preview["preview_token"],
            },
            headers={
                "Idempotency-Key": str(uuid4()),
                "X-History-Revision": str(self.get("/history")["revision"]),
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        event = self.ledger()["state"]["events"][0]
        self.assertEqual(event["fiscal_date"], "2025-05-09")
        self.assertEqual(event["tax"], 0)
        self.assertAlmostEqual(event["generated"], 12.63)

    def test_missing_profile_suspends_only_later_chain(self):
        self.trade("sell", 5, 200, "2025-02-03")
        self.trade("sell", 5, 200, "2025-03-03")
        self.activate()
        # A later unsupported distribution must not erase earlier valid payments.
        body = {
            "kind": "diverse",
            "income_kind": "unsupported",
            "mode": "fixed",
            "periods": [{"start": "1900-01-01", "rate": 26}],
        }
        r = self.client.put(f"/api/cards/{self.card}/tax-profile", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        self.post(
            f"/portfolios/{self.portfolio}/transactions",
            {
                "card_id": self.card,
                "type": "dividend",
                "trade_date": "2025-05-01",
                "amount": 100,
            },
        )
        ledger = self.ledger()
        self.assertTrue(ledger["state"]["incomplete"])
        self.assertEqual(ledger["summary"]["booked"], 104)

    def test_historical_cash_flows_include_the_tax_on_payment_date(self):
        from app.db.cache import upsert_prices

        with get_connection() as c:
            c.execute(
                "UPDATE instrument_cards SET canonical_symbol='TAXAUTO',yahoo_symbol='TAXAUTO',price_provider='yahoo' WHERE id=?",
                (self.card,),
            )
        upsert_prices(
            "yahoo",
            "TAXAUTO",
            [
                {
                    "trade_date": day,
                    "close": value,
                    "adj_close": value,
                    "fetched_at": "2025-04-01T00:00:00Z",
                }
                for day, value in [
                    ("2025-01-02", 100),
                    ("2025-02-03", 200),
                    ("2025-03-31", 200),
                ]
            ],
        )
        self.trade("sell", 20, 200, "2025-02-03")
        self.activate()
        history = self.get(f"/portfolios/{self.portfolio}/history?end_date=2025-03-31")
        self.assertEqual(history["points"][-1]["value_eur"], 0)
        self.assertEqual(history["points"][-1]["net_invested_eur"], -1636)
        payment = [e for e in history["events"] if e["type"] == "tax_payment"]
        self.assertEqual(
            [(e["date"], e["amount_eur"]) for e in payment], [("2025-03-31", 364)]
        )

    def test_explicit_zero_is_an_import_integration_not_an_unknown_zero(self):
        from app.services.imports.matching import transaction_differences

        before = {"tax": 0, "tax_source": "unknown"}
        document = {"tax": 0, "tax_source": "document"}
        self.assertEqual(
            transaction_differences(document, before)[0]["field"], "tax_source"
        )
        self.assertEqual(transaction_differences(document, document), [])

    def test_operation_preview_writes_no_data(self):
        self.activate()
        tables = (
            "portfolio_transactions",
            "account_movements",
            "tax_events",
            "tax_settlements",
            "history_actions",
            "user_history_state",
        )
        with get_connection() as c:
            before = {
                name: [tuple(r) for r in c.execute(f"SELECT * FROM {name}")]
                for name in tables
            }
        preview = self.post(
            f"/portfolios/{self.portfolio}/tax-preview",
            {
                "transactions": [
                    {
                        "card_id": self.card,
                        "type": "sell",
                        "trade_date": "2025-02-03",
                        "quantity": 10,
                        "price": 200,
                    }
                ],
                "fiscal_dates": ["2025-02-05"],
            },
        )
        self.assertEqual(preview["events"][0]["tax"], 104)
        self.assertEqual(preview["events"][0]["fiscal_date"], "2025-02-05")
        with get_connection() as c:
            after = {
                name: [tuple(r) for r in c.execute(f"SELECT * FROM {name}")]
                for name in tables
            }
        self.assertEqual(before, after)

    def test_incomplete_history_warns_from_the_persisted_outcome(self):
        self.trade("sell", 5, 200, "2025-02-03")
        self.activate()
        path = f"/portfolios/{self.portfolio}/performance"
        self.assertFalse(
            any("Fiscalità incompleta" in w for w in self.get(path)["warnings"])
        )
        r = self.client.put(
            f"/api/cards/{self.card}/tax-profile",
            json={
                "kind": "diverse",
                "income_kind": "unsupported",
                "mode": "fixed",
                "periods": [{"start": "1900-01-01", "rate": 26}],
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.post(
            f"/portfolios/{self.portfolio}/transactions",
            {
                "card_id": self.card,
                "type": "dividend",
                "trade_date": "2025-05-01",
                "amount": 100,
            },
        )
        # Reads use the outcome stored by the synchronization, never a replay.
        with patch(
            "app.services.tax.accounting.projection",
            side_effect=AssertionError("replay during a read"),
        ):
            warnings = self.get(path)["warnings"]
            self.get(f"/accounts/{self.account}/overview")
        self.assertTrue(any("Fiscalità incompleta" in w for w in warnings))

    def test_unchanged_projection_writes_nothing(self):
        from app.db.connection import transaction
        from app.services.tax.accounting import reconcile_user

        self.trade("sell", 10, 200, "2025-02-03")
        self.activate()
        with get_connection() as c:
            user = c.execute(
                "SELECT user_id FROM portfolios WHERE id=?", (self.portfolio,)
            ).fetchone()[0]
        with transaction() as c:
            before = c.total_changes
            synchronize_user(user)
            self.assertEqual(c.total_changes, before)
        self.assertFalse(reconcile_user(user))
        # The clock persists only what time changes: here the due payment.
        with patch("app.services.tax.wallets.today", return_value="2025-02-04"):
            self.assertTrue(reconcile_user(user))
            self.assertFalse(reconcile_user(user))
        self.assertTrue(reconcile_user(user))
        self.assertEqual(self.get(f"/accounts/{self.account}")["balance"], 9896)

    def test_clock_journals_an_unchanged_warning_once_a_day(self):
        import tempfile
        from pathlib import Path

        from app.core.diagnostics import diagnostics
        from app.services.tax.scheduler import TaxScheduler

        self.trade("sell", 10, 200, "2025-02-03")
        self.activate()
        clock = TaxScheduler()
        with tempfile.TemporaryDirectory() as temp:
            diagnostics.start(Path(temp))
            try:
                log = Path(temp) / "diagnostics.jsonl"
                clock.reconcile()
                size = log.stat().st_size
                clock.reconcile()
                self.assertEqual(log.stat().st_size, size)
            finally:
                diagnostics.close()

    def test_outdated_profile_is_one_reminder_per_card(self):
        self.assertEqual(
            [i for i in self.get("/reminders")["results"] if i["kind"] == "tax"], []
        )
        r = self.client.put(
            f"/api/cards/{self.card}/tax-profile",
            json={
                "kind": "fund",
                "mode": "variable",
                "income_kind": "capital",
                "periods": [
                    {
                        "start": "2025-01-01",
                        "end": "2025-06-30",
                        "rate_mode": "effective",
                        "rate": 15,
                    }
                ],
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.trade("sell", 5, 200, "2025-02-03")
        self.trade("sell", 5, 200, "2025-08-03")
        reminders = [i for i in self.get("/reminders")["results"] if i["kind"] == "tax"]
        self.assertEqual(
            [(i["card_id"], i["portfolio_name"]) for i in reminders],
            [(self.card, "Titolo fiscale")],
        )
