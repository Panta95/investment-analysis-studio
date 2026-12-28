"""Doppi dei provider e basi comuni dei test sulle schede strumento."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from unittest.mock import patch

import _temp
from app.schemas.instrument_card import (
    HoldingRefreshRequest,
    InstrumentCardCreateRequest,
)
from app.schemas.market import PriceRefreshResponse
from app.services.borsa_italiana import (
    BorsaItalianaCertificatePayload,
    BorsaItalianaDataError,
)
from app.services.instrument_cards import InstrumentCardService
from app.services.simpletools import SimpleToolsDataError

#: L'esito di un aggiornamento prezzi non interessa a chi verifica *a quale
#: fonte* la scheda si e' rivolta: quello che conta e' la richiesta, non la
#: risposta, e il download vero ha i suoi test altrove.
EMPTY_REFRESH = PriceRefreshResponse(
    provider="borsaitaliana",
    start_date=date(1900, 1, 1),
    end_date=date(2026, 1, 1),
    results=[],
    cache={},
)


class FakeBorsaItaliana:
    """La scheda del MOT come la restituisce il parser, senza toccare la rete."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def fetch_profile(self, isin: str) -> dict[str, object]:
        if self.fail:
            raise BorsaItalianaDataError("scheda non raggiungibile")
        return {
            "name": "Btp Tf 1,7% St51 Eur",
            "issuer": "REPUBLIC OF ITALY",
            "currency": "EUR",
            "exchange": "MOT",
            "isin": isin,
            "maturity_date": "2051-09-01",
            "coupon_frequency": "semiannual",
            "coupon_rate": 1.7,
            "min_lot": 1000.0,
            "issuer_type": "government",
            "day_count_convention": "ACT/ACT (PERIODIC BASIS)",
            "quotation_mode": "clean",
        }


class FakeSimpleTools:
    """La pagina di dettaglio di simpletoolsforinvestors, senza rete."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def fetch_profile(self, isin: str) -> dict[str, object]:
        if self.fail:
            raise SimpleToolsDataError("sito non raggiungibile")
        return {
            "isin": isin,
            "name": "BTP 01/09/2051 1,7%",
            "currency": "EUR",
            "min_lot": 1000.0,
            "issue_date": "2020-10-06",
            "issue_price": 99.249,
            "maturity_date": "2051-09-01",
            "redemption_price": 100.0,
            "coupon_rate": 1.7,
            "coupon_frequency": "semiannual",
            "day_count_convention": "ACT/ACT",
            "issuer_type": "government",
            "raw_sources": {"simpletools": {"bond_id": "1", "isin": isin}},
        }


class FakeCertificates:
    """L'anagrafica e la serie di un certificato, senza toccare la rete."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def fetch_profile(self, isin: str) -> dict[str, object]:
        if self.fail:
            raise BorsaItalianaDataError("scheda non raggiungibile")
        return {
            "name": "Gsg Ep Cap Kospi 200 I 364.48 151 080529",
            "issuer": "The Goldman Sachs Group, Inc.",
            "currency": "EUR",
            "exchange": "Cert-X",
            "listing_market": "ETLX",
            "underlying": "KOSPI 200 INDEX",
            "certificate_type": "Equity Protection",
            "certificate_class": "Strumenti A Capitale Protetto/Garantito",
            "strike": 364.48,
            "min_lot": 1.0,
            "maturity_date": "2029-05-08",
        }

    def fetch_history(self, isin: str, *, start_date=None, end_date=None):
        if self.fail:
            raise BorsaItalianaDataError("nessuna quotazione")
        return BorsaItalianaCertificatePayload(
            isin=isin,
            mic="ETLX",
            rows=[
                {
                    "trade_date": "2026-07-22",
                    "open": 120.0,
                    "high": 121.0,
                    "low": 119.5,
                    "close": 120.0,
                    "adj_close": 120.0,
                    "volume": None,
                    "fetched_at": "2026-07-24T10:00:00+00:00",
                },
                {
                    "trade_date": "2026-07-23",
                    "open": 120.95,
                    "high": 121.0,
                    "low": 120.9,
                    "close": 120.9,
                    "adj_close": 120.9,
                    "volume": None,
                    "fetched_at": "2026-07-24T10:00:00+00:00",
                },
            ],
            instrument=self.fetch_profile(isin),
        )


class FakeMorningstarSearchService:
    def resolve_isin(
        self,
        isin: str,
        limit: int = 8,
    ) -> list[dict[str, object]]:
        if isin == "IE00B4L5Y983":
            return [
                {
                    "provider": "morningstar",
                    "symbol": "SWDA",
                    "isin": isin,
                    "display_name": "iShares Core S&P 500 UCITS ETF",
                    "exchange_name": "XMIL",
                    "quote_type": "ETF",
                    "currency": "EUR",
                    "item_range": 1,
                    "morningstar_security_id": "F00000TXY8",
                    "morningstar_performance_id": "0P0000N5XS",
                    "raw": {
                        "ticker": "SWDA",
                        "isin": isin,
                        "name": "iShares Core S&P 500 UCITS ETF",
                    },
                }
            ]
        if isin == "LU0380865021":
            return [
                {
                    "provider": "morningstar",
                    "symbol": "FUNDX",
                    "isin": isin,
                    "display_name": "Example Global Allocation Fund",
                    "exchange_name": None,
                    "quote_type": "Open-end Fund",
                    "currency": "EUR",
                    "item_range": 0,
                    "morningstar_security_id": "F00000FUND",
                    "raw": {
                        "ticker": "FUNDX",
                        "isin": isin,
                        "name": "Example Global Allocation Fund",
                    },
                }
            ]
        return []


