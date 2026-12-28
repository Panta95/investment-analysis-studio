from __future__ import annotations

import json
import unittest
from datetime import date
from unittest.mock import patch

import _temp
from app.core.config import settings
from app.db.cache import upsert_prices
from app.db.instrument_cards import insert_instrument_card
from app.db.portfolios import get_portfolio
from app.db.schema import init_db
from app.db.users import insert_user
from app.schemas.instrument_card import (
    InstrumentCardCreateRequest,
    InstrumentCardUpdateRequest,
)
from app.schemas.market import (
    AnalysisInstrumentInput,
    AnalysisPortfolioInput,
    AnalysisRequest,
    MaxStartRequest,
)
from app.schemas.portfolio import PortfolioCreateRequest, PortfolioPositionInput
from app.services.errors import MarketDataError
from app.services.instrument_cards import (
    InstrumentCardError,
    InstrumentCardService,
    _guess_total_return,
)
from app.services.market_data import AnalysisService
from app.services.morningstar_session import morningstar_session_cache_info
from app.services.portfolios import PortfolioService

FAKE_YAHOO_PROFILE = {
    "name": "S&P 500 Total Return",
    "currency": "USD",
    "exchange": "SNP",
    "quote_type": "INDEX",
    "raw": {"symbol": "^SP500TR", "quoteType": "INDEX"},
}


class IsolatedDbTestCase(_temp.IsolatedDataTestCase):
    temp_name = "index"


FAKE_STOCK_PROFILE = {
    "name": "UniCredit S.p.A.",
    "currency": "EUR",
    "exchange": "Milan",
    "quote_type": "EQUITY",
    "sector": "Financial Services",
    "country": "Italy",
    "raw": {"symbol": "UCG.MI", "quoteType": "EQUITY"},
}


class StockCardIsinTests(IsolatedDbTestCase):
    """L'ISIN e' obbligatorio anche per le azioni.

    Era facoltativo, e una scheda azione senza ISIN non si riconciliava con
    l'estratto conto ne' si ritrovava cercando per ISIN.
    """

    def _create_stock_card(self, **overrides):
        payload = InstrumentCardCreateRequest(
            primary_identifier=overrides.pop("primary_identifier", "IT0005239360"),
            primary_identifier_type=overrides.pop("primary_identifier_type", "isin"),
            instrument_type="stock",
            yahoo_symbol="ucg.mi",
            morningstar_item_range=0,
            **overrides,
        )
        with patch(
            "app.services.instrument_cards.fetch_yahoo_profile",
            return_value=FAKE_STOCK_PROFILE,
        ):
            return InstrumentCardService().create(payload)

    def test_create_stock_card_requires_isin(self) -> None:
        with self.assertRaisesRegex(InstrumentCardError, "ISIN"):
            self._create_stock_card(
                primary_identifier="UCG.MI",
                primary_identifier_type="ticker",
            )

    def test_create_stock_card_anchors_to_the_isin(self) -> None:
        card = self._create_stock_card(isin="IT0005239360")
        self.assertEqual(card.instrument_type, "stock")
        self.assertEqual(card.isin, "IT0005239360")
        self.assertEqual(card.primary_identifier, "IT0005239360")
        self.assertEqual(card.primary_identifier_type, "isin")
        self.assertEqual(card.yahoo_symbol, "UCG.MI")
        self.assertEqual(card.status, "active")


