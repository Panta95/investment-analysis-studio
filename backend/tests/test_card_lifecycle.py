import json
from datetime import date, timedelta
from unittest.mock import patch

import _temp
from _api_support import ApiTestCase
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.services.listing_prices import compare


class CardLifecycleTests(ApiTestCase):
    def test_target_models_and_saved_analyses_move_and_restore_with_monotonic_revisions(
        self,
    ):
        from app.db.watchlists import list_watchlists, upsert_watchlist

        with get_connection() as c:
            c.execute(
                "UPDATE instrument_cards SET price_provider='yahoo' WHERE id=?",
                (self.b,),
            )
        old_payload = {
            "version": 2,
            "instruments": [
                {
                    "id": "yahoo:BITC.DE",
                    "provider": "yahoo",
                    "symbol": "BITC.DE",
                    "cardId": self.a,
                    "source": "card",
                    "displayName": "Old",
                },
                {
                    "id": "yahoo:BITC.AS",
                    "provider": "yahoo",
                    "symbol": "BITC.AS",
                    "cardId": self.b,
                    "source": "card",
                    "displayName": "New",
                },
            ],
            "hiddenKeys": ["yahoo:BITC.DE", "yahoo:BITC.AS"],
            "portfolioIds": [],
        }
        upsert_watchlist(self.user, "Confronto", old_payload)
        r = self.client.post(
            "/api/target-models",
            json={
                "name": "Obiettivo",
                "categories": [
                    {
                        "category_id": "equity",
                        "weight_pct": 100,
                        "instruments": [
                            {"card_id": self.a, "weight_pct": 40, "tolerance_pp": 5},
                            {"card_id": self.b, "weight_pct": 60, "tolerance_pp": 5},
                        ],
                    }
                ],
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        target = r.json()
        revision = target["revision"]
        self.confirm_replacement()
        saved = list_watchlists(self.user)[0]["payload"]
        self.assertEqual(len(saved["instruments"]), 1)
        self.assertEqual(saved["instruments"][0]["symbol"], "BITC.AS")
        self.assertEqual(saved["hiddenKeys"], ["yahoo:BITC.AS"])
        for direction in ["undo", "redo"]:
            changed = self.client.get("/api/target-models/" + target["id"]).json()
            self.assertGreater(changed["revision"], revision)
            revision = changed["revision"]
            h = self.client.get("/api/history").json()
            r = self.client.post(
                "/api/history/" + direction,
                json={
                    "expected_revision": h["revision"],
                    "action_id": h[direction + "_action"]["id"],
                },
                headers={"Idempotency-Key": "target-" + direction},
            )
            self.assertEqual(r.status_code, 200, r.text)
            if direction == "undo":
                self.assertEqual(list_watchlists(self.user)[0]["payload"], old_payload)
        changed = self.client.get("/api/target-models/" + target["id"]).json()
        self.assertGreater(changed["revision"], revision)
        self.assertEqual(changed["categories"][0]["instruments"][0]["weight_pct"], 100)

    def test_replacement_keeps_placeholders_out_of_the_target_card_index(self):
        # Liquidita' e titoli di stato sono voci del target, non schede: l'indice
        # delle schede usate dal target, rifatto dalla sostituzione, non li contiene.
        r = self.client.post(
            "/api/target-models",
            json={
                "name": "Con segnaposto",
                "categories": [
                    {
                        "category_id": "equity",
                        "weight_pct": 60,
                        "instruments": [{"card_id": self.a, "weight_pct": 100}],
                    },
                    {
                        "category_id": "bonds",
                        "weight_pct": 30,
                        "instruments": [
                            {"card_id": "titoli-di-stato", "weight_pct": 100}
                        ],
                    },
                    {
                        "category_id": "cash",
                        "weight_pct": 10,
                        "instruments": [{"card_id": "liquidita", "weight_pct": 100}],
                    },
                ],
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.confirm_replacement()
        with get_connection() as c:
            cards = {
                row["card_id"]
                for row in c.execute("SELECT card_id FROM target_model_cards")
            }
        self.assertEqual(cards, {self.b})

    def test_replacement_rewrites_and_merges_the_leveraged_share(self):
        from app.services.card_lifecycle import _target_leveraged

        items = [
            {"card_id": self.a, "weight_pct": 30, "tolerance_pp": None},
            {"card_id": "x", "weight_pct": 20},
            {"card_id": self.b, "weight_pct": 50},
        ]
        self.assertEqual(
            _target_leveraged(items, self.a, self.b),
            [
                {"card_id": self.b, "weight_pct": 80, "tolerance_pp": None},
                {"card_id": "x", "weight_pct": 20},
            ],
        )

    def _group(self, name, card_ids):
        r = self.client.post(
            "/api/equivalent-groups", json={"name": name, "card_ids": card_ids}
        )
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _other_card(self, isin):
        return insert_instrument_card(
            dict(
                primary_identifier=isin,
                primary_identifier_type="isin",
                isin=isin,
                name="Altro " + isin,
                currency="EUR",
                instrument_type="etf",
                morningstar_item_range=0,
                status="active",
            )
        )["id"]

    def test_replacement_moves_group_membership_to_the_new_listing(self):
        group = self._group("Bitcoin", [self.a, self._other_card("XS0000000009")])
        self.confirm_replacement()
        members = self.client.get(f"/api/equivalent-groups/{group['id']}").json()
        self.assertEqual(members["members"][0]["card_id"], self.b)
        self.assertGreater(members["revision"], group["revision"])

    def test_replacement_within_one_group_keeps_a_single_member(self):
        other = self._other_card("XS0000000009")
        group = self._group("Bitcoin", [self.a, self.b, other])
        self.confirm_replacement()
        members = self.client.get(f"/api/equivalent-groups/{group['id']}").json()
        self.assertEqual([m["card_id"] for m in members["members"]], [self.b, other])

    def test_replacement_across_two_groups_is_refused(self):
        self._group("Primo", [self.a, self._other_card("XS0000000008")])
        self._group("Secondo", [self.b, self._other_card("XS0000000009")])
        preview = self.preview()
        self.assertFalse(preview["can_confirm"], preview)
        self.assertIn(
            "gruppi di strumenti equivalenti diversi", preview["conflicts"][0]
        )

    def test_replaced_benchmark_keeps_its_own_history(self):
        from app.services.portfolio_history import PortfolioHistoryService

        self.seed_prices(
            "BITC.DE", [("2026-01-05", 100), ("2026-01-06", 110), ("2026-01-07", 120)]
        )
        self.seed_prices(
            "BITC.AS", [("2026-01-05", 200), ("2026-01-06", 201), ("2026-01-07", 202)]
        )
        pid = self.model([], kind="real")
        r = self.client.patch(
            f"/api/portfolios/{pid}", json={"benchmark_card_id": self.a}
        )
        self.assertEqual(r.status_code, 200, r.text)
        service = PortfolioHistoryService()
        before = service._benchmark_card(
            self.a, date(2026, 1, 5), date(2026, 1, 7), context_portfolio_id=pid
        )[3]
        self.confirm_replacement()
        after = service._benchmark_card(
            self.b, date(2026, 1, 5), date(2026, 1, 7), context_portfolio_id=pid
        )[3]
        self.assertEqual(after, before)
        # The same shared target remains its own series in another context.
        unrelated = service._benchmark_card(self.b, date(2026, 1, 5), date(2026, 1, 7))[
            3
        ]
        self.assertNotEqual(unrelated, before)

    def test_replacement_preserves_cash_movements_and_other_users_positions(self):
        from app.db.users import insert_user
        from app.services.auth import hash_password

        other = insert_user(
            username="private-owner",
            password_hash=hash_password("password-sicura"),
            role="member",
            can_delete=False,
        )
        foreign = self.model()
        with get_connection() as c:
            c.execute(
                "UPDATE portfolios SET user_id=? WHERE id=?", (other["id"], foreign)
            )
        account = self.client.post(
            "/api/accounts", json={"name": "Conto", "opening_balance": 10000}
        ).json()["id"]
        p = self.client.post(
            "/api/portfolios",
            json={"name": "Reale", "kind": "real", "account_id": account},
        ).json()["id"]
        r = self.client.post(
            f"/api/portfolios/{p}/transactions",
            json={
                "card_id": self.a,
                "type": "buy",
                "trade_date": "2026-01-05",
                "quantity": 10,
                "price": 100,
                "fees": 2,
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        with get_connection() as c:
            movements = [dict(r) for r in c.execute("SELECT * FROM account_movements")]
        self.confirm_replacement()
        with get_connection() as c:
            self.assertEqual(
                [dict(r) for r in c.execute("SELECT * FROM account_movements")],
                movements,
            )
            self.assertEqual(
                c.execute(
                    "SELECT card_id FROM portfolio_positions WHERE portfolio_id=?",
                    (foreign,),
                ).fetchone()[0],
                self.a,
            )

    def test_backup_restores_listing_replacement(self):
        import sqlite3

        from app.db.schema import init_db

        pid = self.model()
        real = self.model([], kind="real")
        created = self.client.post(
            f"/api/portfolios/{real}/transactions",
            json={
                "card_id": self.a,
                "type": "buy",
                "trade_date": "2026-01-05",
                "quantity": 2,
                "price": 100,
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.confirm_replacement()
        backup = self.test_dir / "restored.sqlite3"
        with get_connection() as c, sqlite3.connect(backup) as dest:
            c.backup(dest)
        with _temp.overridden_settings(db_path=backup):
            init_db()
            h = self.client.get("/api/history").json()
            self.assertTrue(h["can_undo"], h)
            r = self.client.post(
                "/api/history/undo",
                json={
                    "expected_revision": h["revision"],
                    "action_id": h["undo_action"]["id"],
                },
                headers={"Idempotency-Key": "restored-undo"},
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(
                self.client.get(f"/api/portfolios/{pid}").json()["positions"][0][
                    "card_id"
                ],
                self.a,
            )
        self.assertEqual(
            self.client.get(f"/api/portfolios/{pid}").json()["positions"][0]["card_id"],
            self.b,
        )

    def test_new_explicit_listing_does_not_use_another_morningstar_listing(self):
        from app.services.price_routing import read_routes

        r = self.client.post(
            "/api/cards",
            json={
                "primary_identifier": "GB00BLD4ZL17",
                "primary_identifier_type": "isin",
                "isin": "GB00BLD4ZL17",
                "name": "Paris",
                "instrument_type": "etf",
                "currency": "EUR",
                "exchange": "PARIS",
                "yahoo_symbol": "BITC.PA",
                "allow_additional_listing": True,
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        created = r.json()
        self.assertEqual(created["price_provider"], "yahoo")
        self.assertEqual(
            [(x.provider, x.symbol) for x in read_routes(created["id"], created)],
            [("yahoo", "BITC.PA"), ("manual", created["id"])],
        )

    def test_typed_request_currency_and_expired_confirmation(self):
        self.model()
        self.assertEqual(
            self.client.post(
                self.url + "/replacement-preview",
                json={"target_id": self.b, "unexpected": True},
            ).status_code,
            422,
        )
        with get_connection() as c:
            c.execute(
                "UPDATE instrument_cards SET currency='USD' WHERE id=?", (self.b,)
            )
        self.assertEqual(
            self.client.post(
                self.url + "/replacement-preview", json={"target_id": self.b}
            ).status_code,
            400,
        )
        with get_connection() as c:
            c.execute(
                "UPDATE instrument_cards SET currency='EUR' WHERE id=?", (self.b,)
            )
        p = self.preview()
        with get_connection() as c:
            c.execute(
                "UPDATE card_lifecycle_previews SET expires_at='2000-01-01' WHERE token=?",
                (p["preview_token"],),
            )
        r = self.client.post(
            self.url + "/replacement",
            json={"preview_token": p["preview_token"]},
            headers={"Idempotency-Key": "expired"},
        )
        self.assertEqual(r.status_code, 409, r.text)

    def seed_prices(self, symbol, values):
        from app.services.price_ingestion import persist_history

        persist_history(
            "yahoo",
            symbol,
            dict(
                provider="yahoo",
                symbol=symbol,
                currency="EUR",
                source_timezone="Europe/Rome",
            ),
            [
                dict(
                    trade_date=day,
                    close=value,
                    adj_close=value,
                    fetched_at="2026-01-01T00:00:00Z",
                )
                for day, value in values
            ],
        )

    def confirm_replacement(self):
        p = self.preview()
        self.assertTrue(p["can_confirm"], p)
        r = self.client.post(
            self.url + "/replacement",
            json={"preview_token": p["preview_token"]},
            headers={"Idempotency-Key": "replace-fixture"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        return p

    def test_keep_history_preserves_separate_contributions_when_merging(self):
        from app.services.portfolio_history import PortfolioHistoryService

        self.seed_prices(
            "BITC.DE", [("2026-01-05", 100), ("2026-01-06", 110), ("2026-01-07", 120)]
        )
        self.seed_prices(
            "BITC.AS", [("2026-01-05", 200), ("2026-01-06", 210), ("2026-01-07", 220)]
        )
        pid = self.model([], kind="real")
        for cid, quantity, price in [(self.a, 3, 100), (self.b, 4, 200)]:
            r = self.client.post(
                f"/api/portfolios/{pid}/transactions",
                json=dict(
                    card_id=cid,
                    type="buy",
                    trade_date="2026-01-05",
                    quantity=quantity,
                    price=price,
                ),
            )
            self.assertEqual(r.status_code, 200, r.text)
        service = PortfolioHistoryService()
        before = service.build(self.user, pid, date(2026, 1, 5), date(2026, 1, 7))
        p = self.confirm_replacement()
        self.assertEqual(p["comparison"]["policy"], "keep_history")
        self.assertEqual(p["impacts"][0]["before"]["value_eur"], 1240)
        self.assertEqual(p["impacts"][0]["after"]["value_eur"], 1240)
        # Even a subsequent correction of the shared cache must not rewrite the retained observations.
        self.seed_prices("BITC.DE", [("2026-01-06", 999)])
        after = service.build(self.user, pid, date(2026, 1, 5), date(2026, 1, 7))
        self.assertEqual(
            [v.model_dump() for v in after.points],
            [v.model_dump() for v in before.points],
        )
        transactions = self.client.get(f"/api/portfolios/{pid}/transactions").json()[
            "results"
        ]
        self.assertTrue(any(t.get("original_listing") for t in transactions))
        # Buying the old listing again must not duplicate migrated contributions.
        r = self.client.post(
            f"/api/portfolios/{pid}/transactions",
            json=dict(
                card_id=self.a,
                type="buy",
                trade_date="2026-01-08",
                quantity=2,
                price=120,
            ),
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.seed_prices("BITC.AS", [(date.today().isoformat(), 220)])
        curve = service.build(self.user, pid, date(2026, 1, 5), date.today())
        original_dates = {p.date for p in before.points}
        self.assertEqual(
            [p.value_eur for p in curve.points if p.date in original_dates],
            [p.value_eur for p in before.points],
        )
        self.assertEqual(curve.points[-1].value_eur, 1780)

    def test_keep_history_preserves_model_allocation_before_switch(self):
        from app.db.portfolios import get_portfolio
        from app.services.composite_series import composite_series_eur

        self.seed_prices(
            "BITC.DE", [("2026-01-05", 100), ("2026-01-06", 110), ("2026-01-07", 120)]
        )
        self.seed_prices(
            "BITC.AS", [("2026-01-05", 200), ("2026-01-06", 210), ("2026-01-07", 220)]
        )
        pid = self.model(
            [dict(card_id=self.a, shares=3), dict(card_id=self.b, shares=4)]
        )
        before = composite_series_eur(
            get_portfolio(pid, self.user), date(2026, 1, 5), date(2026, 1, 7)
        )
        self.confirm_replacement()
        after = composite_series_eur(
            get_portfolio(pid, self.user), date(2026, 1, 5), date(2026, 1, 7)
        )
        self.assertEqual(after, before)

    def test_replacement_preserves_other_users_and_rejects_obsolete_preview(self):
        pid = self.model()
        p = self.preview()
        with get_connection() as c:
            c.execute(
                "UPDATE portfolio_positions SET shares=22 WHERE portfolio_id=?", (pid,)
            )
        r = self.client.post(
            self.url + "/replacement",
            json={"preview_token": p["preview_token"]},
            headers={"Idempotency-Key": "obsolete"},
        )
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(
            self.client.get(f"/api/portfolios/{pid}").json()["positions"][0]["card_id"],
            self.a,
        )

    def test_failed_confirmation_rolls_back_and_redo_restores(self):
        pid = self.model()
        p = self.preview()
        with patch(
            "app.db.history.append_action",
            side_effect=RuntimeError("simulated disk failure"),
        ):
            r = self.client.post(
                self.url + "/replacement",
                json={"preview_token": p["preview_token"]},
                headers={"Idempotency-Key": "rollback"},
            )
        self.assertEqual(r.status_code, 500)
        self.assertEqual(
            self.client.get(f"/api/portfolios/{pid}").json()["positions"][0]["card_id"],
            self.a,
        )
        self.confirm_replacement()
        for direction in ["undo", "redo"]:
            h = self.client.get("/api/history").json()
            r = self.client.post(
                "/api/history/" + direction,
                json={
                    "expected_revision": h["revision"],
                    "action_id": h[direction + "_action"]["id"],
                },
                headers={"Idempotency-Key": direction + "-cycle"},
            )
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            self.client.get(f"/api/portfolios/{pid}").json()["positions"][0]["card_id"],
            self.b,
        )

    def setUp(self):
        super().setUp()
        self.setup_and_login()
        self.user = self.client.get("/api/auth/me").json()["id"]
        self.a, self.b = [
            insert_instrument_card(
                dict(
                    primary_identifier="GB00BLD4ZL17",
                    primary_identifier_type="isin",
                    isin="GB00BLD4ZL17",
                    name="Bitcoin " + ticker,
                    yahoo_symbol=ticker,
                    currency="EUR",
                    exchange=exchange,
                    instrument_type="etf",
                    morningstar_item_range=0,
                    status="active",
                )
            )["id"]
            for ticker, exchange in [("BITC.DE", "XETRA"), ("BITC.AS", "AMSTERDAM")]
        ]
        self.url = f"/api/cards/{self.a}"
        self.download = patch(
            "app.services.instrument_cards.InstrumentCardService.refresh_prices"
        )
        self.download.start()
        self.addCleanup(self.download.stop)

    def model(self, positions=None, kind="portfolio"):
        response = self.client.post(
            "/api/portfolios",
            json=dict(
                name="Modello",
                kind=kind,
                positions=positions
                if positions is not None
                else [dict(card_id=self.a, shares=0, enabled=False)],
            ),
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    def preview(self):
        response = self.client.post(
            self.url + "/replacement-preview", json={"target_id": self.b}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_usage_lists_portfolios_in_creation_order_in_every_process(self):
        # L'ordine dipendeva dal seme di hash: in-process lo si vede solo per caso,
        # quindi si confrontano processi con semi diversi.
        import os
        import subprocess
        import sys

        created = [self.model() for _ in range(6)]
        self.assertEqual(
            [use["id"] for use in self.client.get(self.url + "/usage").json()["uses"]],
            created,
        )
        script = (
            "import json, sys; from app.services.card_usage import public_usage; "
            "print(json.dumps([u['id'] for u in public_usage(sys.argv[1], sys.argv[2])['uses']]))"
        )
        for seed in ("1", "2", "3"):
            env = {
                **os.environ,
                "PYTHONHASHSEED": seed,
                "DATA_DIR": str(self.test_dir / "data"),
            }
            result = subprocess.run(
                [sys.executable, "-c", script, self.a, self.user],
                capture_output=True,
                text=True,
                env=env,
                check=True,
            )
            self.assertEqual(json.loads(result.stdout.splitlines()[-1]), created)

    def test_disabled_zero_model_is_visible_and_delete_requires_fresh_confirmation(
        self,
    ):
        pid = self.model()
        usage = self.client.get(self.url + "/usage").json()
        self.assertEqual(usage["counts"]["model"], 1)
        self.assertFalse(usage["uses"][0]["positions"][0]["enabled"])
        self.assertEqual(self.client.delete(self.url).status_code, 409)
        preview = self.client.post(self.url + "/deletion-preview").json()
        self.assertTrue(preview["can_delete"])
        with get_connection() as c:
            c.execute(
                "UPDATE portfolio_positions SET shares=2 WHERE portfolio_id=?", (pid,)
            )
        headers = {"X-Card-Preview-Token": preview["preview_token"]}
        self.assertEqual(self.client.delete(self.url, headers=headers).status_code, 409)
        preview = self.client.post(self.url + "/deletion-preview").json()
        response = self.client.delete(
            self.url, headers={"X-Card-Preview-Token": preview["preview_token"]}
        )
        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(
            self.client.get(f"/api/portfolios/{pid}").json()["positions"], []
        )

    def test_real_history_is_not_deletable_and_listing_replacement_is_atomic_and_undoable(
        self,
    ):
        pid = self.model([], kind="real")
        for kind, day in [("buy", "2026-01-05"), ("sell", "2026-01-06")]:
            r = self.client.post(
                f"/api/portfolios/{pid}/transactions",
                json=dict(
                    card_id=self.a, type=kind, trade_date=day, quantity=10, price=100
                ),
            )
            self.assertEqual(r.status_code, 200, r.text)
        p = self.client.post(self.url + "/deletion-preview").json()
        self.assertFalse(p["can_delete"])
        with get_connection() as c:
            before = [
                dict(r)
                for r in c.execute("SELECT * FROM portfolio_transactions ORDER BY id")
            ]
        p = self.preview()
        self.assertTrue(p["can_confirm"], p)
        body = {"preview_token": p["preview_token"]}
        headers = {"Idempotency-Key": "replacement-once"}
        r = self.client.post(self.url + "/replacement", json=body, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            self.client.post(
                self.url + "/replacement", json=body, headers=headers
            ).json(),
            r.json(),
        )
        with get_connection() as c:
            after = [
                dict(r)
                for r in c.execute("SELECT * FROM portfolio_transactions ORDER BY id")
            ]
        self.assertEqual(after, [{**r, "card_id": self.b} for r in before])
        history = self.client.get("/api/history").json()
        self.assertTrue(history["can_undo"], history)
        r = self.client.post(
            "/api/history/undo",
            json={
                "expected_revision": history["revision"],
                "action_id": history["undo_action"]["id"],
            },
            headers={"Idempotency-Key": "undo-replacement"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        with get_connection() as c:
            self.assertEqual(
                [
                    dict(r)
                    for r in c.execute(
                        "SELECT * FROM portfolio_transactions ORDER BY id"
                    )
                ],
                before,
            )

    def test_model_merge_and_conflict(self):
        pid = self.model(
            [dict(card_id=self.a, shares=3), dict(card_id=self.b, shares=4)]
        )
        p = self.preview()
        self.assertTrue(p["can_confirm"], p)
        self.assertEqual(
            [r["shares"] for r in p["positions"] if r["portfolio_id"] == pid], [7]
        )
        with get_connection() as c:
            c.execute(
                "UPDATE portfolio_positions SET enabled=0 WHERE card_id=?", (self.b,)
            )
        self.assertFalse(self.preview()["can_confirm"])
        with get_connection() as c:
            c.execute(
                "UPDATE portfolio_positions SET enabled=1,weight_pct=80 WHERE portfolio_id=?",
                (pid,),
            )
        p = self.preview()
        self.assertFalse(p["can_confirm"])
        self.assertIn("Modello", p["conflicts"][0])
        r = self.client.post(
            self.url + "/replacement",
            json={"preview_token": p["preview_token"]},
            headers={"Idempotency-Key": "blocked-merge"},
        )
        self.assertEqual(r.status_code, 400, r.text)

    def test_price_comparison_checks_dates_basis_and_returns(self):
        rows = [
            dict(
                trade_date=(date(2025, 1, 1) + timedelta(days=i)).isoformat(),
                close=100 + i / 10,
                adj_close=100 + i / 10,
            )
            for i in range(40)
        ]
        old = dict(rows=rows, basis="adjusted")
        self.assertEqual(compare(old, old)["policy"], "new_history")
        for bad in [
            dict(
                rows=rows[1:]
                + [dict(trade_date="2025-03-01", close=110, adj_close=110)],
                basis="adjusted",
            ),
            dict(rows=rows, basis="nav"),
        ]:
            self.assertEqual(compare(old, bad)["policy"], "keep_history")

    def test_foreign_use_is_redacted_and_blocks_global_delete(self):
        from app.db.users import insert_user
        from app.services.auth import hash_password

        other = insert_user(
            username="other",
            password_hash=hash_password("password-sicura"),
            role="member",
            can_delete=False,
        )
        pid = self.model()
        with get_connection() as c:
            c.execute(
                "UPDATE portfolios SET user_id=?,name=? WHERE id=?",
                (other["id"], "SEGRETO", pid),
            )
        p = self.client.post(self.url + "/deletion-preview").json()
        self.assertTrue(p["used_elsewhere"])
        self.assertFalse(p["can_delete"])
        self.assertNotIn("SEGRETO", json.dumps(p))
