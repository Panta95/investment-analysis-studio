from __future__ import annotations

import unittest
from typing import ClassVar
from unittest.mock import patch

from app.schemas.market import SearchResult
from app.services.morningstar import (
    MorningstarDataError,
    _fetch_portfolio_exposures,
    _fetch_position,
    _run_search,
    _safe_search,
)
from app.services.morningstar_parsing import (
    equity_isin_from_results,
    listing_sort_key,
    market_search_payload,
    normalize_search_result,
    profile_fields_from_payloads,
)


class _ExposureFund:
    def sector(self) -> dict[str, object]:
        return {
            "assetType": "EQUITY",
            "EQUITY": {
                "fundPortfolio": {
                    "portfolioDate": "2026-06-30T05:00:00.000",
                    "technology": 60.0,
                    "industrials": 40.0,
                }
            },
        }

    def regionalSectorIncludeCountries(self) -> dict[str, object]:
        return {
            "assetType": "EQUITY",
            "fundPortfolio": {
                "portfolioDate": "2026-06-30T05:00:00.000",
                "countries": [
                    {"name": "southKorea", "percent": 55.0},
                    {"name": "japan", "percent": 45.0},
                ],
                "regions": [{"name": "asiaDeveloped", "percent": 100.0}],
            },
        }


def _security(isin: str, ticker: str, exchange: str = "XMIL") -> dict[str, object]:
    return {
        "type": "security",
        "score": 20.0,
        "value": {
            "isin": isin,
            "ticker": ticker,
            "name": "Vanguard FTSE All-World UCITS ETF",
            "exchange": exchange,
            "exchangeName": "Borsa Italiana",
            "investmentType": "FE",
            "baseCurrency": "EUR",
            "securityID": "0P0000YXJO",
            "performanceID": "0P0000YXJO",
        },
    }


class _FakeSession:
    def __init__(self, results: object = None, error: Exception | None = None) -> None:
        self.results = results if results is not None else []
        self.error = error
        self.terms: list[str] = []

    def screener_universe(self, term: str, **_kwargs: object) -> object:
        self.terms.append(term)
        if self.error:
            raise self.error
        return self.results


class SearchResultNormalizationTests(unittest.TestCase):
    def test_screener_shape_is_normalized(self) -> None:
        normalized = normalize_search_result(_security("IE00B3RBWM25", "VWRL"))

        assert normalized is not None
        self.assertEqual(normalized["isin"], "IE00B3RBWM25")
        self.assertEqual(normalized["ticker"], "VWRL")
        self.assertEqual(normalized["exchange_display"], "Borsa Italiana")
        self.assertEqual(normalized["currency"], "EUR")
        self.assertEqual(normalized["security_id"], "0P0000YXJO")

    def test_non_security_rows_are_discarded(self) -> None:
        sector = {"type": "sector", "score": 21.0, "value": {"id": "technology"}}

        self.assertIsNone(normalize_search_result(sector))

    def test_non_fund_investment_types_are_discarded(self) -> None:
        row = _security("IE00B3RBWM25", "VWRL")
        row["value"]["investmentType"] = "ST"  # type: ignore[index]

        self.assertIsNone(normalize_search_result(row))

    def test_legacy_fields_meta_shape_is_still_understood(self) -> None:
        legacy = {
            "fields": {"isin": "IE00B4L5Y983", "ticker": "SWDA", "name": "iShares"},
            "meta": {"securityID": "0P0000N5XS"},
        }

        normalized = normalize_search_result(legacy)

        assert normalized is not None
        self.assertEqual(normalized["isin"], "IE00B4L5Y983")
        self.assertEqual(normalized["security_id"], "0P0000N5XS")


def _equity(
    ticker: str, isin: str, name: str, exchange: str = "XMIL"
) -> dict[str, object]:
    return {
        "type": "security",
        "value": {
            "investmentType": "EQ",
            "ticker": ticker,
            "isin": isin,
            "name": name,
            "exchange": exchange,
        },
    }