class IndexCardTests(IsolatedDbTestCase):
    def _create_index_card(self, **overrides):
        payload = InstrumentCardCreateRequest(
            primary_identifier="^SP500TR",
            primary_identifier_type="ticker",
            instrument_type="index",
            yahoo_symbol="^sp500tr",
            morningstar_item_range=0,
            **overrides,
        )
        with patch(
            "app.services.instrument_cards.fetch_yahoo_profile",
            return_value=FAKE_YAHOO_PROFILE,
        ):
            return InstrumentCardService().create(payload)

    def test_create_index_card_without_isin(self) -> None:
        card = self._create_index_card()
        self.assertEqual(card.instrument_type, "index")
        self.assertEqual(card.yahoo_symbol, "^SP500TR")
        self.assertEqual(card.primary_identifier, "^SP500TR")
        self.assertEqual(card.primary_identifier_type, "ticker")
        self.assertIsNone(card.isin)
        self.assertEqual(card.name, "S&P 500 Total Return")
        self.assertEqual(card.currency, "USD")
        self.assertEqual(card.status, "active")
        # Total return dedotto dal nome Yahoo.
        self.assertTrue(card.total_return)

    def test_create_index_card_respects_explicit_total_return(self) -> None:
        card = self._create_index_card(total_return=False)
        self.assertFalse(card.total_return)

    def test_create_index_card_requires_symbol(self) -> None:
        payload = InstrumentCardCreateRequest(
            primary_identifier="  ",
            instrument_type="index",
            morningstar_item_range=0,
        )
        with patch(
            "app.services.instrument_cards.fetch_yahoo_profile",
            return_value=FAKE_YAHOO_PROFILE,
        ):
            with self.assertRaises(InstrumentCardError):
                InstrumentCardService().create(payload)

    def test_update_yahoo_symbol_syncs_primary_identifier(self) -> None:
        card = self._create_index_card()
        updated = InstrumentCardService().update(
            card.id,
            InstrumentCardUpdateRequest(yahoo_symbol="^gspc"),
        )
        self.assertEqual(updated.yahoo_symbol, "^GSPC")
        self.assertEqual(updated.primary_identifier, "^GSPC")
        self.assertEqual(updated.primary_identifier_type, "ticker")

    def test_description_is_persisted(self) -> None:
        card = self._create_index_card(description="Indice azionario USA.")
        self.assertEqual(card.description, "Indice azionario USA.")
        updated = InstrumentCardService().update(
            card.id,
            InstrumentCardUpdateRequest(description="Aggiornata."),
        )
        self.assertEqual(updated.description, "Aggiornata.")

    def test_guess_total_return(self) -> None:
        self.assertTrue(_guess_total_return("FTSE MIB Total Return"))
        self.assertTrue(_guess_total_return("S&P 500 TR"))
        self.assertFalse(_guess_total_return("S&P 500 Price Return"))
        self.assertIsNone(_guess_total_return("S&P 500"))


class BenchmarkPortfolioTests(IsolatedDbTestCase):
    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.service = PortfolioService()

    def test_benchmark_forces_weight_mode(self) -> None:
        created = self.service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="60/40", kind="benchmark", allocation_mode="shares"
            ),
        )
        self.assertEqual(created.kind, "benchmark")
        self.assertEqual(created.allocation_mode, "weight")

    def test_list_filters_by_kind(self) -> None:
        self.service.create(self.user_id, PortfolioCreateRequest(name="Reale"))
        self.service.create(
            self.user_id,
            PortfolioCreateRequest(name="Benchmark", kind="benchmark"),
        )
        benchmarks = self.service.list(self.user_id, kind="benchmark")
        self.assertEqual([item.name for item in benchmarks.results], ["Benchmark"])
        everything = self.service.list(self.user_id)
        self.assertEqual(everything.total, 2)


