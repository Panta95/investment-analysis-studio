from __future__ import annotations

import csv
from datetime import UTC, datetime
from io import StringIO
from typing import Literal

from app.schemas.market import (
    CompositionExposure,
    CompositionHolding,
    CompositionResponse,
)
from app.services.errors import ServiceError

# Stessa routine dell'import holdings: la copia locale era identica salvo il
# _clean_string, che qui lasciava passare il testo "nan" fino a float('nan').
from app.services.holdings_normalization import parse_number as _parse_number
from app.services.text import clean_csv_cell as _clean_string

MANUAL_COMPOSITION_PROVIDER = "manual"


class CompositionImportError(ServiceError):
    pass


class ManualCompositionImportService:
    def import_csv(
        self,
        symbol: str,
        csv_text: str,
        file_name: str | None = None,
        limit: int = 5000,
    ) -> CompositionResponse:
        cleaned_symbol = symbol.strip()
        if not cleaned_symbol:
            raise CompositionImportError("Seleziona uno strumento valido per il CSV.")

        rows = _read_csv_rows(csv_text)
        header_index = _find_header_index(rows)
        if header_index is None:
            raise CompositionImportError(
                "Il CSV non contiene un'intestazione riconoscibile con ticker/nome e peso."
            )

        records = _records_from_rows(rows, header_index)
        holdings = _normalize_holdings(records)
        if not holdings:
            raise CompositionImportError(
                "Il CSV non contiene partecipazioni importabili."
            )

        as_of = _extract_as_of(rows[:header_index])
        full_response = CompositionResponse(
            symbol=cleaned_symbol,
            requested_provider="manual",
            provider=MANUAL_COMPOSITION_PROVIDER,
            as_of=as_of,
            holdings=holdings,
            sector_exposure=_exposure_from_holdings(holdings, "sector"),
            country_exposure=_exposure_from_holdings(holdings, "country"),
            notes=[
                "Composizione importata da CSV manuale.",
                f"File origine: {file_name}"
                if file_name
                else "File origine non specificato.",
            ],
            warnings=[],
            cache={
                "hit": False,
                "fetched_at": datetime.now(UTC).isoformat(),
                "max_age_hours": None,
            },
        )

        return _limit_response(full_response, limit)


def _read_csv_rows(csv_text: str) -> list[list[str]]:
    text = csv_text.replace("\ufeff", "")
    return [
        row
        for row in csv.reader(StringIO(text))
        if any(_clean_string(value) for value in row)
    ]


def _find_header_index(rows: list[list[str]]) -> int | None:
    for index, row in enumerate(rows):
        headers = {_normalize_header(value) for value in row}
        has_identity = bool(
            headers & {"ticker", "symbol", "name", "holding name", "security name"}
        )
        has_weight = bool(
            headers
            & {"weight", "weight (%)", "weight %", "weighting", "% of net assets"}
        )
        if has_identity and has_weight:
            return index
    return None


def _records_from_rows(
    rows: list[list[str]], header_index: int
) -> list[dict[str, str]]:
    headers = [_normalize_header(value) for value in rows[header_index]]
    records: list[dict[str, str]] = []
    for row in rows[header_index + 1 :]:
        record = {
            header: row[index].strip()
            for index, header in enumerate(headers)
            if header and index < len(row)
        }
        if any(_clean_string(value) for value in record.values()):
            records.append(record)
    return records


def _normalize_holdings(records: list[dict[str, str]]) -> list[CompositionHolding]:
    holdings: list[CompositionHolding] = []
    for record in records:
        name = _clean_string(
            _get(record, "name", "holding name", "security name", "issuer name")
        )
        symbol = _clean_string(
            _get(record, "ticker", "symbol", "ticker symbol", "security ticker")
        )
        weight_pct = _parse_number(
            _get(
                record,
                "weight (%)",
                "weight %",
                "weight",
                "weighting",
                "% of net assets",
            )
        )
        if not name and not symbol:
            continue

        holdings.append(
            CompositionHolding(
                symbol=symbol,
                name=name,
                isin=_clean_string(_get(record, "isin", "isin code")),
                cusip=_clean_string(_get(record, "cusip", "cusip code")),
                country=_clean_string(
                    _get(
                        record,
                        "location",
                        "country",
                        "country/region",
                        "country or region",
                        "region",
                    )
                ),
                sector=_clean_string(
                    _get(record, "sector", "gics sector", "industry sector")
                ),
                currency=_clean_string(
                    _get(record, "market currency", "currency", "local currency")
                ),
                security_type=_clean_string(
                    _get(record, "asset class", "asset type", "security type", "type")
                ),
                weight_pct=weight_pct,
                shares=_parse_number(
                    _get(record, "shares", "quantity", "shares held", "holding")
                ),
                market_value=_parse_number(
                    _get(record, "market value", "market value base")
                ),
                updated=_clean_string(_get(record, "as of", "date")),
            )
        )

    holdings.sort(
        key=lambda item: item.weight_pct if item.weight_pct is not None else -1,
        reverse=True,
    )
    return holdings


def _get(record: dict[str, str], *aliases: str) -> str | None:
    for alias in aliases:
        value = record.get(_normalize_header(alias))
        if value is not None:
            return value
    return None


def _exposure_from_holdings(
    holdings: list[CompositionHolding],
    field_name: Literal["country", "sector"],
) -> list[CompositionExposure]:
    totals: dict[str, float] = {}
    for holding in holdings:
        label = getattr(holding, field_name)
        if not label or holding.weight_pct is None:
            continue
        totals[label] = totals.get(label, 0.0) + holding.weight_pct

    return [
        CompositionExposure(label=label, weight_pct=round(weight, 4))
        for label, weight in sorted(
            totals.items(), key=lambda item: item[1], reverse=True
        )
    ]


def _extract_as_of(metadata_rows: list[list[str]]) -> str | None:
    for row in metadata_rows:
        joined = " ".join(_clean_string(value) or "" for value in row).strip()
        if "holdings as of" not in joined.lower() and "as of" not in joined.lower():
            continue
        for value in reversed(row):
            parsed = _parse_as_of(value)
            if parsed:
                return parsed
    return None


def _parse_as_of(value: str) -> str | None:
    text = (_clean_string(value) or "").replace(".", " ")
    parts = [part for part in text.split() if part]
    if len(parts) != 3:
        return None
    months = {
        "jan": 1,
        "feb": 2,
        "mar": 3,
        "apr": 4,
        "may": 5,
        "jun": 6,
        "jul": 7,
        "aug": 8,
        "sep": 9,
        "oct": 10,
        "nov": 11,
        "dec": 12,
    }
    month = months.get(parts[1].lower()[:3])
    if month is None:
        return None
    try:
        day = int(parts[0])
        year = int(parts[2])
        return f"{year:04d}-{month:02d}-{day:02d}"
    except ValueError:
        return None


def _limit_response(response: CompositionResponse, limit: int) -> CompositionResponse:
    return response.model_copy(update={"holdings": response.holdings[:limit]})


def _normalize_header(value: str) -> str:
    return " ".join(
        value.replace("\ufeff", "").replace("\u00a0", " ").strip().lower().split()
    )
