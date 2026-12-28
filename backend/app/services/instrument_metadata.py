from __future__ import annotations

import re
from typing import Any

from app.services.text import clean_text as _clean

ISIN_DOMICILES = {
    "AT": "Austria",
    "BE": "Belgium",
    "CA": "Canada",
    "CH": "Switzerland",
    "DE": "Germany",
    "DK": "Denmark",
    "ES": "Spain",
    "FI": "Finland",
    "FR": "France",
    "GB": "United Kingdom",
    "IE": "Ireland",
    "IT": "Italy",
    "JE": "Jersey",
    "LU": "Luxembourg",
    "NL": "Netherlands",
    "NO": "Norway",
    "SE": "Sweden",
    "US": "United States",
}

ISSUER_PATTERNS = [
    (r"\bishares\b|\bblackrock\b", "iShares/BlackRock"),
    (r"\bvanguard\b", "Vanguard"),
    (r"\bspdr\b|\bstate street\b", "SPDR/State Street"),
    (r"\binvesco\b", "Invesco"),
    (r"\bxtrackers\b|\bdws\b", "Xtrackers/DWS"),
    (r"\bamundi\b|\blyxor\b", "Amundi"),
    (r"\bubs\b", "UBS"),
    (r"\bhsbc\b", "HSBC"),
    (r"\bwisdomtree\b", "WisdomTree"),
    (r"\bjpmorgan\b|\bjp morgan\b", "J.P. Morgan"),
    (r"\bfranklin\b", "Franklin Templeton"),
    (r"\bvaneck\b", "VanEck"),
    (r"\bglobal x\b", "Global X"),
    (r"\bschwab\b", "Schwab"),
    (r"\bfidelity\b", "Fidelity"),
    (r"\bpimco\b", "PIMCO"),
]

CURRENCY_ALIASES = {
    "€": "EUR",
    "$": "USD",
    "£": "GBP",
    "EURO": "EUR",
    "EUR": "EUR",
    "EUROS": "EUR",
    "US DOLLAR": "USD",
    "U.S. DOLLAR": "USD",
    "UNITED STATES DOLLAR": "USD",
    "USD": "USD",
    "DOLLAR": "USD",
    "POUND": "GBP",
    "POUND STERLING": "GBP",
    "STERLING": "GBP",
    "GBP": "GBP",
    "SWISS FRANC": "CHF",
    "CHF": "CHF",
    "JAPANESE YEN": "JPY",
    "YEN": "JPY",
    "JPY": "JPY",
    "CANADIAN DOLLAR": "CAD",
    "CAD": "CAD",
    "AUSTRALIAN DOLLAR": "AUD",
    "AUD": "AUD",
}
CURRENCY_CODES = set(CURRENCY_ALIASES.values())


def enrich_card_data(card_data: dict[str, Any]) -> dict[str, Any]:
    """Fill stable metadata derived from identifiers, names and provider payloads."""

    enriched = dict(card_data)
    name = _clean(enriched.get("name"))
    isin = _clean(enriched.get("isin"))
    quote_type = _clean(enriched.get("quote_type"))
    raw_values = _raw_values(enriched.get("raw_sources"))

    _fill_missing(enriched, "issuer", infer_issuer(name, raw_values))
    _fill_missing(enriched, "domicile", infer_domicile(isin))
    _fill_missing(
        enriched,
        "distribution_policy",
        infer_distribution_policy(name, raw_values),
    )
    _fill_missing(
        enriched,
        "asset_class",
        infer_asset_class(name, quote_type, raw_values),
    )
    _fill_missing(
        enriched,
        "currency",
        normalize_currency(_first_raw_value(raw_values, "currency")),
    )
    if enriched.get("currency"):
        enriched["currency"] = normalize_currency(
            enriched.get("currency")
        ) or enriched.get("currency")
    _fill_missing(
        enriched, "exchange", _first_raw_value(raw_values, "exchange", "exchCode")
    )

    if not _clean(enriched.get("quote_type")):
        enriched["quote_type"] = "ETF"

    return enriched