class FakeMorningstarHoldingsService:
    def fetch_holdings(
        self,
        identifier: str,
        *,
        item_range: int = 0,
        limit: int = 10000,
        morningstar_identifiers=None,
    ):
        from app.services.morningstar import MorningstarHoldingsPayload

        rows = [
            {
                "position": 1,
                "symbol": "AAPL",
                "name": "Apple Inc",
                "isin": "US0378331005",
                "country": "United States",
                "sector": "Technology",
                "currency": "USD",
                "security_type": "Equity",
                "weight_pct": 6.5,
                "raw": {"securityName": "Apple Inc"},
            },
            {
                "position": 2,
                "symbol": "MSFT",
                "name": "Microsoft Corp",
                "isin": "US5949181045",
                "country": "United States",
                "sector": "Technology",
                "currency": "USD",
                "security_type": "Equity",
                "weight_pct": 6.1,
                "raw": {"securityName": "Microsoft Corp"},
            },
        ][:limit]
        return MorningstarHoldingsPayload(
            identifier=identifier,
            item_range=item_range,
            fund={
                "code": "0P0000N5XS",
                "name": "iShares Core MSCI World UCITS ETF",
                "isin": "IE00B4L5Y983",
                "asset_type": "fund",
            },
            as_of="2026-05-19T05:00:00",
            rows=rows,
            diagnostics={
                "item_range": item_range,
                "weight_sum": 12.6,
                "normalized_columns": ["isin", "name", "symbol", "weight_pct"],
            },
            raw_metadata={
                "provider": "morningstar",
                "exposures": {
                    "source": "morningstar_aggregate",
                    "basis": "equity",
                    "sector_as_of": "2026-05-19T05:00:00",
                    "geography_as_of": "2026-05-19T05:00:00",
                    "sectors": [{"label": "Technology", "weight_pct": 30.0}],
                    "countries": [
                        {"label": "United States", "weight_pct": 60.0},
                        {"label": "Japan", "weight_pct": 40.0},
                    ],
                    "regions": [{"label": "North America", "weight_pct": 60.0}],
                },
            },
            exposures={
                "source": "morningstar_aggregate",
                "basis": "equity",
                "sector_as_of": "2026-05-19T05:00:00",
                "geography_as_of": "2026-05-19T05:00:00",
                "sectors": [{"label": "Technology", "weight_pct": 30.0}],
                "countries": [
                    {"label": "United States", "weight_pct": 60.0},
                    {"label": "Japan", "weight_pct": 40.0},
                ],
                "regions": [{"label": "North America", "weight_pct": 60.0}],
            },
        )


def holdings_request() -> HoldingRefreshRequest:
    return HoldingRefreshRequest(
        source_type="morningstar",
        item_range=1,
        limit=10,
        set_as_selected=True,
    )


class ChangingMorningstarHoldingsService(FakeMorningstarHoldingsService):
    """Un Morningstar che a ogni chiamata cambia *le circostanze*, non il contenuto.

    Nella realta' `raw_metadata` porta dentro lo stato della sessione (cache mancante la
    prima volta, valida la seconda) e la paginazione: cose che cambiano fra un
    aggiornamento e l'altro anche se il fondo non ha mosso un titolo. Se l'impronta le
    guardasse, non riconoscerebbe mai un doppione.

    Con `mutate` si cambia invece il contenuto vero: un peso diverso.
    """

    def __init__(self) -> None:
        self.calls = 0
        self.mutate = False

    def fetch_holdings(self, identifier: str, **kwargs: object):
        self.calls += 1
        payload = super().fetch_holdings(identifier, **kwargs)  # type: ignore[arg-type]
        rows = [dict(row) for row in payload.rows]
        if self.mutate:
            rows[0]["weight_pct"] = 9.9
        return replace(
            payload,
            rows=rows,
            raw_metadata={
                "provider": "morningstar",
                "session_cache": {"status": "missing" if self.calls == 1 else "valid"},
                "position": {"pages": self.calls},
            },
        )


class NoMorningstarService:
    def resolve_isin(self, isin: str, limit: int = 10) -> list[dict[str, object]]:
        return []

    def fetch_profile(
        self,
        identifier: str,
        *,
        item_range: int = 0,
        morningstar_identifiers=None,
    ):
        from app.services.morningstar import MorningstarDataError

        raise MorningstarDataError("fake unavailable")


