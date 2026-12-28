from __future__ import annotations

import unittest
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import _temp
from app.db.cache import upsert_prices
from app.schemas.market import PriceRefreshRequest
from app.services.errors import MarketDataError
from app.services.market_data import AnalysisService
from app.services.price_freshness import (
    MIN_REFETCH_MINUTES,
    PEER_LAG_DAYS,
    asked_recently,
    is_dormant,
    is_up_to_date,
    last_expected_session,
    skip_reason,
)
from app.services.providers import DataProviderError, ProviderPayload


def _price(
    day: str, close: float, fetched_at: str = "2026-05-20T10:00:00+00:00"
) -> dict:
    return {
        "trade_date": day,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "adj_close": close,
        "volume": 1000,
        "fetched_at": fetched_at,
    }


def _minutes_ago(minutes: int) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()


class _Provider:
    """Un fornitore che restituisce esattamente le righe che gli si danno."""

    provider_name = "yahoo"

    def __init__(self, days: list[str]) -> None:
        self.days = days

    def download_history(
        self, symbol, start_date, end_date, item_range=0
    ) -> ProviderPayload:
        if not self.days:
            raise DataProviderError(
                f"Nessuna quotazione disponibile per {symbol}: il fornitore non ha la "
                "serie storica."
            )
        return ProviderPayload(
            metadata={
                "provider": "yahoo",
                "symbol": symbol,
                "display_name": "Titolo",
                "currency": "EUR",
                "quote_type": "EQUITY",
                "exchange_name": "TEST",
                "last_synced_at": "2026-05-20T10:00:00+00:00",
            },
            prices=[_price(day, 100.0) for day in self.days],
        )


class PriceFreshnessTestCase(_temp.IsolatedDataTestCase):
    temp_name = "freshness"

    def _refresh(self, days: list[str], *, force: bool = True):
        # force=True di default: questi test dicono cosa succede *quando* si
        # scarica, e le loro serie di prova sono spesso gia' all'ultima seduta.
        # Se scaricare convenga o no e' un'altra domanda, e ha i suoi test
        # (SkipWhenAlreadyCurrentTests).
        request = PriceRefreshRequest(
            provider="yahoo",
            symbol="AAA",
            start_date=date(2020, 1, 1),
            end_date=date.today(),
            force=force,
        )
        with patch(
            "app.services.market_downloads.get_provider", return_value=_Provider(days)
        ):
            return AnalysisService().refresh_history(request).results[0]

    def _refresh_without_force(self):
        request = PriceRefreshRequest(
            provider="yahoo",
            symbol="AAA",
            start_date=date(2020, 1, 1),
            end_date=date.today(),
        )
        return AnalysisService().refresh_history(request).results[0]

    @staticmethod
    def _day(days_ago: int) -> str:
        return (date.today() - timedelta(days=days_ago)).isoformat()

    def test_a_series_that_advances_is_updated(self) -> None:
        upsert_prices("yahoo", "AAA", [_price(self._day(5), 100.0)])

        result = self._refresh([self._day(5), self._day(1)])

        self.assertEqual(result.status, "updated")
        self.assertEqual(result.new_rows, 1)
        self.assertEqual(result.last_date, self._day(1))
        self.assertIn("righe nuove", str(result.message))

    def test_the_same_rows_again_are_not_an_update(self) -> None:
        """I prezzi si scrivono in upsert: ri-scaricare le stesse righe non ne aggiunge
        nessuna. Prima la app diceva comunque 'aggiornato: 3 righe ricevute'."""
        upsert_prices("yahoo", "AAA", [_price(self._day(2), 100.0)])

        result = self._refresh([self._day(2)])

        self.assertEqual(result.status, "unchanged")
        self.assertEqual(result.rows_received, 1)  # il fornitore le ha spedite
        self.assertEqual(result.new_rows, 0)  # ma non ne e' entrata nessuna
        self.assertIn("Nessuna quotazione nuova", str(result.message))

    def test_a_closed_market_is_not_an_alarm(self) -> None:
        """Il lunedi' mattina la serie e' ferma a venerdi': normale, non e' un titolo
        morto. Sotto la soglia, il messaggio non deve allarmare."""
        upsert_prices("yahoo", "AAA", [_price(self._day(3), 100.0)])

        result = self._refresh([self._day(3)])

        self.assertEqual(result.status, "unchanged")
        self.assertFalse(result.dormant)
        self.assertNotIn("delisting", str(result.message))
        self.assertIn("Fuori dai giorni di borsa", str(result.message))

    def test_a_series_frozen_for_months_says_so_and_says_what_to_do(self) -> None:
        """Il caso che la app non sapeva vedere: il fornitore risponde, le righe
        arrivano, e l'ultimo prezzo e' di sei mesi fa."""
        frozen = self._day(180)
        upsert_prices("yahoo", "AAA", [_price(frozen, 100.0)])

        result = self._refresh([frozen])

        self.assertEqual(result.status, "unchanged")
        self.assertTrue(result.dormant)  # il giudizio lo da' il backend, non chi legge
        self.assertEqual(result.new_rows, 0)
        self.assertEqual(result.last_date, frozen)
        self.assertGreater(result.stale_days or 0, PEER_LAG_DAYS)
        message = str(result.message)
        self.assertIn("non pubblica un prezzo", message)
        self.assertIn("delisting", message)
        # E dice cosa fare, con le stesse parole dell'avviso sulle posizioni.
        self.assertIn("operazione di rimborso", message)

    def test_an_empty_provider_is_an_error_that_explains_itself(self) -> None:
        with self.assertRaises(MarketDataError) as raised:
            self._refresh([])

        self.assertIn("Nessuna quotazione disponibile", str(raised.exception))

    def test_the_first_download_is_an_update(self) -> None:
        result = self._refresh([self._day(1)])

        self.assertEqual(result.status, "updated")
        self.assertEqual(result.new_rows, 1)

    def test_a_stale_refresh_is_not_an_error(self) -> None:
        """Regressione: 'unchanged' non deve accendere il banner rosso. Prima si
        sollevava un errore se nessun risultato era 'updated'."""
        upsert_prices("yahoo", "AAA", [_price(self._day(2), 100.0)])

        try:
            self._refresh([self._day(2)])
        except MarketDataError as exc:  # pragma: no cover - e' il difetto da evitare
            self.fail(f"un aggiornamento senza righe nuove non e' un errore: {exc}")

    def test_dormant_needs_a_date(self) -> None:
        self.assertFalse(is_dormant(None))


