from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.db.cache import (
    get_current_quote,
)
from app.db.connection import transaction
from app.db.instrument_cards import (
    delete_instrument_card,
    find_instrument_card_candidates,
    get_asset_allocation,
    get_exposure_override,
    insert_instrument_card,
    list_instrument_cards,
    require_instrument_card,
    update_instrument_card,
)
from app.schemas.instrument_card import (
    InstrumentCardConflictCheckRequest,
    InstrumentCardConflictCheckResponse,
    InstrumentCardConflictInfo,
    InstrumentCardCreateRequest,
    InstrumentCardDetail,
    InstrumentCardDraft,
    InstrumentCardListResponse,
    InstrumentCardPreviewRequest,
    InstrumentCardPreviewResponse,
    InstrumentCardStatus,
    InstrumentCardSummary,
    InstrumentCardUpdateRequest,
)
from app.schemas.market import (
    QuoteResult,
)
from app.services.borsa_italiana import (
    BorsaItalianaCertificateService,
    BorsaItalianaDataError,
    BorsaItalianaDataService,
)
from app.services.current_quotes import refresh_quote
from app.services.errors import ConflictError, NotFoundError, ServiceError
from app.services.exposure import describe as describe_exposure
from app.services.instrument_card_conflicts import (
    card_conflict_summary,
    classify_creation_conflict,
)
from app.services.instrument_card_prices import InstrumentCardPrices
from app.services.instrument_card_profiles import (
    InstrumentCardError,
    InstrumentCardProfiles,
    has_value,
    int_or_zero,
    merge_morningstar_profile,
    missing_card_fields,
    morningstar_identifiers_from_data,
    resolve_status,
    validate_minimum_card,
)
from app.services.instrument_metadata import enrich_card_data
from app.services.instrument_search import normalize_isin
from app.services.mef import MefDataService
from app.services.morningstar import MorningstarDataService
from app.services.price_routing import (
    yahoo_symbol_for_card as _yahoo_symbol_for_card,
)
from app.services.quotes import fetch_yahoo_profile
from app.services.simpletools import (
    SIMPLETOOLS_FIRST,
    SimpleToolsDataError,
    SimpleToolsDataService,
)
from app.services.text import clean_text as _clean_text

#: Un'istanza sola: l'indice ISIN -> pagina si scarica una volta a settimana.
_SIMPLETOOLS = SimpleToolsDataService()