class CompositeAnalysisTests(IsolatedDbTestCase):
    def setUp(self) -> None:
        super().setUp()
        user = insert_user(username="tester", password_hash="x", role="admin")
        self.user_id = str(user["id"])
        self.portfolio_service = PortfolioService()
        self.analysis_service = AnalysisService()

        self.card_a = self._card_with_prices("IE00B4L5Y983", "World", base_price=100.0)
        self.card_b = self._card_with_prices(
            "IE00B3RBWM25", "All World", base_price=50.0
        )

    def _card_with_prices(
        self, isin: str, name: str, base_price: float, currency: str = "EUR"
    ) -> str:
        card = insert_instrument_card(
            {
                "primary_identifier": isin,
                "primary_identifier_type": "isin",
                "isin": isin,
                "name": name,
                "currency": currency,
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        rows = [
            {
                "trade_date": f"2024-01-{day:02d}",
                "open": None,
                "high": None,
                "low": None,
                "close": base_price + day,
                "adj_close": base_price + day,
                "volume": None,
                "fetched_at": "2024-02-01T00:00:00+00:00",
            }
            for day in range(1, 11)
        ]
        upsert_prices("morningstar", isin, rows)
        return str(card["id"])

    def _create_benchmark(self) -> str:
        created = self.portfolio_service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="60/40",
                kind="benchmark",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(card_id=self.card_a, weight_pct=60),
                    PortfolioPositionInput(card_id=self.card_b, weight_pct=40),
                ],
            ),
        )
        return created.id

    def test_analysis_with_composite_only(self) -> None:
        portfolio_id = self._create_benchmark()
        response = self.analysis_service.build_analysis(
            AnalysisRequest(
                portfolios=[AnalysisPortfolioInput(portfolio_id=portfolio_id)],
                start_date=date(2024, 1, 1),
                end_date=date(2024, 1, 31),
                rolling_window_value=2,
                rolling_window_unit="day",
            ),
            user_id=self.user_id,
        )
        self.assertEqual(response.provider, "composite")
        self.assertIn("60/40", response.requested_symbols)
        composite = next(
            item for item in response.instruments if item.provider == "composite"
        )
        self.assertEqual(composite.quote_type, "Benchmark")
        self.assertEqual(composite.observations, 10)
        self.assertTrue(response.normalized_series)

    def test_analysis_mixed_instruments_and_composite(self) -> None:
        portfolio_id = self._create_benchmark()
        response = self.analysis_service.build_analysis(
            AnalysisRequest(
                instruments=[
                    AnalysisInstrumentInput(
                        provider="morningstar", symbol="IE00B4L5Y983"
                    )
                ],
                portfolios=[AnalysisPortfolioInput(portfolio_id=portfolio_id)],
                start_date=date(2024, 1, 1),
                end_date=date(2024, 1, 31),
                rolling_window_value=2,
                rolling_window_unit="day",
            ),
            user_id=self.user_id,
        )
        self.assertEqual(response.provider, "mixed")
        self.assertEqual(len(response.instruments), 2)
        self.assertEqual(len(response.correlation_matrix), 2)

    def test_composite_requires_weights(self) -> None:
        created = self.portfolio_service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Senza pesi",
                kind="benchmark",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=self.card_a)],
            ),
        )
        with self.assertRaises(MarketDataError):
            self.analysis_service.build_analysis(
                AnalysisRequest(
                    portfolios=[AnalysisPortfolioInput(portfolio_id=created.id)],
                    start_date=date(2024, 1, 1),
                    end_date=date(2024, 1, 31),
                    rolling_window_value=2,
                    rolling_window_unit="day",
                ),
                user_id=self.user_id,
            )

    def _create_benchmark_with_rebalancing(self, name: str, rebalancing: str) -> str:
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

    def _composite_series_values(self, portfolio_id: str, key: str) -> list[float]:
        response = self.analysis_service.build_analysis(
            AnalysisRequest(
                portfolios=[AnalysisPortfolioInput(portfolio_id=portfolio_id)],
                start_date=date(2024, 1, 1),
                end_date=date(2024, 1, 31),
                rolling_window_value=2,
                rolling_window_unit="day",
            ),
            user_id=self.user_id,
        )
        return [
            float(row[key])
            for row in response.normalized_series
            if row.get(key) is not None
        ]

    def test_rebalancing_none_differs_from_daily(self) -> None:
        daily_id = self._create_benchmark_with_rebalancing("Daily", "daily")
        none_id = self._create_benchmark_with_rebalancing("BuyHold", "none")

        daily_values = self._composite_series_values(daily_id, "Daily")
        none_values = self._composite_series_values(none_id, "BuyHold")

        self.assertEqual(len(daily_values), len(none_values))
        self.assertEqual(daily_values[0], 100.0)
        self.assertEqual(none_values[0], 100.0)
        # Le due serie partono uguali ma con rendimenti diversi tra le posizioni
        # devono divergere nel tempo.
        self.assertNotEqual(daily_values[-1], none_values[-1])

    def test_buy_and_hold_matches_manual_computation(self) -> None:
        none_id = self._create_benchmark_with_rebalancing("Manuale", "none")
        values = self._composite_series_values(none_id, "Manuale")

        # Prezzi: A = 100+g, B = 50+g (g = 1..10). Quote iniziali fissate al
        # giorno 1: 60/101 e 40/51 per 100 di valore.
        shares_a = 60.0 / 101.0
        shares_b = 40.0 / 51.0
        expected_last = shares_a * 110.0 + shares_b * 60.0
        self.assertAlmostEqual(values[-1], expected_last, places=2)

    def test_monthly_rebalancing_accepted(self) -> None:
        monthly_id = self._create_benchmark_with_rebalancing("Mensile", "monthly")
        values = self._composite_series_values(monthly_id, "Mensile")
        self.assertEqual(len(values), 10)
        # Su un solo mese il ribilanciamento mensile equivale al buy-and-hold.
        none_id = self._create_benchmark_with_rebalancing("BH2", "none")
        none_values = self._composite_series_values(none_id, "BH2")
        for left, right in zip(values, none_values, strict=True):
            self.assertAlmostEqual(left, right, places=6)

    def test_max_start_with_composite(self) -> None:
        portfolio_id = self._create_benchmark()
        response = self.analysis_service.resolve_max_start(
            MaxStartRequest(
                portfolios=[AnalysisPortfolioInput(portfolio_id=portfolio_id)],
                end_date=date(2024, 1, 31),
                strategy="newest",
            ),
            user_id=self.user_id,
        )
        self.assertEqual(response.start_date, date(2024, 1, 1))

    def _seed_fx(self, currency: str, rate_for_day) -> None:
        rows = [
            {
                "trade_date": f"2024-01-{day:02d}",
                "open": None,
                "high": None,
                "low": None,
                "close": rate_for_day(day),
                "adj_close": rate_for_day(day),
                "volume": None,
                "fetched_at": "2024-02-01T00:00:00+00:00",
            }
            for day in range(1, 11)
        ]
        upsert_prices("yahoo", f"{currency}EUR=X", rows)

    def _composite_frame(self, portfolio_id: str):
        portfolio = get_portfolio(portfolio_id, user_id=self.user_id)
        assert portfolio is not None
        return self.analysis_service._build_composite_series(
            portfolio,
            analysis_key="X",
            start_date=date(2024, 1, 1),
            end_date=date(2024, 1, 31),
        )

    def test_composite_shares_converted_to_eur(self) -> None:
        usd_card = self._card_with_prices(
            "US0000000001", "USD fund", base_price=200.0, currency="USD"
        )
        self._seed_fx("USD", lambda day: 1.2)
        created = self.portfolio_service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="EUR+USD",
                kind="portfolio",
                allocation_mode="shares",
                positions=[
                    PortfolioPositionInput(card_id=self.card_a, shares=1),
                    PortfolioPositionInput(card_id=usd_card, shares=1),
                ],
            ),
        )
        frame, summary, _ = self._composite_frame(created.id)
        self.assertEqual(summary.currency, "EUR")
        prices = list(frame["price"])
        # A (EUR) = 100+g ; USD = (200+g) convertito a 1.2 EUR/USD.
        expected = [(100 + g) + (200 + g) * 1.2 for g in range(1, 11)]
        self.assertEqual(len(prices), 10)
        for got, exp in zip(prices, expected, strict=True):
            self.assertAlmostEqual(got, exp, places=6)

    def test_composite_missing_fx_raises(self) -> None:
        usd_card = self._card_with_prices(
            "US0000000002", "USD only", base_price=200.0, currency="USD"
        )
        created = self.portfolio_service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="Solo USD",
                kind="portfolio",
                allocation_mode="shares",
                positions=[PortfolioPositionInput(card_id=usd_card, shares=1)],
            ),
        )
        with self.assertRaises(MarketDataError):
            self._composite_frame(created.id)

    def test_weight_index_reflects_fx(self) -> None:
        # Modalita' weight: l'indice base 100 su una posizione USD con cambio
        # variabile deve coincidere con lo stesso indice su una posizione i cui
        # prezzi sono gia' i controvalori in euro (prezzo_usd * cambio).
        def rate(day: int) -> float:
            return 1.0 + day * 0.01

        usd_card = self._card_with_prices(
            "US0000000003", "USD w", base_price=200.0, currency="USD"
        )
        self._seed_fx("USD", rate)

        eur_equiv = insert_instrument_card(
            {
                "primary_identifier": "IE00EQUIV0001",
                "primary_identifier_type": "isin",
                "isin": "IE00EQUIV0001",
                "name": "EUR equiv",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        eur_rows = [
            {
                "trade_date": f"2024-01-{day:02d}",
                "open": None,
                "high": None,
                "low": None,
                "close": (200.0 + day) * rate(day),
                "adj_close": (200.0 + day) * rate(day),
                "volume": None,
                "fetched_at": "2024-02-01T00:00:00+00:00",
            }
            for day in range(1, 11)
        ]
        upsert_prices("morningstar", "IE00EQUIV0001", eur_rows)

        usd_weight = self.portfolio_service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="USD weight",
                kind="benchmark",
                allocation_mode="weight",
                positions=[PortfolioPositionInput(card_id=usd_card, weight_pct=100)],
            ),
        )
        eur_weight = self.portfolio_service.create(
            self.user_id,
            PortfolioCreateRequest(
                name="EUR weight",
                kind="benchmark",
                allocation_mode="weight",
                positions=[
                    PortfolioPositionInput(card_id=str(eur_equiv["id"]), weight_pct=100)
                ],
            ),
        )
        usd_prices = list(self._composite_frame(usd_weight.id)[0]["price"])
        eur_prices = list(self._composite_frame(eur_weight.id)[0]["price"])
        self.assertEqual(len(usd_prices), 10)
        for got, exp in zip(usd_prices, eur_prices, strict=True):
            self.assertAlmostEqual(got, exp, places=6)


class SchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.test_dir = _temp.isolate(self, "index", init=False)

    def test_fresh_schema_supports_index_cards_without_isin(self) -> None:
        init_db()

        from app.db.instrument_cards import insert_instrument_card as insert_card

        # Una scheda indice non ha ISIN: lo schema deve accettarla.
        index_card = insert_card(
            {
                "primary_identifier": "^GSPC",
                "primary_identifier_type": "ticker",
                "instrument_type": "index",
                "yahoo_symbol": "^GSPC",
                "isin": None,
                "name": "S&P 500",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        self.assertIsNone(index_card["isin"])


class MorningstarSessionInfoTests(IsolatedDbTestCase):
    def test_missing_cache(self) -> None:
        info = morningstar_session_cache_info()
        self.assertEqual(info["status"], "missing")

    def test_valid_cache(self) -> None:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        cache_path = settings.data_dir / "morningstar_session_cache.json"
        cache_path.write_text(
            json.dumps(
                {
                    "created_at_utc": "2999-01-01T00:00:00+00:00",
                    "headers": {"User-Agent": "test"},
                    "cookies": [{"name": "a", "value": "b"}],
                }
            ),
            encoding="utf-8",
        )
        info = morningstar_session_cache_info()
        self.assertEqual(info["status"], "ok")
        self.assertEqual(info["cookie_count"], 1)


if __name__ == "__main__":
    unittest.main()
