from __future__ import annotations

import re
from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.schemas.instrument_card import (
    InstrumentSearchResponse,
    InstrumentSearchResult,
)
from app.services.errors import ServiceError
from app.services.instrument_metadata import infer_issuer
from app.services.isin import ISIN_SHAPE
from app.services.morningstar import MorningstarDataError, MorningstarDataService
from app.services.text import clean_text as _clean


class InstrumentSearchError(ServiceError):
    pass


class InstrumentSearchService:
    def __init__(
        self,
        morningstar_service: MorningstarDataService | None = None,
    ) -> None:
        self.morningstar_service = morningstar_service or MorningstarDataService()

    def search(
        self,
        query: str,
        limit: int = 10,
    ) -> InstrumentSearchResponse:
        try:
            isin = normalize_isin(query)
        except ValueError as exc:
            raise InstrumentSearchError(str(exc)) from exc

        try:
            provider_results = self.morningstar_service.resolve_isin(isin, limit=limit)
        except MorningstarDataError as exc:
            raise InstrumentSearchError(str(exc)) from exc

        results = [_from_morningstar_result(item) for item in provider_results]
        deduped = _dedupe([item for item in results if item is not None])

        warnings: list[str] = []
        if not deduped:
            warnings.append(
                diagnostic_warning(
                    "instrument_search.nessun_risultato_morningstar_trovato_per.a52af0",
                    f"Nessun risultato Morningstar trovato per l'ISIN {isin}.",
                )
            )

        return InstrumentSearchResponse(
            query=isin,
            query_type="isin",
            results=deduped[:limit],
            warnings=warnings,
        )


def normalize_isin(value: str | None) -> str:
    cleaned = re.sub(r"[\s-]+", "", str(value or "")).upper()
    if not ISIN_SHAPE.fullmatch(cleaned):
        raise ValueError("La ricerca schede accetta solo un ISIN di 12 caratteri.")
    if not _valid_isin_checksum(cleaned):
        raise ValueError("ISIN non valido: il codice di controllo non corrisponde.")
    return cleaned


def _from_morningstar_result(item: dict[str, Any]) -> InstrumentSearchResult | None:
    isin = _clean(item.get("isin"))
    name = _clean(item.get("display_name"))
    if not isin or not name:
        return None

    quote_type = _clean(item.get("quote_type"))
    warnings: list[str] = []
    confidence = 0.98 if quote_type else 0.94

    raw = (
        item.get("raw")
        if isinstance(item.get("raw"), dict)
        else {key: value for key, value in item.items() if value is not None}
    )

    return InstrumentSearchResult(
        symbol=_clean(item.get("symbol")),
        isin=isin,
        item_range=int(item.get("item_range") or 0),
        morningstar_security_id=_clean(item.get("morningstar_security_id")),
        morningstar_performance_id=_clean(item.get("morningstar_performance_id")),
        morningstar_fund_id=_clean(item.get("morningstar_fund_id")),
        morningstar_master_portfolio_id=_clean(
            item.get("morningstar_master_portfolio_id")
        ),
        morningstar_universe=_clean(item.get("morningstar_universe")),
        name=name,
        issuer=infer_issuer(name, [raw]),
        exchange=_clean(item.get("exchange_name")),
        currency=_clean(item.get("currency")),
        quote_type=quote_type,
        source="morningstar",
        confidence=max(min(round(confidence, 2), 0.99), 0.0),
        warnings=warnings,
        raw=raw,
    )


def _dedupe(results: list[InstrumentSearchResult]) -> list[InstrumentSearchResult]:
    deduped: list[InstrumentSearchResult] = []
    seen: set[str] = set()

    for result in results:
        key = _dedupe_key(result)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(result)

    return deduped


def _dedupe_key(result: InstrumentSearchResult) -> str:
    for value in [
        result.morningstar_performance_id,
        result.morningstar_security_id,
        result.morningstar_fund_id,
    ]:
        if value is not None and str(value).strip():
            return str(value).upper()
    return (
        f"{result.source}:{result.symbol}:{result.exchange}:{result.item_range}".upper()
    )


def _valid_isin_checksum(isin: str) -> bool:
    expanded = "".join(str(ord(char) - 55) if char.isalpha() else char for char in isin)
    total = 0
    for index, char in enumerate(reversed(expanded)):
        digit = int(char)
        if index % 2 == 1:
            digit *= 2
        total += digit // 10 + digit % 10
    return total % 10 == 0