class LastExpectedSessionTests(unittest.TestCase):
    """Qual e' l'ultima seduta che ci si aspetta di trovare in cache.

    Niente database: e' aritmetica sul calendario, e va letta come tale.
    """

    @staticmethod
    def _at(day: date, hour: int) -> date:
        return last_expected_session(datetime(day.year, day.month, day.day, hour))

    def test_the_weekend_does_not_count(self) -> None:
        saturday = date(2026, 7, 25)
        sunday = date(2026, 7, 26)
        friday = date(2026, 7, 24)

        self.assertEqual(self._at(saturday, 12), friday)
        self.assertEqual(self._at(sunday, 22), friday)

    def test_before_the_close_today_does_not_count_yet(self) -> None:
        """Alle 10 del mattino la chiusura di oggi non esiste ancora."""
        monday = date(2026, 7, 27)
        friday = date(2026, 7, 24)

        self.assertEqual(self._at(monday, 10), friday)

    def test_after_the_close_today_counts(self) -> None:
        monday = date(2026, 7, 27)

        self.assertEqual(self._at(monday, 20), monday)

    def test_a_weekday_morning_expects_the_day_before(self) -> None:
        tuesday = date(2026, 7, 28)
        monday = date(2026, 7, 27)

        self.assertEqual(self._at(tuesday, 9), monday)


class IsUpToDateTests(unittest.TestCase):
    def test_a_series_at_the_last_session_is_current(self) -> None:
        self.assertTrue(
            is_up_to_date({"max_date": last_expected_session().isoformat()})
        )

    def test_a_series_one_session_behind_is_not(self) -> None:
        behind = last_expected_session() - timedelta(days=7)

        self.assertFalse(is_up_to_date({"max_date": behind.isoformat()}))

    def test_an_empty_cache_is_never_current(self) -> None:
        self.assertFalse(is_up_to_date({"max_date": None}))
        self.assertFalse(is_up_to_date({}))

    def test_an_unreadable_date_is_not_a_reason_to_skip(self) -> None:
        """Meglio una chiamata di troppo che un aggiornamento saltato per un
        dato che non si sa leggere."""
        self.assertFalse(is_up_to_date({"max_date": "non una data"}))


