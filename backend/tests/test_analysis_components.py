"""Le posizioni di un portafoglio mostrate come serie a se', e il loro contributo.

La domanda che questi test pongono e' sempre la stessa: **la somma dei contributi
fa il rendimento del portafoglio?** Se non torna, uno dei due numeri e' sbagliato e
non si sa quale. La formula facile -- peso x rendimento della posizione -- non torna
appena si ribilancia, perche' il ribilanciamento sposta valore fra le posizioni: e'
esattamente l'errore che il calcolo per quote esiste per evitare, quindi va provato
su tutti i ribilanciamenti, non solo su quello di comodo.
"""

from __future__ import annotations

import unittest
from datetime import date
from unittest.mock import patch

import _temp
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.db.users import insert_user
from app.schemas.market import AnalysisPortfolioInput, AnalysisRequest
from app.schemas.portfolio import PortfolioCreateRequest, PortfolioPositionInput
from app.services.errors import MarketDataError
from app.services.market_data import AnalysisService
from app.services.portfolios import PortfolioService


class ComponentAnalysisTests(_temp.IsolatedDataTestCase):
    temp_name = "components"

    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.portfolio_service = PortfolioService()
        self.analysis_service = AnalysisService()

        # Due schede che si muovono in modo diverso: se salissero insieme, il
        # ribilanciamento non sposterebbe niente e il test non proverebbe nulla.
        self.card_a = self._card_with_prices(
            "IE00B4L5Y983", "World", lambda day: 100.0 + 4.0 * day
        )
        self.card_b = self._card_with_prices(
            "IE00B3RBWM25", "Aggregate", lambda day: 50.0 - 0.5 * day
        )

    def _card_with_prices(self, isin: str, name: str, price_for_day) -> str:
        card = insert_instrument_card(
            {
                "primary_identifier": isin,
                "primary_identifier_type": "isin",
                "isin": isin,
                "name": name,
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        upsert_prices(
            "morningstar",
            isin,
            [
                {
                    "trade_date": f"2024-01-{day:02d}",
                    "open": None,
                    "high": None,
                    "low": None,
                    "close": price_for_day(day),
                    "adj_close": price_for_day(day),
                    "volume": None,
                    "fetched_at": "2024-02-01T00:00:00+00:00",
                }
                for day in range(1, 21)
            ],
        )
        return str(card["id"])

    def _weight_portfolio(self, name: str, rebalancing: str) -> str:
        created = self.portfolio_service.create(
            self.user_id,
            PortfolioCreateRequest(
                name=name,
                kind="benchmark",
                allocation_mode="weight",
                rebalancing=rebalancing,  # type: ignore[arg-type]
                positions=[
                    PortfolioPositionInput(card_id=self.card_a, weight_pct=60),
                    PortfolioPositionInput(card_id=self.card_b, weight_pct=40),
                ],
            ),
        )
        return created.id

    def _shares_portfolio(self, name: str) -> str:
        created = self.portfolio_service.create(
            self.user_id,
            PortfolioCreateRequest(
                name=name,
                kind="portfolio",
                allocation_mode="shares",
                positions=[
                    PortfolioPositionInput(card_id=self.card_a, shares=3),
                    PortfolioPositionInput(card_id=self.card_b, shares=7),
                ],
            ),
        )
        return created.id

    def _analyse(self, portfolio_id: str, *, include_components: bool):
        return self.analysis_service.build_analysis(
            AnalysisRequest(
                portfolios=[
                    AnalysisPortfolioInput(
                        portfolio_id=portfolio_id,
                        include_components=include_components,
                    )
                ],
                start_date=date(2024, 1, 1),
                end_date=date(2024, 1, 31),
                rolling_window_value=2,
                rolling_window_unit="day",
            ),
            user_id=self.user_id,
        )

    # ------------------------------------------------------------------
    # Additivita': la proprieta' che rende il contributo una misura

    def _assert_contributions_add_up(self, portfolio_id: str, name: str) -> None:
        response = self._analyse(portfolio_id, include_components=True)
        components = [item for item in response.instruments if item.parent_key == name]
        self.assertEqual(len(components), 2, "attese due posizioni")

        total_contribution = sum(item.contribution_pct or 0.0 for item in components)
        portfolio_return = next(
            metric["total_return_pct"]
            for metric in response.metrics
            if metric["symbol"] == name
        )
        self.assertAlmostEqual(total_contribution, float(portfolio_return), places=2)

    def test_contributions_add_up_with_daily_rebalancing(self) -> None:
        self._assert_contributions_add_up(
            self._weight_portfolio("Giornaliero", "daily"), "Giornaliero"
        )

    def test_contributions_add_up_without_rebalancing(self) -> None:
        self._assert_contributions_add_up(
            self._weight_portfolio("BuyHold", "none"), "BuyHold"
        )

    def test_contributions_add_up_with_monthly_rebalancing(self) -> None:
        self._assert_contributions_add_up(
            self._weight_portfolio("Mensile", "monthly"), "Mensile"
        )

    def test_contributions_add_up_in_shares_mode(self) -> None:
        self._assert_contributions_add_up(self._shares_portfolio("A quote"), "A quote")

    def test_naive_formula_would_not_add_up(self) -> None:
        """Il controllo del controllo: peso x rendimento *non* torna, col ribilanciamento.

        Serve a provare che il test precedente misura qualcosa. Se anche la formula
        ingenua tornasse, l'additivita' sarebbe un caso fortunato dei dati di prova e
        non la conseguenza del calcolo per quote.
        """
        response = self._analyse(
            self._weight_portfolio("Giornaliero", "daily"), include_components=True
        )
        returns = {
            str(metric["symbol"]): float(metric["total_return_pct"] or 0.0)
            for metric in response.metrics
        }
        components = [
            item for item in response.instruments if item.parent_key == "Giornaliero"
        ]
        naive = sum(
            (item.weight_pct or 0.0) / 100.0 * returns[item.analysis_key or ""]
            for item in components
        )
        self.assertNotAlmostEqual(naive, returns["Giornaliero"], places=2)

    # ------------------------------------------------------------------
    # Contratto ed effetti collaterali

    def test_components_are_absent_unless_requested(self) -> None:
        response = self._analyse(
            self._weight_portfolio("Solo", "daily"), include_components=False
        )

        self.assertEqual(response.requested_symbols, ["Solo"])
        self.assertTrue(
            all(item.parent_key is None for item in response.instruments),
            "senza include_components la risposta non deve cambiare",
        )

    def test_components_carry_their_own_price_series(self) -> None:
        response = self._analyse(
            self._weight_portfolio("Modello", "daily"), include_components=True
        )
        component = next(
            item
            for item in response.instruments
            if item.parent_key == "Modello" and item.display_name == "World"
        )

        self.assertEqual(component.quote_type, "Componente")
        self.assertEqual(component.currency, "EUR")
        self.assertAlmostEqual(component.weight_pct or 0.0, 60.0, places=4)
        # La curva del componente e' il prezzo della scheda, non il suo controvalore
        # dentro il portafoglio: "com'e' andata" e "quanto ha contribuito" sono due
        # domande diverse. World va da 104 a 180: +73,08%.
        world_return = next(
            float(metric["total_return_pct"])
            for metric in response.metrics
            if metric["symbol"] == component.analysis_key
        )
        self.assertAlmostEqual(world_return, (180.0 / 104.0 - 1.0) * 100.0, places=2)

    def test_component_keys_stay_unique(self) -> None:
        response = self._analyse(
            self._weight_portfolio("Modello", "daily"), include_components=True
        )
        keys = response.requested_symbols

        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(keys), 3)  # il portafoglio piu' le sue due posizioni

    def test_a_switched_off_position_leaves_the_analysis(self) -> None:
        """Spegnere una posizione cambia davvero la curva, non solo la tabella.

        Con la seconda spenta il modello 60/40 e' World al 100%: se la serie del
        portafoglio non coincide con quella della sola scheda accesa, il peso
        della posizione spenta e' finito comunque nel calcolo.
        """
        created = self.portfolio_service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Con una spenta",
                kind="benchmark",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(card_id=self.card_a, weight_pct=60),
                    PortfolioPositionInput(
                        card_id=self.card_b, weight_pct=40, enabled=False
                    ),
                ],
            ),
        )

        response = self._analyse(created.id, include_components=True)

        components = [
            item for item in response.instruments if item.parent_key == "Con una spenta"
        ]
        self.assertEqual([item.display_name for item in components], ["World"])
        self.assertAlmostEqual(components[0].weight_pct or 0.0, 100.0, places=4)
        # World va da 104 a 180: il portafoglio, rimasto solo con lui, fa lo stesso.
        portfolio_return = next(
            float(metric["total_return_pct"])
            for metric in response.metrics
            if metric["symbol"] == "Con una spenta"
        )
        self.assertAlmostEqual(
            portfolio_return, (180.0 / 104.0 - 1.0) * 100.0, places=2
        )

    def test_a_portfolio_with_everything_off_says_so(self) -> None:
        created = self.portfolio_service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Tutto spento",
                kind="benchmark",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(
                        card_id=self.card_a, weight_pct=100, enabled=False
                    ),
                ],
            ),
        )

        with self.assertRaisesRegex(MarketDataError, "spente"):
            self._analyse(created.id, include_components=False)

    def test_too_many_series_is_refused_with_a_reason(self) -> None:
        cards = [
            PortfolioPositionInput(card_id=self.card_a, weight_pct=50),
            PortfolioPositionInput(card_id=self.card_b, weight_pct=50),
        ]
        portfolios = [
            self.portfolio_service.create(
                self.user_id,
                PortfolioCreateRequest(
                    name=f"Modello {index}",
                    kind="benchmark",
                    allocation_mode="weight",
                    positions=cards,
                ),
            ).id
            for index in range(6)
        ]
        # 6 portafogli x (1 + 2 posizioni) = 18 serie: sotto il tetto. Il tetto vero
        # si tocca con portafogli piu' grandi; qui si prova che il conteggio esiste e
        # che sotto soglia non da' fastidio.
        response = self.analysis_service.build_analysis(
            AnalysisRequest(
                portfolios=[
                    AnalysisPortfolioInput(
                        portfolio_id=portfolio_id, include_components=True
                    )
                    for portfolio_id in portfolios
                ],
                start_date=date(2024, 1, 1),
                end_date=date(2024, 1, 31),
                rolling_window_value=2,
                rolling_window_unit="day",
            ),
            user_id=self.user_id,
        )
        self.assertEqual(len(response.requested_symbols), 18)

        with patch("app.services.market_data._MAX_SERIES", 10):
            with self.assertRaisesRegex(MarketDataError, "non si legge"):
                self.analysis_service.build_analysis(
                    AnalysisRequest(
                        portfolios=[
                            AnalysisPortfolioInput(
                                portfolio_id=portfolio_id, include_components=True
                            )
                            for portfolio_id in portfolios
                        ],
                        start_date=date(2024, 1, 1),
                        end_date=date(2024, 1, 31),
                        rolling_window_value=2,
                        rolling_window_unit="day",
                    ),
                    user_id=self.user_id,
                )

    # ------------------------------------------------------------------
    # Da dove viene il risultato, senza dover mostrare le posizioni

    def test_contributions_come_without_the_component_series(self) -> None:
        response = self._analyse(
            self._weight_portfolio("Annuale", "yearly"), include_components=False
        )
        summary = response.instruments[0]
        self.assertEqual(summary.portfolio_kind, "benchmark")
        self.assertEqual(len(summary.contributions or []), 2)
        total = sum(
            item.contribution_pct or 0.0 for item in summary.contributions or []
        )
        portfolio_return = float(response.metrics[0]["total_return_pct"])
        self.assertAlmostEqual(total, portfolio_return, places=2)
        world = next(
            item for item in summary.contributions or [] if item.name == "World"
        )
        self.assertEqual(world.card_id, self.card_a)
        self.assertAlmostEqual(
            world.return_pct or 0.0, (180.0 / 104.0 - 1.0) * 100.0, places=2
        )

    def test_a_real_portfolio_enters_with_its_twr(self) -> None:
        from app.schemas.portfolio import PortfolioCreateRequest as Create
        from app.schemas.transactions import TransactionCreateRequest
        from app.services.real_portfolios import RealPortfolioService

        real_id = self.portfolio_service.create(
            self.user_id, Create(name="Reale", kind="real")
        ).id
        real = RealPortfolioService()
        # Un acquisto il 5 e un secondo il 12: il TWR non deve risentirne, e la
        # curva parte dal primo acquisto.
        for day, quantity in ((5, 10.0), (12, 10.0)):
            real.create_transaction(
                self.user_id,
                real_id,
                TransactionCreateRequest(
                    card_id=self.card_a,
                    type="buy",
                    trade_date=date(2024, 1, day),
                    quantity=quantity,
                    price=100.0 + 4.0 * day,
                ),
            )
        response = self._analyse(real_id, include_components=False)
        summary = response.instruments[0]
        self.assertEqual(summary.portfolio_kind, "real")
        self.assertEqual(summary.quote_type, "Portafoglio reale")
        self.assertEqual(summary.first_date, date(2024, 1, 5))
        # Con le sole compere al prezzo di chiusura il TWR e' il rendimento della
        # scheda dal primo acquisto: da 120 a 180.
        total = float(response.metrics[0]["total_return_pct"])
        self.assertAlmostEqual(total, 50.0, places=1)
        contribution = (summary.contributions or [])[0]
        self.assertEqual(contribution.card_id, self.card_a)
        # 10 quote da 120 a 180 e 10 da 148 a 180: 600 + 320 euro.
        self.assertAlmostEqual(contribution.contribution_eur or 0.0, 920.0, places=1)
        self.assertIsNone(contribution.contribution_pct)


if __name__ == "__main__":
    unittest.main()