def infer_issuer(
    name: str | None, raw_values: list[dict[str, Any]] | None = None
) -> str | None:
    for key in [
        "issuer",
        "fundFamily",
        "fundCompany",
        "managementCompany",
        "investmentProvider",
        "assetManager",
        "parentName",
        "advisorCompany",
    ]:
        value = _first_raw_value(raw_values or [], key)
        if value and value.lower() not in {"morningstar", "mstarpy"}:
            return value

    normalized = (name or "").lower()
    for pattern, issuer in ISSUER_PATTERNS:
        if re.search(pattern, normalized, flags=re.IGNORECASE):
            return issuer
    return None


def infer_domicile(isin: str | None) -> str | None:
    cleaned = _clean(isin)
    if not cleaned or len(cleaned) < 2:
        return None
    return ISIN_DOMICILES.get(cleaned[:2].upper())


def infer_distribution_policy(
    name: str | None,
    raw_values: list[dict[str, Any]] | None = None,
) -> str | None:
    for key in ["distributionPolicy", "distribution_policy", "incomeTreatment"]:
        value = _first_raw_value(raw_values or [], key)
        if value:
            return value

    normalized = f" {name or ''} ".lower()
    if re.search(
        r"\b(acc|accumulating|accumulazione|capitalisation|capitalization|capitalizing)\b",
        normalized,
    ) or re.search(r"\b\d+c\b", normalized):
        return "Accumulazione"
    if re.search(
        r"\b(dist|distributing|distribuzione|income|inc)\b", normalized
    ) or re.search(
        r"\b\d+d\b",
        normalized,
    ):
        return "Distribuzione"
    return None


def normalize_currency(value: Any) -> str | None:
    text = _clean(value)
    if not text:
        return None
    upper = re.sub(r"\s+", " ", text.upper()).strip()
    if re.fullmatch(r"[A-Z]{3}", upper):
        return upper
    for token in re.findall(r"\b[A-Z]{3}\b", upper):
        if token in CURRENCY_CODES:
            return token
    return CURRENCY_ALIASES.get(upper)


def infer_asset_class(
    name: str | None,
    quote_type: str | None,
    raw_values: list[dict[str, Any]] | None = None,
) -> str | None:
    for key in ["assetClass", "asset_class", "class", "category", "securityType2"]:
        value = _first_raw_value(raw_values or [], key)
        if value and value.lower() not in {"etp", "etf", "exchange traded fund"}:
            return value

    normalized = f"{name or ''} {quote_type or ''}".lower()
    if re.search(
        r"\b(bond|treasury|aggregate|credit|corporate|government|gilts?|obblig)\b",
        normalized,
    ):
        return "Obbligazionario"
    if re.search(
        r"\b(gold|silver|commodity|commodities|oil|energia|precious)\b", normalized
    ):
        return "Materie prime"
    if re.search(r"\b(money market|cash|overnight)\b", normalized):
        return "Monetario"
    if re.search(r"\b(multi[-\s]?asset|allocation)\b", normalized):
        return "Multi-asset"
    if re.search(
        r"\b(equity|stock|shares?|msci|s&p|nasdaq|ftse|stoxx|dax|artificial intelligence|big data)\b",
        normalized,
    ):
        return "Azionario"
    return None


def _raw_values(raw_sources: Any) -> list[dict[str, Any]]:
    if isinstance(raw_sources, dict):
        values: list[dict[str, Any]] = []
        for value in raw_sources.values():
            if isinstance(value, dict):
                values.append(value)
            elif isinstance(value, list):
                values.extend(item for item in value if isinstance(item, dict))
        return values
    return []


def _first_raw_value(raw_values: list[dict[str, Any]], *keys: str) -> str | None:
    for raw in raw_values:
        for key in keys:
            value = _clean(raw.get(key))
            if value:
                return value
    return None


def _fill_missing(payload: dict[str, Any], key: str, value: str | None) -> None:
    if not _clean(payload.get(key)) and value:
        payload[key] = value
