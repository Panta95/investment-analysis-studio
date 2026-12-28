from __future__ import annotations

import re
from typing import Any

from app.schemas.market import CompositionHolding, CompositionResponse
from app.services.text import clean_csv_cell as _clean_string


def normalize_holding_records(
    records: list[dict[str, Any]],
    limit: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    weight_multiplier = _weight_multiplier(records)

    for position, record in enumerate(records, start=1):
        name = _clean_string(
            _get(record, "name", "holding name", "security name", "description")
        )
        symbol = _clean_string(
            _get(
                record,
                "ticker",
                "symbol",
                "ticker symbol",
                "security ticker",
                "local ticker",
            )
        )
        if not name and not symbol:
            continue

        weight = parse_number(
            _get(
                record,
                "weight_pct",
                "weight (%)",
                "weight %",
                "weight",
                "weighting",
                "% of net assets",
                "allocation",
            )
        )
        weight_pct = (
            round(weight * weight_multiplier, 6) if weight is not None else None
        )

        rows.append(
            {
                "position": position,
                "symbol": symbol,
                "name": name,
                "isin": _clean_string(_get(record, "isin", "isin code")),
                "cusip": _clean_string(_get(record, "cusip", "cusip code")),
                "sedol": _clean_string(_get(record, "sedol", "sedol code")),
                "country": _clean_string(
                    _get(
                        record,
                        "country",
                        "location",
                        "country/region",
                        "country or region",
                        "region",
                    )
                ),
                "sector": _clean_string(
                    _get(
                        record,
                        "sector",
                        "gics sector",
                        "industry sector",
                        "fund sector",
                    )
                ),
                "currency": _clean_string(
                    _get(
                        record,
                        "currency",
                        "market currency",
                        "local currency",
                        "local currency code",
                        "base currency",
                    )
                ),
                "security_type": _clean_string(
                    _get(
                        record,
                        "security_type",
                        "security type",
                        "holding type",
                        "asset type",
                        "type",
                    )
                ),
                "asset_class": _clean_string(
                    _get(record, "asset_class", "asset class")
                ),
                "weight_pct": weight_pct,
                "shares": parse_number(
                    _get(
                        record,
                        "shares",
                        "number of share",
                        "quantity",
                        "shares held",
                        "holding",
                    )
                ),
                "market_value": parse_number(
                    _get(
                        record,
                        "market_value",
                        "market value",
                        "market value base",
                        "value",
                    )
                ),
            }
        )

    rows.sort(
        key=lambda item: item["weight_pct"] if item["weight_pct"] is not None else -1,
        reverse=True,
    )
    limited = rows[:limit]
    for index, row in enumerate(limited, start=1):
        row["position"] = index

    diagnostics = {
        "rows_received": len(records),
        "rows_normalized": len(rows),
        "rows_returned": len(limited),
        # 'weight_sum' descrive le righe effettivamente salvate, cosi' lo stato
        # dello snapshot riflette la copertura reale e non quella del provider.
        "weight_sum": _weight_sum(limited),
        "weight_sum_provider": _weight_sum(rows),
        "rows_with_isin": sum(1 for row in rows if row.get("isin")),
        "rows_with_symbol": sum(1 for row in rows if row.get("symbol")),
        "normalized_columns": _normalized_columns(rows),
    }
    return limited, diagnostics


def rows_from_composition_response(
    response: CompositionResponse,
    limit: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    records = [
        _composition_holding_to_record(holding) for holding in response.holdings[:limit]
    ]
    rows, diagnostics = normalize_holding_records(records, limit=limit)
    diagnostics["provider_warnings"] = response.warnings
    diagnostics["provider_notes"] = response.notes
    return rows, diagnostics


def _composition_holding_to_record(holding: CompositionHolding) -> dict[str, Any]:
    payload = holding.model_dump(mode="json")
    if payload.get("weight_pct") is not None:
        payload["weight"] = payload["weight_pct"]
    return payload


def _weight_multiplier(records: list[dict[str, Any]]) -> float:
    weights = [
        abs(weight)
        for record in records
        if (
            weight := parse_number(
                _get(
                    record,
                    "weight_pct",
                    "weight (%)",
                    "weight %",
                    "weight",
                    "weighting",
                    "% of net assets",
                    "allocation",
                )
            )
        )
        is not None
    ]
    if not weights:
        return 1.0
    # Il massimo da solo non basta: un ETF equal-weight o obbligazionario
    # diversificato ha ogni peso sotto l'1,5% pur essendo gia' in percentuale.
    # La somma separa i due casi anche quando le righe sono troncate dal provider.
    if max(weights) > 1.5 or sum(weights) > 1.5:
        return 1.0
    return 100.0


def _weight_sum(rows: list[dict[str, Any]]) -> float | None:
    weights = [
        row.get("weight_pct") for row in rows if row.get("weight_pct") is not None
    ]
    if not weights:
        return None
    return round(sum(float(weight) for weight in weights), 6)


def _normalized_columns(rows: list[dict[str, Any]]) -> list[str]:
    keys: set[str] = set()
    for row in rows:
        keys.update(
            key
            for key, value in row.items()
            if value is not None and value != "" and value != {}
        )
    return sorted(keys)


def _get(record: dict[str, Any], *aliases: str) -> Any:
    normalized = {_normalize_header(key): value for key, value in record.items()}
    for alias in aliases:
        value = normalized.get(_normalize_header(alias))
        if value is not None and value != "":
            return value
    return None


def parse_number(value: Any) -> float | None:
    """Numero da testo umano: separatori europei/anglosassoni, %, apostrofi.

    Condivisa con l'import CSV manuale (manual_composition): la semantica di
    parsing deve restare identica nei due percorsi. Il testo "nan"/"None"
    diventa None, mai float('nan').
    """
    text = _clean_string(value)
    if not text:
        return None
    prepared = (
        text.replace("%", "")
        .replace("\xa0", "")
        .replace(" ", "")
        .replace("'", "")
        .strip()
    )
    if "," in prepared and "." in prepared:
        if prepared.rfind(",") > prepared.rfind("."):
            prepared = prepared.replace(".", "").replace(",", ".")
        else:
            prepared = prepared.replace(",", "")
    elif "," in prepared:
        prepared = prepared.replace(",", ".")
    try:
        return float(prepared)
    except ValueError:
        return None


def _normalize_header(value: object) -> str:
    text = str(value).replace("\ufeff", "").replace("\xa0", " ").strip()
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = text.replace("_", " ")
    return re.sub(r"\s+", " ", text.lower())