class EquityIsinResolutionTests(unittest.TestCase):
    """L'ISIN dal ticker si accetta solo quando e' univoco e il nome torna.

    Lo stesso ticker esiste su borse diverse per aziende diverse: un ISIN
    'probabile' scritto in scheda e' peggio di un campo vuoto.
    """

    def test_the_same_isin_across_exchanges_is_accepted(self) -> None:
        results = [
            _equity("UCG", "IT0005239360", "UniCredit SpA", "XMIL"),
            _equity("UCG", "IT0005239360", "UniCredit SpA", "XWAR"),
            _equity("3603", "TW0003603007", "UC&GN International Corp", "ROCO"),
        ]
        self.assertEqual(
            equity_isin_from_results(results, ticker="UCG", name="UniCredit S.p.A."),
            "IT0005239360",
        )

    def test_conflicting_isins_resolve_to_none(self) -> None:
        results = [
            _equity("ABB", "CH0012221716", "ABB Ltd", "XSWX"),
            _equity("ABB", "INE117A01022", "ABB India Ltd", "XNSE"),
        ]
        self.assertIsNone(equity_isin_from_results(results, ticker="ABB", name=None))

    def test_the_yahoo_suffix_exchange_breaks_the_tie(self) -> None:
        # 'SAP' senza suffisso e' l'ADR di New York, 'SAP.DE' l'ordinaria Xetra:
        # stesso ticker, ISIN diversi, e decide la borsa.
        results = [
            _equity("SAP", "DE0007164600", "SAP SE", "XETR"),
            _equity("SAP", "US8030542042", "SAP SE ADR", "XNYS"),
        ]
        self.assertEqual(
            equity_isin_from_results(
                results, ticker="SAP", name="SAP SE", exchanges=frozenset({"XETR"})
            ),
            "DE0007164600",
        )
        self.assertEqual(
            equity_isin_from_results(
                results,
                ticker="SAP",
                name="SAP SE",
                exchanges=frozenset({"XNAS", "XNYS"}),
            ),
            "US8030542042",
        )

    def test_an_empty_exchange_filter_falls_back_to_the_unique_rule(self) -> None:
        results = [_equity("UCG", "IT0005239360", "UniCredit SpA", "XMIL")]
        self.assertEqual(
            equity_isin_from_results(
                results,
                ticker="UCG",
                name="UniCredit SpA",
                exchanges=frozenset({"XWAR"}),
            ),
            "IT0005239360",
        )

    def test_a_different_company_name_is_rejected(self) -> None:
        results = [_equity("UCG", "TW0003603007", "UC&GN International Corp")]
        self.assertIsNone(
            equity_isin_from_results(results, ticker="UCG", name="UniCredit S.p.A.")
        )

    def test_funds_with_the_same_ticker_are_ignored(self) -> None:
        results = [
            {
                "type": "security",
                "value": {
                    "investmentType": "FE",
                    "ticker": "UCG",
                    "isin": "IE0000000000",
                    "name": "UCG ETF",
                },
            }
        ]
        self.assertIsNone(equity_isin_from_results(results, ticker="UCG", name=None))


class ListingSortTests(unittest.TestCase):
    """Borsa Italiana prima, poi i listing EUR, poi il resto (ordine stabile).

    Lo screener metteva Singapore e Citta' del Messico davanti a Milano, e con
    la finestra a 10 il listing XMIL spariva del tutto (LU0274209237).
    """

    @staticmethod
    def _listing(exchange: str, currency: str) -> dict[str, object]:
        return {"currency": currency, "raw": {"exchange": exchange}}

    def test_xmil_comes_first_then_eur_then_the_rest(self) -> None:
        listings = [
            self._listing("XSES", "USD"),
            self._listing("XETR", "EUR"),
            self._listing("XMEX", "MXN"),
            self._listing("XMIL", "EUR"),
            self._listing("XPAR", "EUR"),
        ]
        ordered = sorted(listings, key=listing_sort_key)
        self.assertEqual(
            [item["raw"]["exchange"] for item in ordered],
            ["XMIL", "XETR", "XPAR", "XSES", "XMEX"],
        )


class ProfileFieldTests(unittest.TestCase):
    """Il TER del profilo deve uscire sempre in frazione, come sulla scheda.

    Morningstar non e' coerente: quasi tutti gli endpoint dicono 0.2 per lo
    0.20%, ma 'onGoingCharge' del quote dice 0.002. Prima vinceva chi
    rispondeva per primo, e il TER cambiava unita' da una scheda all'altra;
    poi e' uscito in punti percentuali e la scheda lo leggeva come 20%.
    """

    _FUND: ClassVar[dict] = {
        "code": "0P0000N5XS",
        "name": "iShares Core MSCI World UCITS ETF USD (Acc)",
        "isin": "IE00B4L5Y983",
        "asset_type": "etf",
    }

    def test_percent_keys_win_over_the_quote_fraction(self) -> None:
        fields = profile_fields_from_payloads(
            self._FUND,
            {
                "quote": {"onGoingCharge": 0.002},
                "snapshot": {"TotalExpenseRatio": 0.2, "Domicile": "IRL"},
            },
        )
        self.assertEqual(fields["expense_ratio"], 0.002)

    def test_the_quote_fraction_alone_stays_a_fraction(self) -> None:
        fields = profile_fields_from_payloads(
            self._FUND,
            {"quote": {"onGoingCharge": 0.002}},
        )
        self.assertEqual(fields["expense_ratio"], 0.002)

    def test_the_issuer_homepage_gets_a_scheme_when_missing(self) -> None:
        fields = profile_fields_from_payloads(
            self._FUND,
            {"snapshot": {"ProviderCompany": {"Homepage": "www.blackrock.com"}}},
        )
        self.assertEqual(fields["issuer_url"], "https://www.blackrock.com")


