"""Lettura delle risposte Morningstar: ricerche, esposizioni, holdings, profilo e prezzi. Funzioni pure, senza rete."""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime
from typing import Any

import pandas as pd

from app.services.instrument_metadata import normalize_currency
from app.services.price_validation import (
    validated_prices,
)
from app.services.text import (
    clean_text as _clean_string,
)

# Suffissi societari che non distinguono un'azienda dall'altra: senza questa
# lista "Enel SpA" e "Eni SpA" si somiglierebbero per via di "spa".
GENERIC_NAME_TOKENS = frozenset(
    {
        "adr",
        "corp",
        "group",
        "holding",
        "holdings",
        "inc",
        "ltd",
        "plc",
        "spa",
        "the",
    }
)


def name_tokens(value: Any) -> set[str]:
    return {
        token
        for token in re.split(r"[^a-z0-9]+", str(value or "").lower())
        if len(token) >= 3 and token not in GENERIC_NAME_TOKENS
    }


def names_overlap(a: Any, b: Any) -> bool:
    """True se i due nomi condividono almeno una parola significativa.

    Il ticker da solo non basta: lo stesso simbolo esiste su borse diverse per
    aziende diverse. Se uno dei nomi manca il confronto non boccia: e' una
    rete di sicurezza, non un requisito.
    """
    tokens_a = name_tokens(a)
    tokens_b = name_tokens(b)
    if not tokens_a or not tokens_b:
        return True
    return bool(tokens_a & tokens_b)


def equity_isin_from_results(
    results: list[Any],
    *,
    ticker: str,
    name: str | None,
    exchanges: frozenset[str] | None = None,
) -> str | None:
    candidates: list[tuple[str, str]] = []
    for result in results:
        if not isinstance(result, dict):
            continue
        if result.get("type") not in (None, "security"):
            continue
        fields = result.get("value")
        if not isinstance(fields, dict):
            continue
        if (field_value(fields, "investmentType") or "").upper() != "EQ":
            continue
        if (field_value(fields, "ticker") or "").upper() != ticker.upper():
            continue
        isin = (field_value(fields, "isin") or "").upper()
        if not isin:
            continue
        if not names_overlap(name, field_value(fields, "name")):
            continue
        exchange = (field_value(fields, "exchange") or "").upper()
        candidates.append((isin, exchange))

    # La borsa del suffisso Yahoo decide fra listing con ISIN diversi (ADR,
    # ricevute, cedear). Se su quella borsa non c'e' nulla si torna a tutti i
    # candidati, dove pero' l'ISIN deve essere univoco.
    if exchanges:
        on_exchange = {isin for isin, exchange in candidates if exchange in exchanges}
        if on_exchange:
            return next(iter(on_exchange)) if len(on_exchange) == 1 else None

    isins = {isin for isin, _exchange in candidates}
    if len(isins) == 1:
        return next(iter(isins))
    return None


# Un securityID Morningstar: '0P0000TSO8' per i listing, 'F00000457Y' per i fondi.
# Un ISIN (12 caratteri) non corrisponde a nessuno dei due.
SECURITY_ID_PATTERN = re.compile(r"^(0P[0-9A-Z]{8}|F[0-9A-Z]{9})$")


def security_id_candidate(identifier: str) -> str | None:
    cleaned = (identifier or "").strip().upper()
    return cleaned if SECURITY_ID_PATTERN.match(cleaned) else None


def listings_found_message(
    identifier: str, search_results: list[dict[str, Any]]
) -> str:
    """Il menu dei listing trovati, al posto dell'indovinello.

    "Prova un item_range diverso" era onesto ma inutilizzabile: l'indice giusto
    andava trovato a tentativi (capitato con LU0171310955, che ha una classe per
    valuta). Qui la ricerca c'e' gia' stata: si elencano i suoi risultati, con
    l'indice da riprovare come item_range e il securityID che e' l'identita'
    vera del listing.
    """
    listings: list[str] = []
    for index, result in enumerate(search_results):
        normalized = normalize_search_result(result)
        if not normalized:
            continue
        details = ", ".join(
            str(part)
            for part in (
                normalized.get("currency"),
                normalized.get("exchange_display") or normalized.get("exchange"),
                normalized.get("security_id"),
            )
            if part
        )
        name = normalized.get("name") or normalized.get("isin") or "senza nome"
        listings.append(f"[{index}] {name}" + (f" ({details})" if details else ""))

    if not listings:
        return (
            f"Creazione strumento Morningstar fallita per '{identifier}': la "
            "ricerca non trova nessun listing. Controlla l'identificativo, o "
            "riprova quando il provider risponde."
        )
    return (
        f"Creazione strumento Morningstar fallita per '{identifier}'. La ricerca "
        f"trova {len(listings)} listing: scegli quello giusto e riprova col suo "
        "numero come item_range. " + "; ".join(listings) + "."
    )


