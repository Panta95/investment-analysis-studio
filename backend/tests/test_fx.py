from __future__ import annotations

import unittest
from datetime import UTC, date, datetime
from unittest.mock import patch

import _temp
from app.db.cache import get_earliest_price_date, upsert_prices
from app.db.connection import get_connection
from app.db.instrument_cards import insert_instrument_card
from app.db.transactions import get_earliest_trade_date
from app.db.users import insert_user
from app.schemas.accounts import AccountCreateRequest
from app.schemas.portfolio import PortfolioCreateRequest
from app.schemas.transactions import TransactionCreateRequest
from app.services.accounts import AccountService
from app.services.fx import (
    FxError,
    convert_to_eur,
    fx_symbol,
    get_rate,
    get_rate_series,
    list_rates,
    refresh_rates,
)
from app.services.portfolios import PortfolioService
from app.services.price_freshness import last_expected_session
from app.services.providers import ProviderPayload
from app.services.real_portfolios import RealPortfolioService


class IsolatedFxTestCase(_temp.IsolatedDataTestCase):
    temp_name = "fx"

    def _seed_rate(self, currency: str, rate: float, day: str = "2026-07-08") -> None:
        upsert_prices(
            "yahoo",
            fx_symbol(currency),
            [
                {
                    "trade_date": day,
                    "close": rate,
                    "adj_close": rate,
                    "fetched_at": "2026-07-08T00:00:00Z",
                }
            ],
        )


class EarliestTradeDateTests(IsolatedFxTestCase):
    """Regressione: get_earliest_trade_date interrogava una tabella 'transactions'
    che non esiste (si chiama portfolio_transactions). Il refresh dei cambi la usa
    per sapere da quando scaricare lo storico, quindi 'Aggiorna cambi' falliva con
    un 500 su qualunque database."""

    def test_without_transactions_returns_none(self) -> None:
        user = insert_user(username="vuoto", password_hash="x", role="admin")
        self.assertIsNone(get_earliest_trade_date(str(user["id"])))

    def test_returns_first_trade_date(self) -> None:
        user = insert_user(username="tester", password_hash="x", role="admin")
        user_id = str(user["id"])
        card = insert_instrument_card(
            {
                "primary_identifier": "IE00B4L5Y983",
                "primary_identifier_type": "isin",
                "isin": "IE00B4L5Y983",
                "name": "World",
                "currency": "EUR",
                "morningstar_item_range": 0,
                "status": "active",
            }
        )
        account = AccountService().create(
            user_id, AccountCreateRequest(name="Conto", opening_balance=10000)
        )
        portfolio = PortfolioService().create(
            user_id,
            PortfolioCreateRequest(
                name="Reale",
                kind="real",
                allocation_mode="shares",
                account_id=account.id,
            ),
        )
        transactions = RealPortfolioService()
        for day in ("2025-03-10", "2024-11-04"):
            transactions.create_transaction(
                user_id,
                portfolio.id,
                TransactionCreateRequest(
                    card_id=str(card["id"]),
                    type="buy",
                    trade_date=date.fromisoformat(day),
                    quantity=5,
                    price=100.0,
                ),
            )

        self.assertEqual(get_earliest_trade_date(user_id), "2024-11-04")


class EarliestPriceDateTests(IsolatedFxTestCase):
    """I cambi devono coprire tutto lo storico prezzi, non solo le operazioni:
    l'analisi converte in euro serie che risalgono molto piu' indietro della prima
    operazione (spesso non ce ne sono affatto)."""

    def _price(self, provider: str, symbol: str, day: str) -> None:
        upsert_prices(
            provider,
            symbol,
            [
                {
                    "trade_date": day,
                    "close": 100.0,
                    "adj_close": 100.0,
                    "fetched_at": "2026-07-08T00:00:00Z",
                }
            ],
        )

    def test_empty_cache_returns_none(self) -> None:
        self.assertIsNone(get_earliest_price_date())

    def test_returns_oldest_price_ignoring_fx_symbols(self) -> None:
        self._price("yahoo", "MSFT", "2021-05-04")
        self._price("morningstar", "IE00B4L5Y983", "2019-02-01")
        # Il cambio e' piu' vecchio di tutto, ma non deve entrare nel calcolo:
        # altrimenti il refresh non allargherebbe mai la finestra.
        self._seed_rate("USD", 0.9, day="2015-01-05")

        self.assertEqual(get_earliest_price_date(), "2019-02-01")

    def test_skips_unusable_rows_series_by_series(self) -> None:
        self._price("yahoo", "AAA", "2022-01-03")
        self._price("yahoo", "BBB", "2020-06-01")
        self._price("morningstar", "CCC", "2021-03-01")
        # Righe storiche non valide, scritte prima della validazione: la piu'
        # vecchia di ogni serie non deve contare.
        with get_connection() as connection:
            connection.executemany(
                "INSERT INTO prices (provider, symbol, trade_date, close, adj_close,"
                " fetched_at) VALUES (?, ?, ?, ?, ?, 'x')",
                [
                    ("yahoo", "AAA", "2010-01-04", -1.0, 1.0),
                    ("yahoo", "BBB", "2011-01-04", 5.0, None),
                    ("morningstar", "CCC", "2012-13-01", 5.0, 5.0),
                ],
            )

        self.assertEqual(get_earliest_price_date(), "2020-06-01")


