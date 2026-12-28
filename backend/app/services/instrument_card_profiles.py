"""Profili dei provider (Morningstar, simpletools) e completezza della scheda."""

from __future__ import annotations

from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.schemas.instrument_card import (
    InstrumentCardDraft,
    InstrumentCardPreviewRequest,
    InstrumentCardPreviewResponse,
    InstrumentCardStatus,
    InstrumentCardUpdateRequest,
)
from app.services.borsa_italiana import (
    BorsaItalianaDataError,
    BorsaItalianaNotFoundError,
)
from app.services.errors import ServiceError
from app.services.instrument_search import normalize_isin
from app.services.mef import MefDataError
from app.services.morningstar import MorningstarDataError
from app.services.simpletools import (
    SIMPLETOOLS_FIRST,
    SimpleToolsDataError,
    SimpleToolsNotFoundError,
)


class InstrumentCardProfiles:
    """Lettura dei profili dei provider per creare e aggiornare le schede."""

    def _security_profile(
        self, isin: str, kind: str
    ) -> tuple[dict[str, Any], list[str]]:
        service = (
            self.borsa_italiana_service if kind == "bond" else self.certificate_service
        )
        profile: dict[str, Any] = {}
        sources: dict[str, Any] = {}
        warnings: list[str] = []
        # Da quale fonte viene ogni campo: il modulo "Nuovo strumento" lo dice
        # accanto all'etichetta.
        field_sources: dict[str, str] = {}
        try:
            found = service.fetch_profile(isin)
            if found.get("isin") and found["isin"] != isin:
                raise BorsaItalianaDataError(
                    "La fonte ha restituito un ISIN diverso da quello richiesto."
                )
            profile = {key: value for key, value in found.items() if has_value(value)}
            field_sources.update(dict.fromkeys(profile, "borsaitaliana"))
            if profile:
                sources["borsaitaliana"] = {"isin": isin, "profile": dict(profile)}
            else:
                warnings.append(
                    diagnostic_warning(
                        "instrument_cards.anagrafica_non_trovata_su_borsa.227858",
                        "Anagrafica non trovata su Borsa Italiana.",
                        isin=isin,
                    )
                )
        except BorsaItalianaNotFoundError:
            warnings.append(
                diagnostic_warning(
                    "instrument_cards.anagrafica_non_trovata_su_borsa.18846d",
                    "Anagrafica non trovata su Borsa Italiana; lo storico prezzi potrebbe essere ancora disponibile.",
                    isin=isin,
                )
            )
        except BorsaItalianaDataError as exc:
            warnings.append(
                diagnostic_warning(
                    "instrument_cards.anagrafica_borsa_italiana_non_disponibile.0eb87f",
                    f"Anagrafica Borsa Italiana non disponibile: {exc}",
                    isin=isin,
                )
            )

        if kind == "bond":
            # Emissione e rimborso ci sono solo qui; Borsa Italiana prevale
            # sugli altri campi, che questa fonte completa se mancano. La
            # scadenza no: qui ha l'anno a quattro cifre, su Borsa Italiana a
            # due ('30/06/20' per un titolo del 2120).
            try:
                terms = self.simpletools_service.fetch_profile(isin)
                sources.update(terms.pop("raw_sources", {}))
                for key, value in terms.items():
                    if has_value(value) and (
                        key in SIMPLETOOLS_FIRST or not has_value(profile.get(key))
                    ):
                        profile[key] = value
                        field_sources[key] = "simpletools"
            except SimpleToolsNotFoundError:
                warnings.append(
                    diagnostic_warning(
                        "instrument_cards.emissione_non_trovata_su_simpletools",
                        "Prezzo e data di emissione non trovati su "
                        "simpletoolsforinvestors: puoi inserirli a mano.",
                        isin=isin,
                    )
                )
            except SimpleToolsDataError as exc:
                warnings.append(
                    diagnostic_warning(
                        "instrument_cards.simpletools_non_disponibile",
                        f"Prezzo e data di emissione non disponibili: {exc}",
                        isin=isin,
                    )
                )

        needed = (
            "name",
            "currency",
            "issuer",
            "maturity_date",
            "coupon_rate",
            "coupon_frequency",
            "issuer_type",
        )
        if kind == "bond" and any(
            not has_value(profile.get(field)) for field in needed
        ):
            try:
                historical = self.mef_service.fetch_profile(isin)
                if historical:
                    if historical.get("isin") != isin:
                        raise MefDataError(
                            "L'archivio MEF ha restituito un ISIN diverso da quello richiesto."
                        )
                    sources.update(historical.pop("raw_sources", {}))
                    for key, value in historical.items():
                        if not has_value(profile.get(key)) and has_value(value):
                            profile[key] = value
                            field_sources[key] = "mef"
                    warnings.extend(sources.get("mef", {}).get("warnings", []))
                else:
                    warnings.append(
                        diagnostic_warning(
                            "instrument_cards.isin_non_presente_nei_documenti.6cd46e",
                            "ISIN non presente nei documenti MEF supportati (archivio iniziale: 31/01/2024). La copertura storica è parziale; puoi completare i dati a mano.",
                            isin=isin,
                        )
                    )
            except MefDataError as exc:
                warnings.append(
                    diagnostic_warning(
                        "instrument_cards.puoi_completare_i_dati_a.4ef86d",
                        f"{exc} Puoi completare i dati a mano.",
                        isin=isin,
                    )
                )
        profile["provider_source"] = (
            "borsaitaliana"
            if "borsaitaliana" in sources
            else "simpletools"
            if "simpletools" in sources
            else "mef"
            if "mef" in sources
            else "manual"
        )
        profile["raw_sources"] = {
            **sources,
            "lookup": {
                "isin": isin,
                "warnings": warnings,
                "field_sources": field_sources,
            },
        }
        return profile, warnings

    def _preview_security(
        self, payload: InstrumentCardPreviewRequest
    ) -> InstrumentCardPreviewResponse:
        try:
            isin = normalize_isin(payload.identifier)
            manual = InstrumentCardUpdateRequest(
                **{
                    field: value
                    for field, value in payload.manual_fields.items()
                    if field in _SECURITY_MANUAL_FIELDS and has_value(value)
                }
            ).model_dump(mode="json", exclude_unset=True)
        except ValueError as exc:
            raise InstrumentCardError(str(exc)) from exc
        kind = payload.instrument_type
        data, warnings = self._security_profile(isin, kind)
        data.update(manual)
        data.update(
            primary_identifier=isin,
            primary_identifier_type="isin",
            isin=isin,
            instrument_type=kind,
        )
        if kind == "bond":
            data["asset_class"] = "Obbligazionario"
        missing = [
            field
            for field in _security_useful_fields(kind)
            if not has_value(data.get(field))
        ]
        data["status"] = resolve_status(data, explicit_status=None)
        field_sources = {
            field: source
            for field, source in data["raw_sources"]["lookup"]["field_sources"].items()
            if field not in manual
        }
        return InstrumentCardPreviewResponse(
            draft=InstrumentCardDraft(
                **data,
                missing_fields=missing,
                warnings=warnings,
                field_sources=field_sources,
            ),
            warnings=warnings,
        )

    def _load_morningstar_profile(
        self,
        isin: str,
        *,
        item_range: int,
        morningstar_identifiers: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], list[str]]:
        try:
            profile = self.morningstar_service.fetch_profile(
                isin,
                item_range=item_range,
                morningstar_identifiers=morningstar_identifiers,
            )
        except MorningstarDataError as exc:
            return {}, [
                diagnostic_warning(
                    "instrument_cards.profile_unavailable",
                    f"Profilo Morningstar non disponibile: {exc}",
                    isin=isin,
                )
            ]

        fields = {
            key: value
            for key, value in profile.fields.items()
            if value is not None and value != ""
        }
        raw_sources = {
            "morningstar": {
                **profile.raw_metadata,
                "normalized_profile": fields,
                "diagnostics": profile.diagnostics,
            }
        }
        return {
            **fields,
            "provider_source": "morningstar",
            "morningstar_item_range": profile.item_range,
            "raw_sources": raw_sources,
        }, []

    def _resolve_first_morningstar_result(self, isin: str):
        try:
            results = self.morningstar_service.resolve_isin(isin, limit=10)
        except MorningstarDataError:
            return None
        if not results:
            return None
        from app.schemas.instrument_card import InstrumentSearchResult

        selected = _best_morningstar_result(results)
        return InstrumentSearchResult(
            symbol=selected.get("symbol"),
            isin=selected.get("isin"),
            item_range=int(selected.get("item_range") or 0),
            morningstar_security_id=selected.get("morningstar_security_id"),
            morningstar_performance_id=selected.get("morningstar_performance_id"),
            morningstar_fund_id=selected.get("morningstar_fund_id"),
            morningstar_master_portfolio_id=selected.get(
                "morningstar_master_portfolio_id"
            ),
            morningstar_universe=selected.get("morningstar_universe"),
            name=str(
                selected.get("display_name")
                or selected.get("name")
                or "Strumento Morningstar"
            ),
            issuer=None,
            exchange=selected.get("exchange_name"),
            currency=selected.get("currency"),
            quote_type=selected.get("quote_type"),
            source="morningstar",
            confidence=0.98,
            raw=selected.get("raw")
            if isinstance(selected.get("raw"), dict)
            else selected,
        )

    def _merge_first_morningstar_result(
        self, card_data: dict[str, Any], isin: str
    ) -> dict[str, Any]:
        if morningstar_identifiers_from_data(card_data) or (
            card_data.get("yahoo_symbol") and card_data.get("exchange")
        ):
            return card_data
        selected = self._resolve_first_morningstar_result(isin)
        if selected is None:
            return card_data
        merged = dict(card_data)
        for field, value in {
            "canonical_symbol": selected.symbol,
            "isin": selected.isin or isin,
            "morningstar_security_id": selected.morningstar_security_id,
            "morningstar_performance_id": selected.morningstar_performance_id,
            "morningstar_fund_id": selected.morningstar_fund_id,
            "morningstar_master_portfolio_id": selected.morningstar_master_portfolio_id,
            "morningstar_universe": selected.morningstar_universe,
            "name": selected.name,
            "currency": selected.currency,
            "exchange": selected.exchange,
            "quote_type": selected.quote_type,
            "provider_source": selected.source,
            "morningstar_item_range": selected.item_range,
        }.items():
            if has_value(value) and not has_value(merged.get(field)):
                merged[field] = value
        raw_sources = dict(merged.get("raw_sources") or {})
        raw_sources["morningstar"] = selected.raw or selected.model_dump(mode="json")
        merged["raw_sources"] = raw_sources
        return merged


