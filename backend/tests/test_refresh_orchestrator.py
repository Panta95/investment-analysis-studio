"""Un aggiornamento solo, che lavora su un insieme di schede.

Questi test coprono anche una lacuna che c'era da prima: l'aggiornamento di un
portafoglio intero -- la cosa che si preme piu' spesso -- non era mai stato
verificato da nessuno.
"""

from __future__ import annotations

import unittest
from datetime import date, timedelta
from typing import ClassVar
from unittest.mock import patch

import _temp
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_holding_snapshot, insert_instrument_card
from app.db.portfolio_groups import insert_group, set_group_members
from app.db.portfolios import insert_portfolio
from app.db.users import insert_user
from app.schemas.instrument_card import HoldingSnapshot
from app.schemas.market import PriceRefreshResponse, PriceRefreshResult
from app.schemas.refresh import RefreshScope, RefreshSymbol
from app.services import holding_snapshots, refresh_orchestrator
from app.services.errors import ServiceError
from app.services.price_freshness import last_expected_session

_HISTORY_ONLY = frozenset({"history"})


def _price(day: str, close: float) -> dict:
    return {
        "trade_date": day,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "adj_close": close,
        "volume": 0,
        "fetched_at": f"{day}T18:00:00+00:00",
    }


def _one_result(symbol: str) -> PriceRefreshResponse:
    """La risposta piu' banale possibile, per i test che guardano la domanda e
    non la risposta."""
    return PriceRefreshResponse(
        provider="morningstar",
        start_date=date(2020, 1, 1),
        end_date=date.today(),
        results=[
            PriceRefreshResult(
                symbol=symbol,
                status="unchanged",
                rows_received=0,
                new_rows=0,
                before={},
                after={},
            )
        ],
        cache={},
    )