class RateLookupTests(IsolatedFxTestCase):
    def test_euro_needs_no_rate(self) -> None:
        rate = get_rate("EUR")
        assert rate is not None
        self.assertEqual(rate["rate"], 1.0)

    def test_missing_currency_is_treated_as_euro(self) -> None:
        rate = get_rate(None)
        assert rate is not None
        self.assertEqual(rate["rate"], 1.0)

    def test_unknown_rate_returns_none_instead_of_assuming_parity(self) -> None:
        self.assertIsNone(get_rate("USD"))
        self.assertIsNone(convert_to_eur(100.0, "USD"))

    def test_cached_rate_converts_to_euro(self) -> None:
        self._seed_rate("USD", 0.8744)

        converted = convert_to_eur(100.0, "usd")
        assert converted is not None
        self.assertAlmostEqual(converted, 87.44, places=4)

    def test_list_rates_reports_missing_currencies(self) -> None:
        self._seed_rate("USD", 0.8744)

        rates = {
            row["currency"]: row["rate"] for row in list_rates(["USD", "GBP", "EUR"])
        }

        self.assertEqual(rates["EUR"], 1.0)
        self.assertAlmostEqual(rates["USD"], 0.8744)
        self.assertIsNone(rates["GBP"])


class RefreshRatesTests(IsolatedFxTestCase):
    def test_refresh_downloads_only_foreign_currencies(self) -> None:
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            results = refresh_rates(["EUR", "USD", "usd", "GBP"])

        self.assertEqual(provider.calls, ["GBPEUR=X", "USDEUR=X"])
        self.assertEqual({row["currency"] for row in results}, {"GBP", "USD"})
        self.assertAlmostEqual(float(convert_to_eur(10.0, "USD") or 0), 5.0)

    def test_refresh_without_currencies_downloads_nothing(self) -> None:
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            self.assertEqual(refresh_rates(["EUR"]), [])

        self.assertEqual(provider.calls, [])

    def test_refresh_raises_when_every_currency_fails(self) -> None:
        provider = _FakeFxProvider(empty=True)

        with patch("app.services.fx.get_provider", return_value=provider):
            with self.assertRaises(FxError):
                refresh_rates(["USD"])


class SkipCurrentRatesTests(IsolatedFxTestCase):
    """La chiamata piu' economica e' quella che non si fa -- anche per i cambi.

    Prima non valeva qui: la riga dei cambi diceva "aggiornato" accanto a dodici
    righe che dicevano "non richiesto", nello stesso pannello e sulla stessa
    pressione.
    """

    def _seed_current(self, currency: str, *, fetched_at: str) -> None:
        upsert_prices(
            "yahoo",
            fx_symbol(currency),
            [
                {
                    "trade_date": last_expected_session().isoformat(),
                    "close": 0.87,
                    "adj_close": 0.87,
                    "fetched_at": fetched_at,
                }
            ],
        )

    def test_a_rate_already_at_the_last_session_is_not_downloaded(self) -> None:
        self._seed_current("USD", fetched_at="2026-05-20T10:00:00+00:00")
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            results = refresh_rates(["USD"])

        self.assertEqual(provider.calls, [])
        self.assertEqual(results[0]["status"], "skipped")
        self.assertIn("Già aggiornato", str(results[0]["message"]))

    def test_force_downloads_anyway(self) -> None:
        self._seed_current("USD", fetched_at="2026-05-20T10:00:00+00:00")
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            refresh_rates(["USD"], force=True)

        self.assertEqual(provider.calls, ["USDEUR=X"])

    def test_more_history_is_downloaded_even_if_the_tail_is_current(self) -> None:
        """Il caso che i prezzi non hanno: la serie e' aggiornata in coda e
        monca in testa. Saltarla lascerebbe la curva del valore senza cambio
        proprio nel tratto che si voleva coprire."""
        self._seed_current("USD", fetched_at="2026-05-20T10:00:00+00:00")
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            refresh_rates(["USD"], start_date=date(2019, 1, 2))

        self.assertEqual(provider.starts, [date(2019, 1, 2)])

    def test_more_history_is_not_asked_twice_in_a_minute(self) -> None:
        """L'altra meta' della deroga: se la testa della serie non e' arrivata
        due minuti fa, non arriva adesso. Senza questo, la richiesta di storia
        piu' vecchia scavalcava il freno e ogni pressione riscaricava una storia
        che la fonte non ha."""
        just_now = datetime.now(UTC).isoformat()
        self._seed_current("USD", fetched_at=just_now)
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            results = refresh_rates(["USD"], start_date=date(2019, 1, 2))

        self.assertEqual(provider.calls, [])
        self.assertEqual(results[0]["status"], "skipped")
        self.assertIn("minuti fa", str(results[0]["message"]))

    def test_the_same_rows_again_are_not_an_update(self) -> None:
        """'Il fornitore ha risposto' e 'e' arrivato un tasso nuovo' sono due
        fatti diversi: prima erano lo stesso, e la riga diceva sempre
        'aggiornato'."""
        self._seed_rate("USD", 0.5, day="2026-07-08")
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            results = refresh_rates(["USD"])

        # Il fornitore restituisce la riga del 2026-07-08, che c'e' gia'.
        self.assertEqual(provider.calls, ["USDEUR=X"])
        self.assertEqual(results[0]["status"], "unchanged")

    def test_a_skipped_rate_is_not_a_failure(self) -> None:
        """Regressione: si sollevava se nessuna valuta risultava 'updated', e
        con la regola nuova il caso piu' comune e' proprio quello."""
        self._seed_current("USD", fetched_at="2026-05-20T10:00:00+00:00")
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            try:
                refresh_rates(["USD"])
            except FxError as exc:  # pragma: no cover - e' il difetto da evitare
                self.fail(f"un tasso gia' a posto non e' un errore: {exc}")