class SkipWhenAlreadyCurrentTests(PriceFreshnessTestCase):
    """La chiamata piu' economica e' quella che non si fa."""

    def test_a_series_already_at_the_last_session_is_not_downloaded(self) -> None:
        current = last_expected_session().isoformat()
        upsert_prices("yahoo", "AAA", [_price(current, 100.0)])

        with patch("app.services.market_downloads.get_provider") as get_provider:
            result = self._refresh_without_force()

        get_provider.assert_not_called()
        self.assertEqual(result.status, "skipped")
        self.assertEqual(result.last_date, current)
        self.assertIn("Già aggiornato", str(result.message))

    def test_force_downloads_anyway(self) -> None:
        """Serve quando si sospetta che in cache ci sia un dato sbagliato, non
        solo vecchio: 'vecchio' lo vede la regola, 'sbagliato' no."""
        current = last_expected_session().isoformat()
        upsert_prices("yahoo", "AAA", [_price(current, 100.0)])

        result = self._refresh([current], force=True)

        self.assertEqual(result.status, "unchanged")
        self.assertEqual(result.rows_received, 1)

    def test_a_series_behind_is_still_downloaded(self) -> None:
        behind = (last_expected_session() - timedelta(days=30)).isoformat()
        upsert_prices("yahoo", "AAA", [_price(behind, 100.0)])

        result = self._refresh(
            [behind, last_expected_session().isoformat()], force=False
        )

        self.assertEqual(result.status, "updated")


class AskedRecentlyTests(unittest.TestCase):
    """Il freno breve, da solo. Niente database: e' un confronto fra due istanti."""

    def test_a_fetch_of_a_minute_ago_holds(self) -> None:
        self.assertTrue(asked_recently({"last_fetched_at": _minutes_ago(1)}))

    def test_a_fetch_of_an_hour_ago_does_not(self) -> None:
        self.assertFalse(asked_recently({"last_fetched_at": _minutes_ago(60)}))

    def test_the_edge_is_the_threshold(self) -> None:
        self.assertFalse(
            asked_recently({"last_fetched_at": _minutes_ago(MIN_REFETCH_MINUTES + 1)})
        )

    def test_a_cache_that_was_never_filled_is_not_a_reason_to_wait(self) -> None:
        self.assertFalse(asked_recently({}))
        self.assertFalse(asked_recently({"last_fetched_at": None}))

    def test_an_unreadable_moment_is_not_a_reason_to_wait(self) -> None:
        self.assertFalse(asked_recently({"last_fetched_at": "ieri sera"}))

    def test_a_moment_without_timezone_is_read_as_utc(self) -> None:
        """Righe scritte da versioni piu' vecchie: meglio leggerle che ignorarle."""
        naive = datetime.now(UTC).replace(tzinfo=None).isoformat()

        self.assertTrue(asked_recently({"last_fetched_at": naive}))


class SkipReasonTests(unittest.TestCase):
    """Prima il calendario, poi il freno. L'ordine e' la regola."""

    def test_a_current_series_is_skipped_for_the_calendar(self) -> None:
        coverage = {
            "max_date": last_expected_session().isoformat(),
            "last_fetched_at": _minutes_ago(1),
        }

        self.assertEqual(skip_reason(coverage), "up_to_date")

    def test_a_series_behind_but_just_asked_is_skipped_for_the_brake(self) -> None:
        """Il caso dell'ETF: il NAV di venerdi' esce sabato, quindi la serie e'
        legittimamente indietro e il calendario non la ferma mai."""
        coverage = {
            "max_date": (last_expected_session() - timedelta(days=1)).isoformat(),
            "last_fetched_at": _minutes_ago(2),
        }

        self.assertEqual(skip_reason(coverage), "just_asked")

    def test_a_series_behind_and_asked_long_ago_is_downloaded(self) -> None:
        coverage = {
            "max_date": (last_expected_session() - timedelta(days=1)).isoformat(),
            "last_fetched_at": _minutes_ago(240),
        }

        self.assertIsNone(skip_reason(coverage))


class BrakeOnRepeatedClicksTests(PriceFreshnessTestCase):
    """Due click a un minuto di distanza, sulla serie che il calendario non ferma."""

    def _behind(self) -> str:
        return (last_expected_session() - timedelta(days=1)).isoformat()

    def test_a_series_asked_a_minute_ago_is_not_asked_again(self) -> None:
        upsert_prices("yahoo", "AAA", [_price(self._behind(), 100.0, _minutes_ago(1))])

        with patch("app.services.market_downloads.get_provider") as get_provider:
            result = self._refresh_without_force()

        get_provider.assert_not_called()
        self.assertEqual(result.status, "skipped")
        self.assertIn("minuti fa", str(result.message))

    def test_force_asks_anyway(self) -> None:
        behind = self._behind()
        upsert_prices("yahoo", "AAA", [_price(behind, 100.0, _minutes_ago(1))])

        result = self._refresh([behind], force=True)

        self.assertEqual(result.status, "unchanged")
        self.assertEqual(result.rows_received, 1)

    def test_an_old_enough_fetch_is_asked_again(self) -> None:
        behind = self._behind()
        upsert_prices("yahoo", "AAA", [_price(behind, 100.0, _minutes_ago(120))])

        result = self._refresh(
            [behind, last_expected_session().isoformat()], force=False
        )

        self.assertEqual(result.status, "updated")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