class InstrumentCardService(InstrumentCardPrices, InstrumentCardProfiles):
    def __init__(
        self,
        morningstar_service: MorningstarDataService | None = None,
        borsa_italiana_service: BorsaItalianaDataService | None = None,
        certificate_service: BorsaItalianaCertificateService | None = None,
        mef_service: MefDataService | None = None,
        simpletools_service: SimpleToolsDataService | None = None,
    ) -> None:
        self.morningstar_service = morningstar_service or MorningstarDataService()
        self.borsa_italiana_service = (
            borsa_italiana_service or BorsaItalianaDataService()
        )
        self.certificate_service = (
            certificate_service or BorsaItalianaCertificateService()
        )
        self.mef_service = mef_service or MefDataService()
        # Condiviso: tiene in memoria l'indice dei titoli del sito.
        self.simpletools_service = simpletools_service or _SIMPLETOOLS

    def preview(
        self, payload: InstrumentCardPreviewRequest
    ) -> InstrumentCardPreviewResponse:
        if payload.instrument_type in {"bond", "certificate"}:
            return self._preview_security(payload)
        selected = payload.selected_result
        manual_fields = payload.manual_fields or {}
        try:
            isin = normalize_isin(payload.identifier)
        except ValueError as exc:
            raise InstrumentCardError(str(exc)) from exc

        draft_data: dict[str, Any] = {
            "primary_identifier": isin,
            "primary_identifier_type": "isin",
            "canonical_symbol": None,
            "isin": isin,
            "name": None,
            "provider_source": None,
            "morningstar_item_range": 0,
            "status": "active",
            "raw_sources": {},
        }

        if selected is None:
            selected = self._resolve_first_morningstar_result(isin)

        if selected is not None:
            if selected.isin and selected.isin != isin:
                raise InstrumentCardError(
                    "Il risultato Morningstar selezionato non corrisponde all'ISIN cercato."
                )
            draft_data.update(
                {
                    "canonical_symbol": selected.symbol,
                    "isin": selected.isin or isin,
                    "morningstar_security_id": selected.morningstar_security_id,
                    "morningstar_performance_id": selected.morningstar_performance_id,
                    "morningstar_fund_id": selected.morningstar_fund_id,
                    "morningstar_master_portfolio_id": selected.morningstar_master_portfolio_id,
                    "morningstar_universe": selected.morningstar_universe,
                    "name": selected.name,
                    "issuer": selected.issuer,
                    "currency": selected.currency,
                    "exchange": selected.exchange,
                    "quote_type": selected.quote_type,
                    "provider_source": selected.source,
                    "morningstar_item_range": selected.item_range,
                    "raw_sources": {
                        selected.source: selected.raw
                        or selected.model_dump(mode="json")
                    },
                }
            )
            profile_data, profile_warnings = self._load_morningstar_profile(
                isin,
                item_range=selected.item_range,
                morningstar_identifiers=morningstar_identifiers_from_data(draft_data),
            )
            draft_data = merge_morningstar_profile(draft_data, profile_data)
            # La homepage del gestore esiste solo in anteprima: al salvataggio
            # il frontend la trasforma in un link issuer_page, non e' una
            # colonna della scheda.
            if has_value(profile_data.get("issuer_url")):
                draft_data["issuer_url"] = profile_data["issuer_url"]
            profile_warning_messages = profile_warnings
        else:
            profile_warning_messages = []

        draft_data = enrich_card_data(draft_data)

        for field, value in manual_fields.items():
            # Un null dal form e' una casella vuota, non la richiesta di
            # cancellare cio' che il profilo provider ha appena compilato:
            # sovrascrivendo si perdeva il TER appena scaricato.
            if value is None:
                continue
            if field in _MANUAL_PREVIEW_FIELDS:
                draft_data[field] = value

        draft_data = enrich_card_data(draft_data)
        draft_data["instrument_type"] = _instrument_type_from_quote_type(
            draft_data.get("quote_type")
        )
        if not has_value(draft_data.get("yahoo_symbol")):
            draft_data["yahoo_symbol"] = _yahoo_symbol_for_card(draft_data)

        missing_fields = missing_card_fields(draft_data)
        draft_data["status"] = resolve_status(draft_data, explicit_status=None)

        warnings = []
        warnings.extend(profile_warning_messages)
        if "isin" in missing_fields:
            warnings.append(
                diagnostic_warning(
                    "instrument_cards.per_salvare_la_scheda_serve.9a750d",
                    "Per salvare la scheda serve almeno l'ISIN.",
                )
            )
        if "name" in missing_fields:
            warnings.append(
                diagnostic_warning(
                    "instrument_cards.per_salvare_la_scheda_serve.c12c68",
                    "Per salvare la scheda serve almeno il nome dello strumento.",
                )
            )

        return InstrumentCardPreviewResponse(
            draft=InstrumentCardDraft(
                **draft_data,
                missing_fields=missing_fields,
                warnings=warnings,
            ),
            link_candidates=[],
            warnings=warnings,
        )

    def create(self, payload: InstrumentCardCreateRequest) -> InstrumentCardDetail:
        card_data = payload.model_dump(mode="json")
        links = card_data.pop("links", [])
        allow_additional_listing = bool(
            card_data.pop("allow_additional_listing", False)
        )
        explicit_status = (
            payload.status if "status" in payload.model_fields_set else None
        )
        if payload.primary_identifier_type == "name":
            return self._create_unlisted(card_data, links, explicit_status)
        if payload.instrument_type in {"index", "stock"}:
            return self._create_yahoo_card(
                card_data,
                links=links,
                explicit_status=explicit_status,
                total_return_set="total_return" in payload.model_fields_set,
                instrument_type=payload.instrument_type,
                allow_additional_listing=allow_additional_listing,
            )
        if payload.instrument_type in ("bond", "certificate"):
            return self._create_isin_security(
                card_data,
                payload.instrument_type,
                links=links,
                explicit_status=explicit_status,
                allow_additional_listing=allow_additional_listing,
            )
        try:
            isin = normalize_isin(
                card_data.get("isin") or card_data.get("primary_identifier")
            )
        except ValueError as exc:
            raise InstrumentCardError(str(exc)) from exc
        card_data["isin"] = isin
        card_data["primary_identifier"] = isin
        card_data["primary_identifier_type"] = "isin"
        card_data["morningstar_item_range"] = int_or_zero(
            card_data.get("morningstar_item_range")
        )
        explicit_listing = {
            key: card_data[key]
            for key in (
                "canonical_symbol",
                "yahoo_symbol",
                "currency",
                "exchange",
                "morningstar_security_id",
                "morningstar_performance_id",
                "morningstar_fund_id",
            )
            if key in payload.model_fields_set and has_value(card_data.get(key))
        }
        if (
            card_data.get("yahoo_symbol")
            and card_data.get("exchange")
            and not morningstar_identifiers_from_data(card_data)
        ):
            profile_data = {}
            card_data["price_provider"] = "yahoo"
        else:
            card_data = self._merge_first_morningstar_result(card_data, isin)
            profile_data, _profile_warnings = self._load_morningstar_profile(
                isin,
                item_range=int_or_zero(card_data.get("morningstar_item_range")),
                morningstar_identifiers=morningstar_identifiers_from_data(card_data),
            )
        card_data = merge_morningstar_profile(card_data, profile_data)
        card_data.update(explicit_listing)
        card_data = enrich_card_data(card_data)
        if "instrument_type" not in payload.model_fields_set:
            card_data["instrument_type"] = _instrument_type_from_quote_type(
                card_data.get("quote_type")
            )
        if not has_value(card_data.get("yahoo_symbol")):
            card_data["yahoo_symbol"] = _yahoo_symbol_for_card(card_data)
        card_data["status"] = resolve_status(card_data, explicit_status=explicit_status)

        validate_minimum_card(card_data)

        return self._insert_after_conflict_check(
            card_data,
            links,
            allow_additional_listing=allow_additional_listing,
        )

    def _create_yahoo_card(
        self,
        card_data: dict[str, Any],
        *,
        links: list[dict[str, Any]],
        explicit_status: InstrumentCardStatus | None,
        total_return_set: bool,
        instrument_type: str,
        allow_additional_listing: bool,
    ) -> InstrumentCardDetail:
        card_data["price_provider"] = "yahoo"
        symbol = _clean_text(
            card_data.get("yahoo_symbol")
            or card_data.get("canonical_symbol")
            or card_data.get("primary_identifier")
        )
        if not symbol:
            if instrument_type == "stock":
                raise InstrumentCardError(
                    "Per una scheda azione serve il ticker Yahoo Finance (es. ENEL.MI, AAPL)."
                )
            raise InstrumentCardError(
                "Per una scheda indice serve il ticker Yahoo Finance (es. ^GSPC, ^SP500TR)."
            )
        symbol = symbol.upper()

        card_data["instrument_type"] = instrument_type
        card_data["yahoo_symbol"] = symbol
        card_data["canonical_symbol"] = card_data.get("canonical_symbol") or symbol
        card_data["provider_source"] = "yahoo"

        if instrument_type == "stock":
            if not has_value(card_data.get("isin")):
                raise InstrumentCardError(
                    "Per una scheda azione serve l'ISIN (es. IT0005239360)."
                )
            try:
                isin = normalize_isin(card_data.get("isin"))
            except ValueError as exc:
                raise InstrumentCardError(str(exc)) from exc
            card_data["isin"] = isin
            card_data["primary_identifier"] = isin
            card_data["primary_identifier_type"] = "isin"
        else:
            card_data["isin"] = None
            card_data["primary_identifier"] = symbol
            card_data["primary_identifier_type"] = "ticker"

        # Alla creazione vince quello che hai scritto tu: stai compilando un
        # modulo, e un profilo che cancella la casella appena riempita e' un
        # modulo che si rimangia l'input. Al refresh e' l'opposto, e la ragione
        # sta li' (_refresh_yahoo_metadata).
        profile = fetch_yahoo_profile(symbol)
        card_data.update(
            _merge_yahoo_profile(
                card_data,
                profile,
                instrument_type=instrument_type,
                overwrite=False,
            )
        )

        if instrument_type == "index" and not total_return_set:
            card_data["total_return"] = _guess_total_return(card_data.get("name"))
        if instrument_type == "stock" and not has_value(card_data.get("asset_class")):
            card_data["asset_class"] = "Azionario"

        card_data["status"] = resolve_status(card_data, explicit_status=explicit_status)
        validate_minimum_card(card_data)

        return self._insert_after_conflict_check(
            card_data,
            links,
            allow_additional_listing=allow_additional_listing,
        )

    def _create_isin_security(
        self,
        card_data: dict[str, Any],
        instrument_type: str,
        *,
        links: list[dict[str, Any]],
        explicit_status: InstrumentCardStatus | None,
        allow_additional_listing: bool,
    ) -> InstrumentCardDetail:
        """Obbligazione o certificato, a partire dall'ISIN.

        Morningstar e Yahoo non li quotano per ISIN; Borsa Italiana si', e ne
        pubblica anche l'anagrafica (per un certificato: sottostante, barriere,
        nominale). Quello che la scheda non espone -- o che l'utente ha gia'
        scritto -- resta a mano.
        """
        try:
            isin = normalize_isin(
                card_data.get("isin") or card_data.get("primary_identifier")
            )
        except ValueError as exc:
            raise InstrumentCardError(str(exc)) from exc

        card_data["instrument_type"] = instrument_type
        card_data["isin"] = isin
        card_data["primary_identifier"] = isin
        card_data["primary_identifier_type"] = "isin"

        profile, _ = self._security_profile(isin, instrument_type)
        card_data["raw_sources"] = {
            **profile.pop("raw_sources", {}),
            **card_data.get("raw_sources", {}),
        }
        # I campi digitati vincono: si riempiono solo i vuoti, come per il
        # profilo Yahoo delle azioni.
        for field, value in profile.items():
            if has_value(value) and not has_value(card_data.get(field)):
                card_data[field] = value
        card_data["provider_source"] = card_data.get("provider_source") or (
            "borsaitaliana" if profile else "manual"
        )
        if instrument_type == "bond":
            if has_value(card_data.get("yahoo_symbol")):
                card_data["yahoo_symbol"] = (
                    str(card_data["yahoo_symbol"]).strip().upper()
                )
            if not has_value(card_data.get("asset_class")):
                card_data["asset_class"] = "Obbligazionario"
        # Un certificato invece nasce senza classe di attivo: non e' azionario
        # ne' obbligazionario, e nelle ripartizioni pesa nel bucket suo (vedi
        # _position_asset_allocation).

        card_data["status"] = resolve_status(card_data, explicit_status=explicit_status)
        validate_minimum_card(card_data)

        return self._insert_after_conflict_check(
            card_data,
            links,
            allow_additional_listing=allow_additional_listing,
        )

    def _create_unlisted(
        self,
        card_data: dict[str, Any],
        links: list[dict[str, Any]],
        explicit_status: InstrumentCardStatus | None,
    ) -> InstrumentCardDetail:
        """Uno strumento senza ISIN: una polizza, un fondo non quotato.

        Si identifica per nome, nessuna fonte lo conosce e i prezzi non si
        scaricano: si scrivono a mano, o si calcolano da un rendimento fisso
        (fixed_yield). Solo come fondo: un'azione o un'obbligazione senza ISIN
        non si riconcilierebbe con nessun estratto conto.
        """
        from app.db.connection import get_connection
        from app.services import fixed_yield

        if card_data.get("instrument_type") != "fund":
            raise InstrumentCardError(
                "Senza ISIN si crea solo un fondo (polizza, fondo non quotato)."
            )
        if has_value(card_data.get("isin")):
            raise InstrumentCardError(
                "Uno strumento con l'ISIN va creato dall'ISIN, non dal nome."
            )
        name = " ".join(
            str(
                card_data.get("name") or card_data.get("primary_identifier") or ""
            ).split()
        )
        if not name:
            raise InstrumentCardError("Indica il nome dello strumento.")
        card_data.update(
            name=name,
            primary_identifier=name,
            primary_identifier_type="name",
            isin=None,
            yahoo_symbol=None,
            canonical_symbol=None,
            morningstar_security_id=None,
            price_provider=None,
            currency=(card_data.get("currency") or "EUR").upper(),
            provider_source="manual",
            holdings_download_policy="not_applicable",
            morningstar_item_range=0,
        )
        try:
            fixed_yield.check_terms(card_data)
        except ServiceError as exc:
            raise InstrumentCardError(str(exc)) from exc
        card_data["status"] = resolve_status(card_data, explicit_status=explicit_status)
        with transaction():
            with get_connection() as connection:
                same = connection.execute(
                    "SELECT id FROM instrument_cards WHERE primary_identifier_type ="
                    " 'name' AND lower(primary_identifier) = lower(?)",
                    (name,),
                ).fetchone()
            if same is not None:
                raise ConflictError(
                    f"Esiste già uno strumento senza ISIN chiamato «{name}».",
                    code="duplicate_card",
                )
            created = insert_instrument_card(card_data, links=links)
        if fixed_yield.has_fixed_yield(created):
            fixed_yield.sync_prices(created["id"], created)
        return InstrumentCardDetail(**created)

    def _insert_after_conflict_check(
        self,
        card_data: dict[str, Any],
        links: list[dict[str, Any]],
        *,
        allow_additional_listing: bool,
    ) -> InstrumentCardDetail:
        # BEGIN IMMEDIATE serializza controllo e INSERT anche con richieste
        # concorrenti; non serve un vincolo UNIQUE che invaliderebbe i
        # duplicati storici gia' presenti.
        with transaction():
            candidates = find_instrument_card_candidates(
                isin=_clean_text(card_data.get("isin")),
                morningstar_security_id=_clean_text(
                    card_data.get("morningstar_security_id")
                ),
                yahoo_symbol=_clean_text(card_data.get("yahoo_symbol")),
            )
            conflict = classify_creation_conflict(card_data, candidates)
            if conflict is not None:
                code, message, existing_cards = conflict
                if (
                    code != "same_instrument_other_listing"
                    or not allow_additional_listing
                ):
                    raise ConflictError(
                        message,
                        code=code,
                        context={
                            "existing_cards": [
                                card_conflict_summary(card) for card in existing_cards
                            ],
                            "requested_listing": card_conflict_summary(card_data),
                        },
                    )

            created = insert_instrument_card(card_data, links=links)
        return InstrumentCardDetail(**created)

    def check_conflict(
        self, payload: InstrumentCardConflictCheckRequest
    ) -> InstrumentCardConflictCheckResponse:
        """Il conflitto che la creazione solleverebbe, senza scaricare nulla."""
        requested = payload.model_dump(mode="json")
        for key in ("isin", "yahoo_symbol", "canonical_symbol"):
            if has_value(requested.get(key)):
                requested[key] = str(requested[key]).strip().upper()
        if requested["instrument_type"] in {"etf", "fund"} and not has_value(
            requested.get("yahoo_symbol")
        ):
            requested["yahoo_symbol"] = _yahoo_symbol_for_card(requested)
        if requested["instrument_type"] in {"stock", "index"} and not has_value(
            requested.get("yahoo_symbol")
        ):
            requested["yahoo_symbol"] = requested.get("canonical_symbol")
        candidates = find_instrument_card_candidates(
            isin=_clean_text(requested.get("isin")),
            morningstar_security_id=_clean_text(
                requested.get("morningstar_security_id")
            ),
            yahoo_symbol=_clean_text(requested.get("yahoo_symbol")),
        )
        conflict = classify_creation_conflict(requested, candidates)
        if conflict is None:
            return InstrumentCardConflictCheckResponse()
        code, message, existing_cards = conflict
        return InstrumentCardConflictCheckResponse(
            conflict=InstrumentCardConflictInfo(
                code=code,
                message=message,
                existing_cards=[card_conflict_summary(c) for c in existing_cards],
            )
        )

    def list_cards(
        self,
        query: str | None = None,
        issuer: str | None = None,
        status: InstrumentCardStatus | None = None,
        instrument_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> InstrumentCardListResponse:
        rows, total = list_instrument_cards(
            query=query,
            issuer=issuer,
            status=status,
            instrument_type=instrument_type,
            limit=limit,
            offset=offset,
        )
        return InstrumentCardListResponse(
            results=[InstrumentCardSummary(**row) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    def get(self, card_id: str) -> InstrumentCardDetail:
        payload = require_instrument_card(card_id)
        return InstrumentCardDetail(
            **payload,
            asset_allocation=get_asset_allocation(card_id),
            exposure_override=get_exposure_override(card_id),
            exposure=describe_exposure(card_id),
        )

    def refresh_metadata(
        self, card_id: str, *, updated_by: str | None = None
    ) -> InstrumentCardDetail:
        current = require_instrument_card(card_id)
        instrument_type = str(current.get("instrument_type") or "etf")
        if instrument_type in {"index", "stock"}:
            return self._refresh_yahoo_metadata(card_id, current, updated_by=updated_by)
        if instrument_type == "bond":
            return self._refresh_bond_metadata(card_id, current, updated_by=updated_by)
        if instrument_type == "certificate":
            return self._refresh_certificate_metadata(
                card_id, current, updated_by=updated_by
            )
        isin = normalize_isin(current.get("isin") or current.get("primary_identifier"))
        item_range = int_or_zero(current.get("morningstar_item_range"))
        profile_data, warnings = self._load_morningstar_profile(
            isin,
            item_range=item_range,
            morningstar_identifiers=morningstar_identifiers_from_data(current),
        )
        if not profile_data:
            raise InstrumentCardError(
                "; ".join(warnings) or "Nessun metadato Morningstar disponibile."
            )

        merged = merge_morningstar_profile(current, profile_data)
        merged = enrich_card_data(merged)
        if not has_value(merged.get("yahoo_symbol")):
            merged["yahoo_symbol"] = _yahoo_symbol_for_card(merged)
        updates = {
            field: merged.get(field)
            for field in [
                "primary_identifier",
                "primary_identifier_type",
                "canonical_symbol",
                "yahoo_symbol",
                "isin",
                "morningstar_security_id",
                "morningstar_performance_id",
                "morningstar_fund_id",
                "morningstar_master_portfolio_id",
                "morningstar_universe",
                "name",
                "issuer",
                "domicile",
                "currency",
                "exchange",
                "quote_type",
                "asset_class",
                "expense_ratio",
                "distribution_policy",
                "provider_source",
                "morningstar_item_range",
                "status",
                "raw_sources",
            ]
        }
        updates["status"] = resolve_status(
            merged, explicit_status=current.get("status")
        )
        fields_set = set(updates)
        updated = update_instrument_card(
            card_id, updates, fields_set, updated_by=updated_by
        )
        if updated is None:
            raise NotFoundError("Scheda strumento non trovata.")
        return InstrumentCardDetail(**updated)

    def _refresh_yahoo_metadata(
        self, card_id: str, current: dict[str, Any], *, updated_by: str | None = None
    ) -> InstrumentCardDetail:
        """Rilegge l'anagrafica di un indice o di un'azione da Yahoo.

        Come per obbligazioni e certificati, qui i campi si sovrascrivono: se lo
        chiedi e' perche' vuoi il dato della fonte al posto di quello che c'e'.
        Prima si riempivano solo i vuoti, e la conseguenza era che un ETF
        rinominato dal gestore, o passato di borsa, teneva per sempre il vecchio
        nome -- il pulsante "aggiorna anagrafica" non poteva cambiarlo, e
        l'unico modo era riscriverlo a mano.

        I campi che la fonte lascia vuoti restano dove sono: quello non e'
        aggiornare, e' cancellare.
        """
        symbol = _clean_text(
            current.get("yahoo_symbol") or current.get("primary_identifier")
        )
        if not symbol:
            raise InstrumentCardError("La scheda non ha un ticker Yahoo configurato.")

        profile = fetch_yahoo_profile(symbol)
        if not any(
            has_value(profile.get(field)) for field in ["name", "currency", "exchange"]
        ):
            raise InstrumentCardError(
                f"Nessun metadato Yahoo Finance disponibile per {symbol}."
            )

        updates = _merge_yahoo_profile(
            current,
            profile,
            instrument_type=str(current.get("instrument_type") or ""),
            overwrite=True,
        )
        if (
            str(current.get("instrument_type") or "") == "index"
            and current.get("total_return") is None
        ):
            guessed = _guess_total_return(updates.get("name") or current.get("name"))
            if guessed is not None:
                updates["total_return"] = guessed

        merged = {**current, **updates}
        updates["status"] = resolve_status(
            merged, explicit_status=current.get("status")
        )
        updated = update_instrument_card(
            card_id, updates, set(updates), updated_by=updated_by
        )
        if updated is None:
            raise NotFoundError("Scheda strumento non trovata.")
        return InstrumentCardDetail(**updated)

    def quote(self, card_id: str) -> QuoteResult:
        """Il prezzo di adesso di questa scheda, letto *e scritto*.

        Finche' restava a schermo era un numero e basta; adesso entra in
        current_quotes, e da li' valorizza le posizioni. La fonte la sceglie il
        tipo (vedi price_routing.quote_route): Yahoo per ETF, azioni e indici,
        Borsa Italiana per i certificati, nessuna per le obbligazioni.
        """
        current = require_instrument_card(card_id)

        outcome = refresh_quote(card_id, current)
        if outcome.status == "unavailable" and outcome.route is not None:
            # Mercato chiuso: la fonte c'e', il prezzo di adesso no, e vale
            # l'ultima chiusura. Un 400 lo faceva passare per un errore, e ogni
            # scheda aperta la sera finiva fra gli avvisi della diagnostica.
            return QuoteResult(
                symbol=outcome.route.symbol,
                fetched_at=datetime.now(UTC).isoformat(),
                note=outcome.message,
            )
        if outcome.status == "unavailable":
            raise InstrumentCardError(outcome.message)

        route = outcome.route
        symbol = route.symbol if route else card_id
        if outcome.status == "error":
            return QuoteResult(
                symbol=symbol,
                fetched_at=datetime.now(UTC).isoformat(),
                error=outcome.message,
                error_code="invalid_data"
                if outcome.validation.get("issue_count")
                else "provider_error",
                **outcome.validation,
            )

        quote = get_current_quote(route.provider, route.symbol) if route else None
        return QuoteResult(
            symbol=symbol,
            price=outcome.price,
            currency=(quote or {}).get("currency"),
            previous_close=(quote or {}).get("previous_close"),
            change_pct=(quote or {}).get("change_pct"),
            fetched_at=str((quote or {}).get("fetched_at") or ""),
            **outcome.validation,
        )

    def update(
        self,
        card_id: str,
        payload: InstrumentCardUpdateRequest,
        *,
        updated_by: str | None = None,
    ) -> InstrumentCardDetail:
        fields_set = set(payload.model_fields_set)
        updates = payload.model_dump(mode="json", exclude_unset=True)

        current = require_instrument_card(card_id)
        instrument_type = str(
            updates.get("instrument_type") or current.get("instrument_type") or "etf"
        )

        if instrument_type in {"index", "stock"}:
            if "yahoo_symbol" in fields_set and updates.get("yahoo_symbol"):
                symbol = str(updates["yahoo_symbol"]).strip().upper()
                updates["yahoo_symbol"] = symbol
                # L'identificatore primario segue il ticker solo se la scheda
                # non e' identificata da un ISIN (sempre vero per gli indici).
                if not has_value(current.get("isin")) and "isin" not in fields_set:
                    updates["primary_identifier"] = symbol
                    updates["primary_identifier_type"] = "ticker"
                    fields_set.update({"primary_identifier", "primary_identifier_type"})
            if "isin" in fields_set and updates.get("isin") is not None:
                try:
                    updates["isin"] = normalize_isin(updates.get("isin"))
                except ValueError as exc:
                    raise InstrumentCardError(str(exc)) from exc
                updates["primary_identifier"] = updates["isin"]
                updates["primary_identifier_type"] = "isin"
                fields_set.update({"primary_identifier", "primary_identifier_type"})
        elif "isin" in fields_set and updates.get("isin") is not None:
            try:
                updates["isin"] = normalize_isin(updates.get("isin"))
            except ValueError as exc:
                raise InstrumentCardError(str(exc)) from exc
            updates["primary_identifier"] = updates["isin"]
            updates["primary_identifier_type"] = "isin"
            fields_set.update({"primary_identifier", "primary_identifier_type"})

        if {"name", "isin", "yahoo_symbol", "instrument_type"} & fields_set:
            merged = {**current, **updates}
            validate_minimum_card(merged)

        if "status" not in fields_set:
            updates.pop("status", None)

        from app.services import fixed_yield

        terms = {"fixed_yield", "issue_date", "issue_price", "maturity_date"}
        retime = bool(terms & fields_set) and (
            fixed_yield.has_fixed_yield(current) or fixed_yield.has_fixed_yield(updates)
        )
        if retime:
            try:
                fixed_yield.check_terms({**current, **updates})
            except ServiceError as exc:
                raise InstrumentCardError(str(exc)) from exc

        updated = update_instrument_card(
            card_id, updates, fields_set, updated_by=updated_by
        )
        if updated is None:
            raise NotFoundError("Scheda strumento non trovata.")
        if retime:
            # Un tasso o una decorrenza nuovi riscrivono tutta la serie calcolata;
            # senza piu' il tasso, la serie se ne va.
            if fixed_yield.has_fixed_yield(updated):
                fixed_yield.sync_prices(card_id, updated)
            else:
                fixed_yield.clear_computed(card_id)
        return InstrumentCardDetail(**updated)

    def delete(self, card_id: str) -> None:
        from app.services.card_usage import inventory

        if any(not r.get("historical") for r in inventory().get(card_id, [])):
            raise InstrumentCardError(
                "La scheda è utilizzata: prepara l'anteprima di cancellazione per vedere dove."
            )
        from app.db.transactions import count_transactions_for_card

        if count_transactions_for_card(card_id) > 0:
            raise InstrumentCardError(
                "La scheda è usata da operazioni di portafogli reali e non può "
                "essere eliminata: archiviala invece."
            )
        with transaction() as connection:
            if connection.execute(
                "SELECT 1 FROM target_model_cards WHERE card_id=? LIMIT 1", (card_id,)
            ).fetchone():
                raise InstrumentCardError(
                    "La scheda è usata da un modello target e non può essere eliminata: archiviala oppure rimuovila dal modello."
                )
            if not delete_instrument_card(card_id):
                raise NotFoundError("Scheda strumento non trovata.")

    def _refresh_bond_metadata(
        self, card_id: str, current: dict[str, Any], *, updated_by: str | None = None
    ) -> InstrumentCardDetail:
        """Rilegge l'anagrafica del titolo da Borsa Italiana e simpletoolsforinvestors.

        A differenza della creazione, qui i campi si sovrascrivono: se lo chiedi
        e' perche' vuoi il dato della fonte al posto di quello che c'e'. Restano
        fuori i campi che le fonti non conoscono e quelli che lasciano vuoti,
        che non devono cancellare cio' che avevi scritto a mano. Dove le due
        fonti si sovrappongono prevale Borsa Italiana, salvo la scadenza, che
        simpletoolsforinvestors scrive con l'anno intero; emissione e rimborso
        arrivano solo da simpletoolsforinvestors. Basta che una delle due
        risponda.
        """
        isin = normalize_isin(current.get("isin") or current.get("primary_identifier"))
        errors = []
        try:
            terms = self.simpletools_service.fetch_profile(isin)
        except SimpleToolsDataError as exc:
            terms = {}
            errors.append(f"simpletoolsforinvestors: {exc}")
        try:
            profile = self.borsa_italiana_service.fetch_profile(isin)
        except BorsaItalianaDataError as exc:
            profile = {}
            errors.append(f"Borsa Italiana: {exc}")

        raw = terms.pop("raw_sources", {})
        updates = {
            field: value
            for field, value in {**terms, **profile}.items()
            if has_value(value)
        }
        updates.update(
            {
                field: terms[field]
                for field in SIMPLETOOLS_FIRST
                if has_value(terms.get(field))
            }
        )
        if not updates:
            raise InstrumentCardError(
                f"Anagrafica di {isin} non aggiornata: "
                + ("; ".join(errors) or "le fonti non espongono dati riutilizzabili.")
            )
        updates["provider_source"] = "borsaitaliana" if profile else "simpletools"
        if raw:
            updates["raw_sources"] = {**(current.get("raw_sources") or {}), **raw}

        updated = update_instrument_card(
            card_id, updates, set(updates), updated_by=updated_by
        )
        if updated is None:
            raise NotFoundError("Scheda strumento non trovata.")
        return InstrumentCardDetail(**updated)

    def complete_bond_terms(self, card: dict[str, Any]) -> bool:
        """Emissione e rimborso di un titolo creato prima che l'app li leggesse.

        Riempie solo i campi vuoti, come alla creazione: non tocca quello che
        hai scritto a mano. Un titolo già letto non si rilegge. Gli errori
        restano qui: il giro successivo riprova. True se ha scritto qualcosa.
        """
        if (
            card.get("instrument_type") != "bond"
            or has_value(card.get("issue_price"))
            or "simpletools" in (card.get("raw_sources") or {})
        ):
            return False
        try:
            isin = normalize_isin(card.get("isin") or card.get("primary_identifier"))
            terms = self.simpletools_service.fetch_profile(isin)
        except (ValueError, SimpleToolsDataError):
            return False
        raw = terms.pop("raw_sources", {})
        updates = {
            field: terms[field]
            for field in ("issue_date", "issue_price", "redemption_price", "min_lot")
            if has_value(terms.get(field)) and not has_value(card.get(field))
        }
        updates["raw_sources"] = {**(card.get("raw_sources") or {}), **raw}
        update_instrument_card(str(card["id"]), updates, set(updates))
        return True

    def _refresh_certificate_metadata(
        self, card_id: str, current: dict[str, Any], *, updated_by: str | None = None
    ) -> InstrumentCardDetail:
        """Rilegge l'anagrafica del certificato da Borsa Italiana.

        Come per le obbligazioni i campi si sovrascrivono: se lo chiedi e'
        perche' vuoi il dato della fonte al posto di quello che c'e'. Restano
        fuori i campi che la fonte lascia vuoti, che non devono cancellare cio'
        che avevi scritto a mano.
        """
        isin = normalize_isin(current.get("isin") or current.get("primary_identifier"))
        try:
            profile = self.certificate_service.fetch_profile(isin)
        except BorsaItalianaDataError as exc:
            raise InstrumentCardError(
                f"Anagrafica non aggiornata (Borsa Italiana {isin}): {exc}"
            ) from exc

        updates = {field: value for field, value in profile.items() if has_value(value)}
        if not updates:
            raise InstrumentCardError(
                f"La scheda Borsa Italiana di {isin} non espone nessun dato "
                "riutilizzabile."
            )
        updates["provider_source"] = "borsaitaliana"

        updated = update_instrument_card(
            card_id, updates, set(updates), updated_by=updated_by
        )
        if updated is None:
            raise NotFoundError("Scheda strumento non trovata.")
        return InstrumentCardDetail(**updated)


_MANUAL_PREVIEW_FIELDS = {
    "canonical_symbol",
    "yahoo_symbol",
    "isin",
    "morningstar_security_id",
    "morningstar_performance_id",
    "morningstar_fund_id",
    "morningstar_master_portfolio_id",
    "morningstar_universe",
    "name",
    "issuer",
    "domicile",
    "currency",
    "exchange",
    "quote_type",
    "asset_class",
    "expense_ratio",
    "distribution_policy",
    "total_return",
    "description",
    "morningstar_item_range",
    "notes",
}


def _instrument_type_from_quote_type(quote_type: Any) -> str:
    text = str(quote_type or "").upper()
    if not text or "ETF" in text or "ETC" in text or "ETN" in text:
        return "etf"
    if "INDEX" in text:
        return "index"
    if "EQUITY" in text or "STOCK" in text:
        return "stock"
    if "BOND" in text or "FIXED" in text:
        return "bond"
    if "CERTIFICATE" in text:
        return "certificate"
    return "fund"


def _guess_total_return(name: Any) -> bool | None:
    """Deduce dal nome se un indice e' total return; None se non riconoscibile."""
    text = str(name or "").strip().lower()
    if not text:
        return None
    if re.search(r"\b(total return|net return|gross return|tr|ntr|gtr)\b", text):
        return True
    if re.search(r"\b(price return|price index|pr|pi)\b", text):
        return False
    return None


def _merge_yahoo_profile(
    base_data: dict[str, Any],
    profile: dict[str, Any],
    *,
    instrument_type: str,
    overwrite: bool,
) -> dict[str, Any]:
    """I campi che Yahoo conosce, pronti da scrivere sulla scheda.

    `overwrite` e' l'unica differenza fra i due momenti in cui si legge lo
    stesso profilo, e sono due momenti che vogliono cose opposte: alla creazione
    vince quello che hai scritto tu, al refresh vince la fonte. Il parametro sta
    qui, e non duplicato nei due chiamanti, perche' l'elenco dei campi e' lo
    stesso e vederlo divergere sarebbe questione di tempo.

    Quello che la fonte non sa non entra mai, in nessuno dei due casi:
    sovrascrivere con un vuoto non e' aggiornare, e' cancellare.
    """
    fields = ["name", "currency", "exchange", "quote_type"]
    if instrument_type == "stock":
        fields += ["sector", "country"]

    updates: dict[str, Any] = {}
    for field in fields:
        if not has_value(profile.get(field)):
            continue
        if not overwrite and has_value(base_data.get(field)):
            continue
        updates[field] = profile.get(field)

    if profile.get("raw"):
        raw_sources = dict(base_data.get("raw_sources") or {})
        raw_sources["yahoo"] = profile["raw"]
        updates["raw_sources"] = raw_sources
    return updates