class IncrementalDownloadTests(IsolatedFxTestCase):
    """Un tasso passato non viene mai riscritto: si scarica solo cio' che manca.

    E' l'opposto dei prezzi, dove 'adj_close' viene ricalcolato all'indietro a
    ogni dividendo e l'intera serie va riscaricata.
    """

    def test_empty_cache_downloads_from_the_requested_date(self) -> None:
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            refresh_rates(["USD"], start_date=date(2021, 1, 4))

        self.assertEqual(provider.starts, [date(2021, 1, 4)])

    def test_covered_cache_downloads_only_the_tail(self) -> None:
        self._seed_rate("USD", 0.88, day="2026-07-01")
        self._seed_rate("USD", 0.89, day="2026-07-08")
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            refresh_rates(["USD"])

        # Non si riparte dal 2026-07-01: la storia gia' scaricata resta valida.
        self.assertEqual(provider.starts, [date(2026, 7, 8)])

    def test_history_older_than_the_cache_is_downloaded_in_full(self) -> None:
        self._seed_rate("USD", 0.89, day="2026-07-08")
        provider = _FakeFxProvider()

        with patch("app.services.fx.get_provider", return_value=provider):
            refresh_rates(["USD"], start_date=date(2021, 1, 4))

        self.assertEqual(provider.starts, [date(2021, 1, 4)])


class RateSeriesTests(IsolatedFxTestCase):
    def test_euro_needs_no_conversion(self) -> None:
        series = get_rate_series("EUR", date(2026, 7, 6), date(2026, 7, 8))

        self.assertEqual(set(series.values()), {1.0})
        self.assertEqual(len(series), 3)

    def test_last_known_rate_covers_weekends(self) -> None:
        self._seed_rate("USD", 0.8744, day="2026-07-10")  # venerdi'

        series = get_rate_series("USD", date(2026, 7, 10), date(2026, 7, 12))

        self.assertEqual(series[date(2026, 7, 11)], 0.8744)
        self.assertEqual(series[date(2026, 7, 12)], 0.8744)

    def test_rates_are_never_carried_backwards(self) -> None:
        self._seed_rate("USD", 0.8744, day="2026-07-10")

        series = get_rate_series("USD", date(2026, 7, 8), date(2026, 7, 10))

        # Prima del primo tasso noto la data non c'e': chi valorizza deve
        # escludere la posizione, non assumere 1:1.
        self.assertNotIn(date(2026, 7, 8), series)
        self.assertNotIn(date(2026, 7, 9), series)
        self.assertEqual(series[date(2026, 7, 10)], 0.8744)

    def test_a_rate_just_before_the_window_still_counts(self) -> None:
        self._seed_rate("USD", 0.8744, day="2026-07-08")

        series = get_rate_series("USD", date(2026, 7, 10), date(2026, 7, 11))

        self.assertEqual(series[date(2026, 7, 10)], 0.8744)

    def test_unknown_currency_yields_no_series(self) -> None:
        self.assertEqual(
            get_rate_series("GBP", date(2026, 7, 8), date(2026, 7, 10)), {}
        )


class _FakeFxProvider:
    def __init__(self, empty: bool = False) -> None:
        self.calls: list[str] = []
        self.starts: list[date] = []
        self.empty = empty

    def download_history(self, symbol, start_date, end_date, item_range=0):
        self.calls.append(symbol)
        self.starts.append(start_date)
        if self.empty:
            return ProviderPayload(metadata=self._metadata(symbol), prices=[])
        return ProviderPayload(
            metadata=self._metadata(symbol),
            prices=[
                {
                    "trade_date": "2026-07-08",
                    "close": 0.5,
                    "adj_close": 0.5,
                    "fetched_at": "2026-07-08T00:00:00Z",
                }
            ],
        )

    @staticmethod
    def _metadata(symbol: str) -> dict[str, str | None]:
        return {
            "provider": "yahoo",
            "symbol": symbol,
            "display_name": symbol,
            "currency": "EUR",
            "quote_type": "CURRENCY",
            "exchange_name": "CCY",
            "last_synced_at": "2026-07-08T00:00:00Z",
        }


if __name__ == "__main__":
    unittest.main()