class InstrumentCardError(ServiceError):
    pass


_SECURITY_MANUAL_FIELDS = {
    "name",
    "currency",
    "issuer",
    "country",
    "description",
    "yahoo_symbol",
    "maturity_date",
    "coupon_rate",
    "coupon_frequency",
    "issuer_type",
    "redemption_price",
    "issue_date",
    "issue_price",
}


def _security_useful_fields(kind: str) -> tuple[str, ...]:
    common = ("name", "isin", "currency", "issuer", "maturity_date")
    return common + (
        ("coupon_rate", "coupon_frequency", "issuer_type") if kind == "bond" else ()
    )


def required_fields(card_data: dict[str, Any]) -> list[str]:
    instrument_type = str(card_data.get("instrument_type") or "etf")
    if str(card_data.get("primary_identifier_type") or "") == "name":
        # Uno strumento senza ISIN (una polizza, un fondo non quotato): il nome
        # e' la sua identita'.
        return ["name"]
    if instrument_type == "index":
        return ["name", "yahoo_symbol"]
    if instrument_type == "stock":
        # Anche per le azioni l'ISIN e' identita' anagrafica, non un extra:
        # senza, la scheda non si riconcilia con estratti conto e ricerche
        # per ISIN.
        return ["name", "yahoo_symbol", "isin"]
    return ["name", "isin"]