def sector_exposure_payload(
    payload: dict[str, Any],
) -> tuple[list[dict[str, Any]], str | None, str | None]:
    if not payload:
        return [], None, None

    asset_type = (_clean_string(payload.get("assetType")) or "").upper()
    section = payload.get(asset_type)
    if not isinstance(section, dict):
        for candidate in ("EQUITY", "FIXEDINCOME"):
            if isinstance(payload.get(candidate), dict):
                asset_type = candidate
                section = payload[candidate]
                break
    if not isinstance(section, dict):
        return [], None, None

    portfolio = section.get("fundPortfolio")
    if not isinstance(portfolio, dict):
        return [], None, exposure_basis(asset_type)
    items = numeric_exposure_items(
        portfolio,
        excluded={"portfolioDate", "masterPortfolioId"},
    )
    return (
        items,
        _clean_string(portfolio.get("portfolioDate")),
        exposure_basis(asset_type),
    )


def geography_exposure_payload(
    payload: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None, str | None]:
    portfolio = payload.get("fundPortfolio") if payload else None
    asset_type = _clean_string(payload.get("assetType")) if payload else None
    if not isinstance(portfolio, dict):
        return [], [], None, exposure_basis(asset_type)

    countries = named_exposure_items(portfolio.get("countries"))
    regions = named_exposure_items(portfolio.get("regions"))
    return (
        countries,
        regions,
        _clean_string(portfolio.get("portfolioDate")),
        exposure_basis(asset_type),
    )


def numeric_exposure_items(
    values: dict[str, Any], *, excluded: set[str]
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key, value in values.items():
        if key in excluded:
            continue
        weight = to_float(value)
        if weight is None or weight <= 0:
            continue
        items.append(
            {
                "label": humanize_exposure_label(key),
                "weight_pct": round(weight, 6),
            }
        )
    return sorted(items, key=lambda item: item["weight_pct"], reverse=True)


def named_exposure_items(values: Any) -> list[dict[str, Any]]:
    if not isinstance(values, list):
        return []
    items: list[dict[str, Any]] = []
    for value in values:
        if not isinstance(value, dict):
            continue
        name = _clean_string(value.get("name"))
        weight = to_float(value.get("percent"))
        if not name or weight is None or weight <= 0:
            continue
        items.append(
            {
                "label": humanize_exposure_label(name),
                "weight_pct": round(weight, 6),
            }
        )
    return sorted(items, key=lambda item: item["weight_pct"], reverse=True)


def humanize_exposure_label(value: str) -> str:
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value).replace("_", " ")
    return " ".join(part.capitalize() for part in spaced.split())


def exposure_basis(value: Any) -> str | None:
    normalized = (_clean_string(value) or "").upper()
    if normalized == "EQUITY":
        return "equity"
    if normalized == "FIXEDINCOME":
        return "fixed_income"
    return normalized.lower() or None