class OrchestratorTestCase(_temp.IsolatedDataTestCase):
    temp_name = "refresh"

    def setUp(self) -> None:
        super().setUp()
        self.user_id = insert_user(
            username="tester", password_hash="hash", role="admin"
        )["id"]
        self.other_id = insert_user(
            username="altro", password_hash="hash", role="member"
        )["id"]

    # -- fixture -------------------------------------------------------

    def _card(self, name: str, isin: str, security_id: str) -> str:
        return str(
            insert_instrument_card(
                {
                    "primary_identifier": isin,
                    "primary_identifier_type": "isin",
                    "instrument_type": "etf",
                    "isin": isin,
                    "morningstar_security_id": security_id,
                    "name": name,
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )

    def _portfolio(
        self,
        name: str,
        card_ids: list[str],
        user_id: str | None = None,
        kind: str = "real",
    ):
        return insert_portfolio(
            user_id or self.user_id,
            {
                "name": name,
                "kind": kind,
                "allocation_mode": "shares",
                "rebalancing": "daily",
                "positions": [
                    {"card_id": card_id, "shares": 10} for card_id in card_ids
                ],
            },
        )["id"]

    def _run(self, scope: RefreshScope, **kwargs) -> list[dict]:
        return list(refresh_orchestrator.refresh(scope, user_id=self.user_id, **kwargs))

    @staticmethod
    def _items(events: list[dict]) -> list[dict]:
        return [event for event in events if event["event"] == "item"]

    @staticmethod
    def _done(events: list[dict]) -> dict:
        return events[-1]


class ScopeResolutionTests(OrchestratorTestCase):
    """Portafogli, gruppi, patrimonio e schede sciolte sono quattro modi di
    dire *quali schede*."""

    def test_the_same_card_in_three_portfolios_is_resolved_once(self) -> None:
        """E' il motivo per cui l'unita' di lavoro e' la scheda e non il
        portafoglio: prima quell'ETF si scaricava tre volte."""
        shared = self._card("Condiviso", "IE00B4L5Y983", "0P0000N5XS")
        only_one = self._card("Solo qui", "IE00BDBRDM35", "0P0000WAHH")
        first = self._portfolio("Uno", [shared, only_one])
        second = self._portfolio("Due", [shared])
        third = self._portfolio("Tre", [shared])

        cards = refresh_orchestrator.resolve_cards(
            RefreshScope(portfolio_ids=[first, second, third]), self.user_id
        )

        # Due schede in tutto, non quattro: il condiviso compare una volta sola.
        self.assertEqual(len(cards), 2)
        self.assertEqual({card_id for card_id, _ in cards}, {shared, only_one})

    def test_a_group_resolves_to_the_cards_of_its_portfolios(self) -> None:
        card = self._card("Nel gruppo", "IE00B4L5Y983", "0P0000N5XS")
        portfolio = self._portfolio("Uno", [card])
        group_id = insert_group(self.user_id, "Insieme", None)
        set_group_members(group_id, [portfolio])

        cards = refresh_orchestrator.resolve_cards(
            RefreshScope(group_ids=[group_id]), self.user_id
        )

        self.assertEqual([card_id for card_id, _ in cards], [card])

    def test_wealth_is_every_real_portfolio_i_have(self) -> None:
        """E i modelli restano fuori: nel patrimonio non ci sono, e scaricarne i
        prezzi da qui sarebbe lavoro che nessuno ha chiesto. Li aggiorna il
        pulsante della loro pagina."""
        first = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")
        second = self._card("Secondo", "IE00BDBRDM35", "0P0000WAHH")
        only_model = self._card("Modello", "IE00B4L5YC18", "0P0000WAHJ")
        self._portfolio("Uno", [first])
        self._portfolio("Due", [second])
        self._portfolio("Modello", [only_model], kind="portfolio")

        cards = refresh_orchestrator.resolve_cards(
            RefreshScope(wealth=True), self.user_id
        )

        self.assertEqual({card_id for card_id, _ in cards}, {first, second})

    def test_another_users_portfolio_resolves_to_nothing(self) -> None:
        """L'isolamento non e' un caso speciale da gestire: e' la conseguenza
        di come si leggono i portafogli."""
        card = self._card("Suo", "IE00B4L5Y983", "0P0000N5XS")
        theirs = self._portfolio("Loro", [card], user_id=self.other_id)

        cards = refresh_orchestrator.resolve_cards(
            RefreshScope(portfolio_ids=[theirs]), self.user_id
        )

        self.assertEqual(cards, [])

    def test_a_portfolio_that_does_not_exist_is_not_an_error(self) -> None:
        cards = refresh_orchestrator.resolve_cards(
            RefreshScope(portfolio_ids=["non-esiste"]), self.user_id
        )

        self.assertEqual(cards, [])


class EventStreamTests(OrchestratorTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.first = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")
        self.second = self._card("Secondo", "IE00BDBRDM35", "0P0000WAHH")
        self.portfolio = self._portfolio("Uno", [self.first, self.second])

    def _fake_refresh(self, **by_card):
        """Sostituisce il download: qui interessa la forma del flusso."""

        def refresh_prices(card_id: str, *, force: bool = False):
            outcome = by_card.get(card_id, _EMPTY_RESPONSE)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        return patch.object(
            refresh_orchestrator.InstrumentCardService,
            "refresh_prices",
            side_effect=refresh_prices,
        )

    def test_the_stream_opens_with_a_total_and_closes_with_a_summary(self) -> None:
        current = last_expected_session().isoformat()
        upsert_prices("morningstar", "0P0000N5XS", [_price(current, 100.0)])
        upsert_prices("morningstar", "0P0000WAHH", [_price(current, 50.0)])

        events = self._run(
            RefreshScope(portfolio_ids=[self.portfolio]), targets=_HISTORY_ONLY
        )

        self.assertEqual(
            events[0],
            {"event": "start", "total": 2, "labels": ["Primo", "Secondo"]},
        )
        self.assertEqual(len(self._items(events)), 2)
        done = self._done(events)
        self.assertEqual(done["event"], "done")
        self.assertEqual(done["summary"]["total"], 2)
        self.assertEqual(done["summary"]["skipped"], 2)

    def test_the_names_are_announced_before_the_work(self) -> None:
        """Chi disegna l'attesa deve poter dire *cosa* sta scaricando mentre lo
        scarica. Con i soli 'item' -- che escono a voce finita -- potrebbe
        nominare al massimo la precedente, e per la prima non avrebbe niente da
        dire: sono i secondi in cui si guarda il banner."""
        card = self._card("Solo", "IE00B4L5Y983", "0P0000N5XS")

        with (
            self._fake_refresh(),
            patch.object(
                refresh_orchestrator.AnalysisService,
                "refresh_history",
                return_value=_one_result("URTH"),
            ),
        ):
            events = self._run(
                RefreshScope(
                    card_ids=[card],
                    symbols=[RefreshSymbol(provider="yahoo", symbol="URTH")],
                ),
                targets=frozenset({"history", "fx"}),
            )

        start = events[0]
        self.assertEqual(start["labels"], ["Solo", "URTH", "Cambi"])
        # L'elenco e' l'ordine di lavorazione, non un insieme: il banner ci
        # indicizza dentro col numero di righe gia' finite.
        self.assertEqual(
            [item["label"] for item in self._items(events)], start["labels"]
        )
        self.assertEqual(start["total"], len(start["labels"]))

    def test_every_item_arrives_before_the_end(self) -> None:
        """E' il punto dello streaming: le righe devono uscire mentre si
        lavora, non tutte insieme alla fine."""
        current = last_expected_session().isoformat()
        upsert_prices("morningstar", "0P0000N5XS", [_price(current, 100.0)])
        upsert_prices("morningstar", "0P0000WAHH", [_price(current, 50.0)])

        stream = refresh_orchestrator.refresh(
            RefreshScope(portfolio_ids=[self.portfolio]),
            user_id=self.user_id,
            targets=_HISTORY_ONLY,
        )

        self.assertEqual(next(stream)["event"], "start")
        self.assertEqual(next(stream)["event"], "item")
        self.assertEqual(next(stream)["event"], "item")
        self.assertEqual(next(stream)["event"], "done")

    def test_the_indexes_count_up(self) -> None:
        current = last_expected_session().isoformat()
        upsert_prices("morningstar", "0P0000N5XS", [_price(current, 100.0)])
        upsert_prices("morningstar", "0P0000WAHH", [_price(current, 50.0)])

        events = self._run(
            RefreshScope(portfolio_ids=[self.portfolio]), targets=_HISTORY_ONLY
        )

        self.assertEqual([item["index"] for item in self._items(events)], [1, 2])

    def test_one_failure_does_not_stop_the_others(self) -> None:
        """Il difetto opposto sarebbe peggiore di quello che c'era: un titolo
        delistato in mezzo al portafoglio bloccherebbe tutti quelli dopo."""
        current = last_expected_session().isoformat()
        upsert_prices("morningstar", "0P0000WAHH", [_price(current, 50.0)])

        with self._fake_refresh(**{self.first: ServiceError("titolo sparito")}):
            events = self._run(
                RefreshScope(portfolio_ids=[self.portfolio]), targets=_HISTORY_ONLY
            )

        by_label = {item["label"]: item for item in self._items(events)}
        self.assertEqual(by_label["Primo"]["status"], "error")
        self.assertEqual(by_label["Primo"]["message"], "titolo sparito")
        # L'altra e' stata comunque lavorata: e' questo il punto.
        self.assertNotEqual(by_label["Secondo"]["status"], "error")
        self.assertEqual(self._done(events)["summary"]["errors"], 1)

    def test_a_broken_card_says_which_one(self) -> None:
        """Il nome, non il card_id: e' quello che si legge nella tabella."""
        with self._fake_refresh(**{self.first: ServiceError("boom")}):
            events = self._run(
                RefreshScope(card_ids=[self.first]), targets=_HISTORY_ONLY
            )

        self.assertEqual(self._items(events)[0]["label"], "Primo")


class LooseSymbolTests(OrchestratorTestCase):
    """Nell'analisi si scrivono anche simboli a mano, senza una scheda dietro."""

    def test_a_loose_symbol_becomes_a_row_of_its_own(self) -> None:
        current = last_expected_session().isoformat()
        upsert_prices("yahoo", "URTH", [_price(current, 100.0)])

        events = self._run(
            RefreshScope(symbols=[RefreshSymbol(provider="yahoo", symbol="URTH")]),
            targets=_HISTORY_ONLY,
        )

        item = self._items(events)[0]
        self.assertEqual(item["kind"], "symbol")
        self.assertEqual(item["label"], "URTH")
        self.assertEqual(item["status"], "skipped")

    def test_the_chosen_listing_travels_with_the_symbol(self) -> None:
        """Un ISIN quotato su otto borse: senza item_range si scarica il primo
        listing, che non e' quello che l'utente ha scelto nella ricerca."""
        with patch(
            "app.services.refresh_orchestrator.AnalysisService.refresh_history"
        ) as refresh_history:
            refresh_history.return_value = _one_result("LU0533033667")
            self._run(
                RefreshScope(
                    symbols=[
                        RefreshSymbol(
                            provider="morningstar",
                            symbol="LU0533033667",
                            item_range=3,
                        )
                    ]
                ),
                targets=_HISTORY_ONLY,
            )

        self.assertEqual(refresh_history.call_args.args[0].item_range, 3)

    def test_cards_and_loose_symbols_travel_together(self) -> None:
        """E' il caso dell'analisi: strumenti sciolti e portafogli, in un colpo."""
        card = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")
        portfolio = self._portfolio("Uno", [card])
        current = last_expected_session().isoformat()
        upsert_prices("morningstar", "0P0000N5XS", [_price(current, 100.0)])
        upsert_prices("yahoo", "URTH", [_price(current, 100.0)])

        events = self._run(
            RefreshScope(
                portfolio_ids=[portfolio],
                symbols=[RefreshSymbol(provider="yahoo", symbol="URTH")],
            ),
            targets=_HISTORY_ONLY,
        )

        self.assertEqual(
            [item["kind"] for item in self._items(events)], ["card", "symbol"]
        )


class FxTargetTests(OrchestratorTestCase):
    def test_fx_is_a_row_like_the_others(self) -> None:
        """Sta qui, e non su un'altra pagina, perche' senza il tasso una
        posizione in dollari resta esclusa dal controvalore *dopo* aver premuto
        un pulsante che dichiara di aver aggiornato i prezzi."""
        events = self._run(RefreshScope(), targets=frozenset({"fx"}))

        item = self._items(events)[0]
        self.assertEqual(item["kind"], "fx")
        # Nessuna scheda in valuta estera: niente da fare, e lo dice.
        self.assertEqual(item["status"], "skipped")

    def test_without_the_fx_target_there_is_no_fx_row(self) -> None:
        events = self._run(RefreshScope(), targets=_HISTORY_ONLY)

        self.assertEqual(self._items(events), [])
        self.assertEqual(events[0]["total"], 0)


class QuoteTargetTests(OrchestratorTestCase):
    def test_a_failed_quote_does_not_turn_the_card_red(self) -> None:
        """La posizione ha comunque un prezzo, e' solo di ieri invece che di
        adesso: chiamarlo errore vorrebbe dire allarmare per una cosa che
        funziona."""
        card = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")
        yesterday = (last_expected_session() - timedelta(days=30)).isoformat()
        upsert_prices("morningstar", "0P0000N5XS", [_price(yesterday, 100.0)])

        with (
            patch("app.services.refresh_orchestrator.refresh_quote") as refresh_quote,
            patch.object(
                refresh_orchestrator.InstrumentCardService, "refresh_prices"
            ) as refresh_prices,
        ):
            refresh_prices.return_value = _EMPTY_RESPONSE
            refresh_quote.return_value = _QuoteOutcome("error", "Yahoo non risponde")
            events = self._run(
                RefreshScope(card_ids=[card]),
                targets=frozenset({"history", "quotes"}),
            )

        item = self._items(events)[0]
        self.assertNotEqual(item["status"], "error")
        self.assertIn("Prezzo corrente non letto", str(item["message"]))


class HoldingsTargetTests(OrchestratorTestCase):
    """Il sottostante e' un pulsante a parte, e si comporta come tale."""

    def _snapshot(
        self,
        card_id: str,
        day: str,
        *,
        rows: int = 3,
        as_of: str | None = "",
    ) -> None:
        """`day` e' quando la si e' scaricata; `as_of` la data che la fonte
        dichiara -- None per le fonti che non la dichiarano."""
        insert_holding_snapshot(
            card_id=card_id,
            snapshot={
                "content_hash": f"hash-{day}",
                "source_type": "morningstar",
                "provider": "mstarpy",
                "source_url": None,
                "source_label": "Morningstar",
                "as_of": day if as_of == "" else as_of,
                "fetched_at": f"{day}T10:00:00+00:00",
                "rows_count": rows,
                "weight_sum": 100.0,
                "currency": "EUR",
                "status": "ok",
                "diagnostics": {},
                "raw_metadata": {},
                "notes": None,
            },
            rows=[
                {
                    "position": index,
                    "name": f"Titolo {index}",
                    "weight_pct": 100.0 / rows,
                }
                for index in range(rows)
            ],
            set_as_selected=True,
        )

    def test_a_card_without_an_underlying_is_skipped_saying_why(self) -> None:
        """Un BTP non ha sottostanti: e' lui il sottostante. Chiederli a
        Morningstar sarebbe una chiamata destinata a fallire."""
        card = str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0005441883",
                    "primary_identifier_type": "isin",
                    "instrument_type": "bond",
                    "isin": "IT0005441883",
                    "name": "BTP 2037",
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )

        events = self._run(
            RefreshScope(card_ids=[card]), targets=frozenset({"holdings"})
        )

        item = self._items(events)[0]
        self.assertEqual(item["status"], "skipped")
        self.assertIn("Non ha sottostanti", str(item["message"]))

    def test_a_snapshot_of_yesterday_is_not_asked_again(self) -> None:
        card = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")
        self._snapshot(card, (date.today() - timedelta(days=1)).isoformat())

        with patch.object(
            holding_snapshots.HoldingSnapshotService, "refresh"
        ) as refresh:
            events = self._run(
                RefreshScope(card_ids=[card]), targets=frozenset({"holdings"})
            )

        refresh.assert_not_called()
        item = self._items(events)[0]
        self.assertEqual(item["status"], "skipped")
        self.assertIn("giorni", str(item["message"]))

    def test_a_snapshot_without_as_of_still_shows_a_date(self) -> None:
        """Non tutte le fonti dichiarano la data della composizione. Senza
        ripiego la riga diceva "composizione di 7 giorni" con la colonna della
        data vuota: due affermazioni sullo stesso fatto, una finta."""
        card = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        self._snapshot(card, yesterday, as_of=None)

        events = self._run(
            RefreshScope(card_ids=[card]), targets=frozenset({"holdings"})
        )

        self.assertEqual(self._items(events)[0]["last_date"], yesterday)

    def test_a_snapshot_of_two_months_ago_is(self) -> None:
        card = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")
        self._snapshot(card, (date.today() - timedelta(days=60)).isoformat())

        with patch.object(
            holding_snapshots.HoldingSnapshotService, "refresh"
        ) as refresh:
            refresh.return_value = _snapshot_result(rows=1500)
            events = self._run(
                RefreshScope(card_ids=[card]), targets=frozenset({"holdings"})
            )

        refresh.assert_called_once()
        item = self._items(events)[0]
        self.assertEqual(item["status"], "updated")
        self.assertEqual(item["new_rows"], 1500)

    def test_force_takes_them_all(self) -> None:
        card = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")
        self._snapshot(card, date.today().isoformat())

        with patch.object(
            holding_snapshots.HoldingSnapshotService, "refresh"
        ) as refresh:
            refresh.return_value = _snapshot_result(rows=10)
            events = self._run(
                RefreshScope(card_ids=[card]),
                targets=frozenset({"holdings"}),
                force=True,
            )

        refresh.assert_called_once()
        self.assertEqual(self._items(events)[0]["status"], "updated")

    def test_the_same_composition_again_is_not_an_update(self) -> None:
        card = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")

        with patch.object(
            holding_snapshots.HoldingSnapshotService, "refresh"
        ) as refresh:
            refresh.return_value = _snapshot_result(rows=1500, unchanged=True)
            events = self._run(
                RefreshScope(card_ids=[card]), targets=frozenset({"holdings"})
            )

        item = self._items(events)[0]
        self.assertEqual(item["status"], "unchanged")
        self.assertIn("invariata", str(item["message"]))

    def test_a_broken_source_is_an_error_on_that_row_only(self) -> None:
        first = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")
        second = self._card("Secondo", "IE00BDBRDM35", "0P0000WAHH")

        def refresh(card_id: str, payload):
            if card_id == first:
                raise ServiceError("Morningstar non risponde")
            return _snapshot_result(rows=5)

        with patch.object(
            holding_snapshots.HoldingSnapshotService,
            "refresh",
            side_effect=refresh,
        ):
            events = self._run(
                RefreshScope(card_ids=[first, second]),
                targets=frozenset({"holdings"}),
            )

        by_label = {item["label"]: item for item in self._items(events)}
        self.assertEqual(by_label["Primo"]["status"], "error")
        self.assertEqual(by_label["Secondo"]["status"], "updated")

    def test_holdings_alone_do_not_touch_the_prices(self) -> None:
        """E' il senso del pulsante a parte: chi chiede i sottostanti non sta
        chiedendo di riscaricare dodici serie storiche."""
        card = self._card("Primo", "IE00B4L5Y983", "0P0000N5XS")

        with (
            patch.object(
                refresh_orchestrator.InstrumentCardService, "refresh_prices"
            ) as refresh_prices,
            patch.object(
                holding_snapshots.HoldingSnapshotService, "refresh"
            ) as refresh,
        ):
            refresh.return_value = _snapshot_result(rows=5)
            self._run(RefreshScope(card_ids=[card]), targets=frozenset({"holdings"}))

        refresh_prices.assert_not_called()


def _snapshot_result(*, rows: int, unchanged: bool = False) -> HoldingSnapshot:
    return HoldingSnapshot(
        id="snap",
        card_id="card",
        source_type="morningstar",
        as_of=date.today().isoformat(),
        fetched_at=f"{date.today().isoformat()}T10:00:00+00:00",
        rows_count=rows,
        unchanged=unchanged,
    )


class _QuoteOutcome:
    def __init__(self, status: str, message: str) -> None:
        self.status = status
        self.message = message
        self.route = None
        self.price = None


class _EmptyResponse:
    results: ClassVar[list] = []
    provider = "morningstar"
    start_date = date(2026, 1, 1)
    end_date = date(2026, 1, 1)
    cache: ClassVar[dict] = {}


_EMPTY_RESPONSE = _EmptyResponse()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