def missing_card_fields(card_data: dict[str, Any]) -> list[str]:
    required_for_save = required_fields(card_data)
    useful_fields = [
        "canonical_symbol",
        "issuer",
        "domicile",
        "currency",
        "exchange",
        "asset_class",
        "expense_ratio",
        "distribution_policy",
    ]
    missing = [
        field for field in required_for_save if not has_value(card_data.get(field))
    ]
    missing.extend(
        field for field in useful_fields if not has_value(card_data.get(field))
    )
    return missing


def resolve_status(
    card_data: dict[str, Any],
    explicit_status: InstrumentCardStatus | None,
) -> InstrumentCardStatus:
    if explicit_status in {"draft", "archived"}:
        return explicit_status
    if any(not has_value(card_data.get(field)) for field in required_fields(card_data)):
        return "needs_review"
    return "active"


def validate_minimum_card(card_data: dict[str, Any]) -> None:
    missing_minimum = [
        field
        for field in required_fields(card_data)
        if not has_value(card_data.get(field))
    ]
    if missing_minimum:
        joined = ", ".join(missing_minimum)
        raise InstrumentCardError(
            f"Impossibile salvare la scheda: mancano i campi minimi {joined}."
        )
    instrument_type = str(card_data.get("instrument_type") or "etf")
    if instrument_type == "index":
        return
    if str(card_data.get("primary_identifier_type") or "") == "name":
        return
    try:
        normalize_isin(card_data.get("isin"))
    except ValueError as exc:
        raise InstrumentCardError(str(exc)) from exc