class SearchErrorSurfacingTests(unittest.TestCase):
    def test_run_search_uses_the_screener_with_a_free_match_term(self) -> None:
        session = _FakeSession(results=[_security("IE00B3RBWM25", "VWRL")])

        results = _run_search(session, "IE00B3RBWM25", limit=5)

        self.assertEqual(session.terms, ["_ ~= 'IE00B3RBWM25'"])
        self.assertEqual(len(results), 1)

    def test_provider_failure_is_reported_not_swallowed(self) -> None:
        session = _FakeSession(error=ConnectionError("Error 401 ... Unauthorized."))

        with self.assertRaisesRegex(
            MorningstarDataError, "Ricerca Morningstar fallita"
        ):
            _run_search(session, "IE00B3RBWM25", limit=5)

    def test_safe_search_only_absorbs_failures_for_callers_that_can_recover(
        self,
    ) -> None:
        session = _FakeSession(error=ConnectionError("Error 401 ... Unauthorized."))

        self.assertEqual(_safe_search(session, "IE00B3RBWM25", limit=5), [])


class AggregateExposureTests(unittest.TestCase):
    def test_sector_country_and_region_do_not_depend_on_visible_holdings(self) -> None:
        exposures = _fetch_portfolio_exposures(_ExposureFund())

        assert exposures is not None
        self.assertEqual(exposures["source"], "morningstar_aggregate")
        self.assertEqual(exposures["basis"], "equity")
        self.assertEqual(exposures["sectors"][0]["label"], "Technology")
        self.assertEqual(exposures["countries"][0]["label"], "South Korea")
        self.assertEqual(exposures["regions"][0]["label"], "Asia Developed")


class TransientRetryTests(unittest.TestCase):
    def test_position_retries_gateway_timeouts_then_succeeds(self) -> None:
        calls: list[int] = []

        def flaky() -> dict[str, object]:
            calls.append(1)
            if len(calls) < 3:
                raise ConnectionError("Error 504 ... Gateway Time-out.")
            return {"equityHoldingPage": {}}

        fund = type("Fund", (), {"position": staticmethod(flaky)})()
        with patch("app.services.morningstar.time.sleep"):
            position = _fetch_position(fund)

        self.assertEqual(len(calls), 3)
        self.assertEqual(position, {"equityHoldingPage": {}})

    def test_position_gives_up_with_a_clear_message(self) -> None:
        def always_504() -> dict[str, object]:
            raise ConnectionError("Error 504 ... Gateway Time-out.")

        fund = type("Fund", (), {"position": staticmethod(always_504)})()
        with patch("app.services.morningstar.time.sleep"):
            with self.assertRaisesRegex(MorningstarDataError, "dopo 5 tentativi"):
                _fetch_position(fund)

    def test_non_transient_errors_are_not_retried(self) -> None:
        calls: list[int] = []

        def unauthorized() -> dict[str, object]:
            calls.append(1)
            raise ConnectionError("Error 401 ... Unauthorized.")

        fund = type("Fund", (), {"position": staticmethod(unauthorized)})()
        with self.assertRaises(MorningstarDataError):
            _fetch_position(fund)

        self.assertEqual(len(calls), 1)


class SearchResultItemRangeTests(unittest.TestCase):
    def test_item_range_survives_the_market_schema(self) -> None:
        """Il provider fornisce l'item_range da sempre; lo schema SearchResult lo
        scartava, e la scelta del listing nell'analisi non arrivava mai al
        download dei prezzi. Questo test blocca la regressione."""
        normalized = normalize_search_result(_security("IE00B3RBWM25", "VWCE"))
        assert normalized is not None
        payload = market_search_payload(
            normalized,
            item_range=3,
            cache_info={"status": "ok"},
            package_version="11.0.0",
            raw_result={},
        )

        result = SearchResult.model_validate(payload)

        self.assertEqual(result.item_range, 3)
        self.assertEqual(result.exchange_name, "Borsa Italiana")
        self.assertEqual(result.currency, "EUR")


if __name__ == "__main__":
    unittest.main()