class FakeMorningstarProfileService:
    def fetch_profile(
        self,
        identifier: str,
        *,
        item_range: int = 0,
        morningstar_identifiers=None,
    ):
        from app.services.morningstar import MorningstarProfilePayload

        return MorningstarProfilePayload(
            identifier=identifier,
            item_range=item_range,
            fund={
                "code": "F00000TEST",
                "name": "Xtrackers Artificial Intelligence & Big Data UCITS ETF 1C",
                "isin": "IE00BGV5VN51",
                "asset_type": "etf",
            },
            fields={
                "canonical_symbol": "XAIX",
                "isin": "IE00BGV5VN51",
                "name": "Xtrackers Artificial Intelligence & Big Data UCITS ETF 1C",
                "issuer": "Xtrackers/DWS",
                "currency": "EUR",
                "quote_type": "ETF",
                "asset_class": "Azionario",
                "expense_ratio": 0.0035,
                "distribution_policy": "Accumulazione",
                "morningstar_security_id": "F00000TEST",
                "morningstar_performance_id": "0P0000TEST",
            },
            diagnostics={"item_range": item_range},
            raw_metadata={"provider": "morningstar", "profile": {"quote": {}}},
        )

    def fetch_history(
        self,
        identifier: str,
        *,
        start_date,
        end_date,
        item_range: int = 0,
        morningstar_identifiers=None,
    ):
        from app.services.morningstar import MorningstarHistoryPayload

        return MorningstarHistoryPayload(
            identifier=identifier,
            item_range=item_range,
            fund={
                "code": "F00000TEST",
                "name": "Xtrackers Artificial Intelligence & Big Data UCITS ETF 1C",
                "isin": "IE00BGV5VN51",
                "asset_type": "etf",
            },
            rows=[
                {
                    "trade_date": "2020-01-02",
                    "open": 10.0,
                    "high": 10.0,
                    "low": 10.0,
                    "close": 10.0,
                    "adj_close": 10.0,
                    "volume": None,
                    "fetched_at": "2026-05-20T10:00:00+00:00",
                },
                {
                    "trade_date": "2020-01-03",
                    "open": 10.2,
                    "high": 10.2,
                    "low": 10.2,
                    "close": 10.2,
                    "adj_close": 10.2,
                    "volume": None,
                    "fetched_at": "2026-05-20T10:00:00+00:00",
                },
            ],
            diagnostics={"item_range": item_range},
            raw_metadata={"provider": "morningstar"},
        )

    def resolve_isin(self, isin: str, limit: int = 10) -> list[dict[str, object]]:
        return [
            {
                "provider": "morningstar",
                "symbol": "XAIX",
                "isin": isin,
                "display_name": "Xtrackers Artificial Intelligence & Big Data UCITS ETF 1C",
                "exchange_name": "Borsa Italiana",
                "quote_type": "ETF",
                "currency": "EUR",
                "item_range": 5,
                "morningstar_security_id": "F00000TEST",
                "morningstar_performance_id": "0P0000TEST",
                "raw": {"ticker": "XAIX", "isin": isin},
            }
        ]


class CardTestCase(_temp.IsolatedDataTestCase):
    """Database isolato per i test delle schede, con le schede di prova piu' usate."""

    temp_name = "cards"

    def _matured_card(self, instrument_type: str, **extra: object) -> str:
        from app.db.instrument_cards import insert_instrument_card

        return str(
            insert_instrument_card(
                {
                    "primary_identifier": "IT0005217390",
                    "primary_identifier_type": "isin",
                    "instrument_type": instrument_type,
                    "isin": "IT0005217390",
                    "name": "Titolo scaduto",
                    "currency": "EUR",
                    "maturity_date": "2020-01-01",
                    "redemption_price": 99.0,
                    "morningstar_item_range": 0,
                    "status": "active",
                    **extra,
                }
            )["id"]
        )

    def _certificate_service(self, fail: bool = False) -> InstrumentCardService:
        """La scheda e il registro dei provider condividono lo stesso doppio.

        Da quando i certificati passano dalla via comune, i prezzi non arrivano
        piu' dal servizio iniettato sulla scheda -- quello resta per
        l'anagrafica -- ma da quello che get_provider costruisce per conto suo.
        Per tenere la rete fuori dai test va sostituito anche li'.
        """
        double = FakeCertificates(fail=fail)
        patcher = patch(
            "app.services.providers.BorsaItalianaCertificateService",
            return_value=double,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return InstrumentCardService(
            morningstar_service=FakeMorningstarProfileService(),
            certificate_service=double,
        )

    def _certificate(self, **extra: object):
        return self._certificate_service().create(
            InstrumentCardCreateRequest(
                primary_identifier="XS2725065580",
                instrument_type="certificate",
                **extra,
            )
        )

    def _world_card(self) -> str:
        return (
            InstrumentCardService(morningstar_service=NoMorningstarService())
            .create(
                InstrumentCardCreateRequest(
                    primary_identifier="IE00B4L5Y983",
                    primary_identifier_type="isin",
                    canonical_symbol="SWDA.MI",
                    isin="IE00B4L5Y983",
                    name="iShares Core MSCI World UCITS ETF",
                    issuer="iShares",
                )
            )
            .id
        )