def has_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def int_or_zero(value: Any) -> int:
    try:
        parsed = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(parsed, 0)


def merge_morningstar_profile(
    base_data: dict[str, Any],
    profile_data: dict[str, Any],
) -> dict[str, Any]:
    if not profile_data:
        return base_data

    merged = dict(base_data)
    for field in [
        "canonical_symbol",
        "isin",
        "morningstar_security_id",
        "morningstar_performance_id",
        "morningstar_fund_id",
        "morningstar_master_portfolio_id",
        "morningstar_universe",
        "name",
        "issuer",
        "currency",
        "quote_type",
        "asset_class",
        "expense_ratio",
        "distribution_policy",
        "provider_source",
        "morningstar_item_range",
    ]:
        value = profile_data.get(field)
        if has_value(value):
            if field == "issuer" and str(value).lower() in {"morningstar", "mstarpy"}:
                continue
            merged[field] = value

    if has_value(merged.get("isin")):
        merged["primary_identifier"] = merged["isin"]
        merged["primary_identifier_type"] = "isin"

    raw_sources = dict(merged.get("raw_sources") or {})
    raw_sources.update(profile_data.get("raw_sources") or {})
    merged["raw_sources"] = raw_sources
    return merged


def morningstar_identifiers_from_data(data: dict[str, Any]) -> dict[str, Any]:
    return {
        key: data.get(key)
        for key in [
            "morningstar_security_id",
            "morningstar_performance_id",
            "morningstar_fund_id",
            "morningstar_master_portfolio_id",
            "morningstar_universe",
        ]
        if has_value(data.get(key))
    }


def _best_morningstar_result(results: list[dict[str, Any]]) -> dict[str, Any]:
    def score(result: dict[str, Any]) -> tuple[int, int]:
        quote_type = str(result.get("quote_type") or "").upper()
        has_ticker = 1 if has_value(result.get("symbol")) else 0
        if "ETF" in quote_type:
            return 2, has_ticker
        if "FUND" in quote_type:
            return 1, has_ticker
        return 0, has_ticker

    return max(results, key=score)