def holding_records_from_position(position: dict[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for page_key in ("equityHoldingPage", "boldHoldingPage", "otherHoldingPage"):
        page = position.get(page_key) or {}
        if not isinstance(page, dict):
            continue
        holding_list = page.get("holdingList") or []
        if isinstance(holding_list, list):
            records.extend(
                record for record in holding_list if isinstance(record, dict)
            )
    return records


def price_records_from_nav(rows: Any, *, symbol: str = "morningstar") -> list:
    if not isinstance(rows, list):
        rows = [rows]
    fetched_at = datetime.now(UTC).isoformat()
    records = []
    nav_keys = ("nav", "NAV", "close", "value", "v")
    tr_keys = ("totalReturn", "total_return", "totalreturn", "adjClose", "adj_close")
    has_total_return = any(
        isinstance(row, dict) and any(row.get(k) is not None for k in tr_keys)
        for row in rows
    )
    for row in rows:
        if not isinstance(row, dict):
            records.append(row)
            continue
        # Presence matters: a malformed primary field must not become a fallback.
        nav = next((row[k] for k in nav_keys if k in row), None)
        adjusted = next((row[k] for k in tr_keys if k in row), None)
        records.append(
            {
                "trade_date": date_from_row(row),
                "close": nav,
                "adj_close": adjusted,
                "fetched_at": fetched_at,
            }
        )
    return validated_prices(
        "morningstar",
        symbol,
        records,
        basis="nav_total_return" if has_total_return else "nav",
    )


def profile_fields_from_payloads(
    fund_payload: dict[str, Any],
    raw_payloads: dict[str, Any],
) -> dict[str, Any]:
    payloads: list[Any] = [fund_payload, *raw_payloads.values()]
    name = _clean_string(fund_payload.get("name")) or first_text(
        payloads,
        ("legalName", "name", "longName"),
    )
    issuer = first_text(
        payloads,
        (
            "fundCompany",
            "managementCompany",
            "investmentProvider",
            "assetManager",
            "parentName",
            "advisorCompany",
            "adviserCompany",
            "brandingCompanyName",
            "companyName",
            "providerCompany",
        ),
    )
    currency = normalize_currency(
        first_text(
            payloads,
            (
                "currency",
                "currencyId",
                "baseCurrencyId",
                "shareClassCurrency",
                "tradingCurrency",
                "fundCurrency",
            ),
        )
    )
    asset_class = first_text(
        payloads,
        (
            "assetClass",
            "assetClassName",
            "broadCategoryName",
            "globalCategoryName",
            "categoryName",
            "morningstarCategory",
        ),
    )
    distribution_policy = distribution_policy_from_payloads(payloads, name)
    # La scheda tiene il TER in frazione (0.002 = 0.20%). Quasi tutte le chiavi
    # Morningstar sono invece in punti percentuali (0.2): si dividono qui, una
    # volta sola. 'onGoingCharge' del quote e' l'unica gia' in frazione e sta nel
    # ripiego, altrimenti il TER cambiava unita' a seconda dell'endpoint.
    expense_ratio = first_percent(
        payloads,
        (
            "totalExpenseRatio",
            "prospectusExpenseRatio",
            "netExpenseRatio",
            "annualReportNetExpenseRatio",
            "managementExpenseRatio",
            "ongoingCostActual",
            "ongoingCost",
            "ongoingCharges",
            "ongoingChargeActual",
            "priipsKidCosts",
            "expenseRatio",
            "fee",
        ),
    )
    if expense_ratio is not None:
        expense_ratio = round(expense_ratio / 100, 6)
    else:
        expense_ratio = quote_ongoing_charge_fraction(raw_payloads.get("quote"))

    return {
        "canonical_symbol": first_text(payloads, ("ticker", "symbol")),
        "isin": _clean_string(fund_payload.get("isin"))
        or first_text(payloads, ("isin",)),
        "name": name,
        "issuer": issuer,
        "issuer_url": issuer_homepage(payloads),
        "currency": currency,
        "quote_type": "ETF"
        if fund_payload.get("asset_type") == "etf"
        else fund_payload.get("asset_type"),
        "asset_class": asset_class,
        "expense_ratio": expense_ratio,
        "distribution_policy": distribution_policy,
        "morningstar_code": fund_payload.get("code"),
    }


def quote_ongoing_charge_fraction(quote_payload: Any) -> float | None:
    """TER dal quote, gia' in frazione come lo vuole la scheda.

    L'endpoint quote e' l'unico a esprimere 'onGoingCharge' in frazione
    (0.002 per lo 0.20%): serve solo da ripiego quando le chiavi in percento
    degli altri endpoint non ci sono.
    """
    value = to_float(
        display_value(find_by_key(quote_payload, {normalize_key("onGoingCharge")}))
    )
    if value is None or value < 0:
        return None
    return round(value, 6)


def issuer_homepage(payloads: list[Any]) -> str | None:
    """Homepage del gestore (ProviderCompany/AdvisorCompanies dello snapshot)."""
    text = first_text(payloads, ("homepage",))
    if not text:
        return None
    if re.match(r"^https?://", text, flags=re.IGNORECASE):
        return text
    return f"https://{text}"


def first_text(payloads: list[Any], aliases: tuple[str, ...]) -> str | None:
    normalized_aliases = {normalize_key(alias) for alias in aliases}
    for payload in payloads:
        value = find_by_key(payload, normalized_aliases)
        text = _clean_string(display_value(value))
        if text and text.lower() not in {"morningstar", "mstarpy", "null", "none"}:
            return text
    return None


def first_percent(payloads: list[Any], aliases: tuple[str, ...]) -> float | None:
    normalized_aliases = {normalize_key(alias) for alias in aliases}
    for payload in payloads:
        value = find_by_key(payload, normalized_aliases)
        parsed = to_float(display_value(value))
        if parsed is not None and parsed >= 0:
            return parsed
    return None


def distribution_policy_from_payloads(
    payloads: list[Any], name: str | None
) -> str | None:
    for alias in (
        "distributionPolicy",
        "dividendTreatment",
        "incomeTreatment",
        "distributionStatus",
        "distributionType",
    ):
        value = first_text(payloads, (alias,))
        inferred = distribution_policy_from_text(value)
        if inferred:
            return inferred

    distributing = find_by_key(payloads, {normalize_key("isDistributing")})
    if isinstance(distributing, bool):
        return "Distribuzione" if distributing else "Accumulazione"

    return distribution_policy_from_text(name)


def distribution_policy_from_text(value: Any) -> str | None:
    text = _clean_string(value)
    if not text:
        return None
    lowered = f" {text.lower()} "
    if re.search(
        r"\b(acc|accumulating|accumulazione|capitalisation|capitalization|capitalizing)\b",
        lowered,
    ) or re.search(r"\b\d+c\b", lowered):
        return "Accumulazione"
    if re.search(
        r"\b(dist|distributing|distribuzione|income|inc)\b", lowered
    ) or re.search(
        r"\b\d+d\b",
        lowered,
    ):
        return "Distribuzione"
    return None


def find_by_key(value: Any, normalized_aliases: set[str]) -> Any:
    if isinstance(value, dict):
        for key, item in value.items():
            if normalize_key(key) in normalized_aliases:
                return item
        for item in value.values():
            found = find_by_key(item, normalized_aliases)
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value:
            found = find_by_key(item, normalized_aliases)
            if found is not None:
                return found
    return None


def display_value(value: Any) -> Any:
    if isinstance(value, dict):
        for key in ("value", "displayAs", "displayName", "name", "label", "text"):
            if value.get(key) is not None:
                return value.get(key)
    return value


def normalize_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def date_from_row(row: dict[str, Any]) -> str | None:
    for key in ("date", "time", "timestamp", "asOfDate", "as_of_date", "d"):
        value = row.get(key)
        if value is None:
            continue
        if isinstance(value, (datetime, date)):
            return (
                value.date().isoformat()
                if isinstance(value, datetime)
                else value.isoformat()
            )
        try:
            if isinstance(value, (int, float)) and value > 10_000:
                return pd.to_datetime(value, unit="ms").date().isoformat()
            return pd.to_datetime(str(value)).date().isoformat()
        except Exception:  # noqa: BLE001, S112 - formato sconosciuto: si prova il prossimo
            continue
    return None


def position_metadata(position: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "userType",
        "secId",
        "masterPortfolioId",
        "assetType",
        "baseCurrencyId",
        "domicileCountryId",
        "portfolioLastestDateFooter",
        "topNCount",
        "numberOfHolding",
        "numberOfEquityHolding",
        "numberOfBondHolding",
        "numberOfOtherHolding",
        "numberOfEquityHoldingPer",
        "numberOfBondHoldingPer",
        "numberOfOtherHoldingPer",
        "portfolioSuppression",
        "holdingActiveShare",
        "holdingSummary",
    )
    return {
        field: jsonable(position.get(field)) for field in fields if field in position
    }


def position_pages(position: dict[str, Any]) -> dict[str, Any]:
    pages: dict[str, Any] = {}
    for page_key in ("equityHoldingPage", "boldHoldingPage", "otherHoldingPage"):
        page = position.get(page_key) or {}
        holdings = page.get("holdingList") if isinstance(page, dict) else []
        pages[page_key] = {
            "rows": len(holdings or []),
            "number_of_all_holdings": jsonable(page.get("numberOfAllHolding"))
            if isinstance(page, dict)
            else None,
            "number_of_current_page_holdings": jsonable(
                page.get("numberOfCurPageHolding")
            )
            if isinstance(page, dict)
            else None,
            "page_number": jsonable(page.get("pageNumber"))
            if isinstance(page, dict)
            else None,
            "page_size": jsonable(page.get("pageSize"))
            if isinstance(page, dict)
            else None,
            "total_page": jsonable(page.get("totalPage"))
            if isinstance(page, dict)
            else None,
            "previous_periods_date": jsonable(page.get("previousPeriodsDate"))
            if isinstance(page, dict)
            else None,
        }
    return pages


def portfolio_date(position: dict[str, Any]) -> str | None:
    summary = position.get("holdingSummary") or {}
    if isinstance(summary, dict):
        value = _clean_string(summary.get("portfolioDate"))
        if value:
            return value
    return _clean_string(position.get("portfolioLastestDateFooter"))


# Universi Morningstar dei fondi: ETF, aperti, chiusi, variable annuity, monetari.
FUND_INVESTMENT_TYPES = frozenset({"FE", "FO", "FC", "FV", "FM"})


def normalize_search_result(result: dict[str, Any]) -> dict[str, str | None] | None:
    """Normalizza una riga dello screener Morningstar.

    Lo screener restituisce {"type", "score", "value"}: 'type' distingue i titoli
    dalle categorie e dai settori, che vanno scartati.
    """
    if not isinstance(result, dict):
        return None
    if result.get("type") not in (None, "security"):
        return None

    fields = result.get("value")
    if not isinstance(fields, dict):
        # Forma {"fields": {...}, "meta": {...}}: la vedeva mstarpy 10 e la mostra
        # ancora l'esempio della documentazione di mstarpy 11 (screener_universe
        # rende i risultati di Morningstar cosi' come arrivano). Resta finche' una
        # ricerca vera non conferma che Morningstar non la manda piu'.
        fields = result.get("fields")
        meta = result.get("meta")
        if not isinstance(fields, dict) or not isinstance(meta, dict):
            return None
        fields = {**fields, **meta}

    investment_type = field_value(fields, "investmentType")
    if investment_type and investment_type.upper() not in FUND_INVESTMENT_TYPES:
        return None

    return {
        "ticker": field_value(fields, "ticker"),
        "isin": field_value(fields, "isin"),
        "name": field_value(fields, "name") or field_value(fields, "shortName"),
        "exchange": field_value(fields, "exchange"),
        "exchange_display": (
            field_display(fields, "exchange") or field_value(fields, "exchangeName")
        ),
        "currency": field_value(fields, "baseCurrency"),
        "investment_type": investment_type,
        "investment_type_display": field_display(fields, "investmentType"),
        "security_id": field_value(fields, "securityID"),
        "performance_id": field_value(fields, "performanceID"),
        "fund_id": field_value(fields, "fundID"),
        "master_portfolio_id": field_value(fields, "masterPortfolioID"),
        "universe": field_value(fields, "universe"),
    }


def identifiers_from_search_result(
    result: dict[str, Any] | None,
) -> dict[str, str | None]:
    if not isinstance(result, dict):
        return {}
    normalized = normalize_search_result(result)
    if not normalized:
        return {}
    return {
        "morningstar_security_id": normalized.get("security_id"),
        "morningstar_performance_id": normalized.get("performance_id"),
        "morningstar_fund_id": normalized.get("fund_id"),
        "morningstar_master_portfolio_id": normalized.get("master_portfolio_id"),
        "morningstar_universe": normalized.get("universe"),
    }


def clean_morningstar_identifiers(values: dict[str, Any]) -> dict[str, str]:
    aliases = {
        "morningstar_security_id": "security_id",
        "security_id": "security_id",
        "morningstar_performance_id": "performance_id",
        "performance_id": "performance_id",
        "morningstar_fund_id": "fund_id",
        "fund_id": "fund_id",
        "morningstar_master_portfolio_id": "master_portfolio_id",
        "master_portfolio_id": "master_portfolio_id",
        "morningstar_universe": "universe",
        "universe": "universe",
    }
    cleaned: dict[str, str] = {}
    for key, target_key in aliases.items():
        value = _clean_string(values.get(key))
        if value:
            cleaned[target_key] = value.upper()
    return cleaned


def morningstar_identifiers_match(
    normalized: dict[str, str | None],
    target: dict[str, str],
) -> bool:
    primary_keys = [
        "performance_id",
        "security_id",
        "fund_id",
        "master_portfolio_id",
    ]
    for key in primary_keys:
        expected = target.get(key)
        current = _clean_string(normalized.get(key))
        if expected and current and current.upper() == expected:
            return True
    return False


def field_value(fields: dict[str, Any], key: str) -> str | None:
    value = fields.get(key)
    if isinstance(value, dict):
        return _clean_string(value.get("value"))
    return _clean_string(value)


def field_display(fields: dict[str, Any], key: str) -> str | None:
    value = fields.get(key)
    if isinstance(value, dict):
        return _clean_string(value.get("displayAs"))
    return None


def result_type_label(result: dict[str, str | None]) -> str | None:
    value = (result.get("investment_type") or result.get("universe") or "").upper()
    display = result.get("investment_type_display")
    if value == "FE":
        return "ETF"
    if value == "FO":
        return display or "Open-end Fund"
    if value == "FC":
        return display or "Closed-end Fund"
    if value == "FM":
        return display or "Money Market Fund"
    return display or value or None


def market_search_payload(
    normalized: dict[str, str | None],
    *,
    item_range: int,
    cache_info: dict[str, Any],
    package_version: str | None,
    raw_result: dict[str, Any],
) -> dict[str, Any]:
    ticker = normalized.get("ticker")
    security_id = normalized.get("security_id")
    exchange = normalized.get("exchange_display") or normalized.get("exchange")
    raw = {
        **{key: value for key, value in normalized.items() if value is not None},
        "item_range": item_range,
        "provider": "morningstar",
        "package": "mstarpy",
        "package_version": package_version,
        "session_cache": cache_info,
        "search_result": jsonable(raw_result),
    }
    return {
        "provider": "morningstar",
        "symbol": ticker or security_id or normalized.get("isin"),
        "isin": normalized.get("isin"),
        "display_name": normalized.get("name") or "Strumento Morningstar",
        "secondary_identifier": security_id or ticker,
        "exchange_name": exchange,
        "quote_type": result_type_label(normalized),
        "currency": normalize_currency(normalized.get("currency")),
        "item_range": item_range,
        "morningstar_security_id": security_id,
        "morningstar_performance_id": normalized.get("performance_id"),
        "morningstar_fund_id": normalized.get("fund_id"),
        "morningstar_master_portfolio_id": normalized.get("master_portfolio_id"),
        "morningstar_universe": normalized.get("universe"),
        "morningstar_session_cache": str(cache_info.get("status")),
        "raw": raw,
    }


def dedupe_search_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for result in results:
        normalized = normalize_search_result(result)
        if not normalized:
            continue
        key = (
            normalized.get("performance_id")
            or normalized.get("security_id")
            or normalized.get("isin")
            or normalized.get("ticker")
            or ""
        ).upper()
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(result)
    return deduped


def listing_sort_key(result: dict[str, Any]) -> tuple[int, int]:
    """Prima Borsa Italiana, poi gli altri listing in euro, poi il resto.

    L'ordine dello screener Morningstar non ha alcun riguardo per chi compra:
    mette Singapore e Citta' del Messico davanti a Milano. Questa app e'
    italiana e opera in euro, quindi il listing che l'utente cerca quasi
    sempre e' XMIL; a parita' di gruppo l'ordine dello screener si conserva
    (il sort e' stabile).
    """
    raw = result.get("raw") if isinstance(result.get("raw"), dict) else {}
    exchange = str(raw.get("exchange") or "").upper()
    currency = str(result.get("currency") or "").upper()
    return (
        0 if exchange == "XMIL" else 1,
        0 if currency == "EUR" else 1,
    )


def dedupe_market_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for result in results:
        key = (
            result.get("morningstar_performance_id")
            or result.get("morningstar_security_id")
            or result.get("morningstar_fund_id")
            or result.get("symbol")
            or result.get("secondary_identifier")
            or result.get("item_range")
            or ""
        )
        key = str(key).upper()
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(result)
    return deduped


def escape_query(value: str) -> str:
    return value.replace("'", "\\'")


def to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:  # noqa: BLE001, S110 - pd.isna non si applica a ogni tipo
        pass
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def jsonable(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:  # noqa: BLE001, S110 - pd.isna non si applica a ogni tipo
        pass
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:  # noqa: BLE001 - senza item() si usa il testo
            return str(value)
    return value
