from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from app.core.application_warnings import diagnostic_warning, warning_entity
from app.db.cache import (
    get_latest_price,
    get_prices,
    get_series_checked_at,
    get_valuation_prices,
)
from app.db.connection import transaction
from app.db.history_models import MODEL_FIELDS, model_snapshot
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import (
    delete_portfolio,
    enabled_positions,
    get_portfolio,
    insert_portfolio,
    list_portfolios,
    require_portfolio,
    update_portfolio,
)
from app.schemas.portfolio import (
    PortfolioComposition,
    PortfolioCompositionPosition,
    PortfolioCreateRequest,
    PortfolioDetail,
    PortfolioListResponse,
    PortfolioPositionInput,
    PortfolioPriceRefreshItem,
    PortfolioPricesRefreshResponse,
    PortfolioSummary,
    PortfolioUpdateRequest,
)
from app.services.current_quotes import current_quote_if_fresh, quote_day
from app.services.errors import NotFoundError, ServiceError
from app.services.fx import BASE_CURRENCY, convert_to_eur, normalize_currency
from app.services.history import HistoryService, MutationResult, record_external_change
from app.services.holdings_aggregation import SELF_EXPOSING_TYPES, aggregate_holdings
from app.services.holdings_policy import not_applicable_note
from app.services.instrument_cards import InstrumentCardService
from app.services.model_allocation import catalog_categories, validate_structure
from app.services.model_history import model_action
from app.services.price_freshness import PEER_LAG_DAYS
from app.services.price_routing import read_routes
from app.services.return_series import total_return_route


class PortfolioError(ServiceError):
    pass


class PortfolioService:
    def create(self, user_id: str, payload: PortfolioCreateRequest) -> PortfolioDetail:
        with transaction():
            result = self._create(user_id, payload)
            record_external_change(user_id)
            return result

    def _create(self, user_id: str, payload: PortfolioCreateRequest) -> PortfolioDetail:
        if not payload.name:
            raise PortfolioError("Il portafoglio deve avere un nome.")
        self._validate_positions(payload.positions)
        data = payload.model_dump(mode="json")
        # Un benchmark e' definito per pesi: la modalita' quote non avrebbe senso.
        if data.get("kind") == "benchmark":
            data["allocation_mode"] = "weight"
        if data.get("kind") == "real":
            # Le posizioni di un portafoglio reale derivano dalle operazioni.
            if payload.positions:
                raise PortfolioError(
                    "Le posizioni di un portafoglio reale derivano dalle operazioni: "
                    "registra acquisti e vendite, non posizioni dirette."
                )
            data["allocation_mode"] = "shares"
        if data.get("account_id"):
            self._validate_account(user_id, str(data["account_id"]))
        if data.get("construction_mode") == "categories":
            data["allocation_mode"] = "weight"
            data["categories"] = catalog_categories(data.get("categories") or [])
            for position in data["positions"]:
                position["weight_pct"] = None
        validate_structure(data)
        created = insert_portfolio(user_id, data)
        return PortfolioDetail(**created)

    def list(self, user_id: str, kind: str | None = None) -> PortfolioListResponse:
        rows = list_portfolios(user_id, kind=kind)
        return PortfolioListResponse(
            results=[PortfolioSummary(**row) for row in rows],
            total=len(rows),
        )

    def get(self, user_id: str, portfolio_id: str) -> PortfolioDetail:
        payload = require_portfolio(portfolio_id, user_id=user_id)
        return PortfolioDetail(**payload)

    def update(
        self,
        user_id: str,
        portfolio_id: str,
        payload: PortfolioUpdateRequest,
        *,
        idempotency_key: str | None = None,
        expected_revision: int | None = None,
        request_body: dict | None = None,
    ) -> PortfolioDetail:
        result = HistoryService().run_mutation(
            user_id,
            method="PATCH",
            path=f"/api/portfolios/{portfolio_id}",
            body=request_body
            if request_body is not None
            else payload.model_dump(mode="json", exclude_unset=True),
            authorize=lambda: HistoryService.authorize_mutation(user_id),
            mutate=lambda: self._update(user_id, portfolio_id, payload),
            idempotency_key=idempotency_key,
            expected_revision=expected_revision,
        )
        return PortfolioDetail.model_validate(result.response)

    def _update(
        self,
        user_id: str,
        portfolio_id: str,
        payload: PortfolioUpdateRequest,
    ) -> MutationResult:
        fields_set = set(payload.model_fields_set)
        updates = payload.model_dump(mode="json", exclude_unset=True)

        if "name" in fields_set and not str(updates.get("name") or "").strip():
            raise PortfolioError("Il portafoglio deve avere un nome.")

        current = require_portfolio(portfolio_id, user_id=user_id)
        _check_structure_update(current, updates, fields_set)
        kind = _check_kind_update(current, updates, fields_set)

        if "positions" in fields_set and payload.positions is not None:
            self._validate_positions(payload.positions)
        if kind == "benchmark":
            updates["allocation_mode"] = "weight"
            fields_set.add("allocation_mode")
        if "account_id" in fields_set and updates.get("account_id"):
            self._validate_account(user_id, str(updates["account_id"]))
        _normalize_followed_model(updates, fields_set)
        self._validate_benchmark(portfolio_id, updates, fields_set, current)

        # Il salvataggio identico non rigenera posizioni/ID e non interrompe redo.
        if "positions" in fields_set and (
            updates.get("positions") is None
            or _positions_key(updates["positions"], current)
            == _positions_key(current["positions"], current)
        ):
            fields_set.remove("positions")
        fields_set = {
            key
            for key in fields_set
            if key == "positions" or current.get(key) != updates[key]
        }
        if not fields_set:
            return MutationResult(PortfolioDetail(**current).model_dump(mode="json"))

        # Se cambia anche un campo fuori copertura, l'intero salvataggio resta
        # esterno: non offrire un undo parziale (in particolare sui cambi di tipo).
        supported = current["kind"] in {"portfolio", "benchmark"} and fields_set <= {
            *MODEL_FIELDS,
            "categories",
            "positions",
        }
        before = model_snapshot(portfolio_id) if supported else None
        updated = update_portfolio(portfolio_id, updates, fields_set, user_id=user_id)
        if updated is None:
            raise NotFoundError("Portafoglio non trovato.")
        if kind == "real" and "account_id" in fields_set:
            # I movimenti derivati dalle operazioni seguono il nuovo conto.
            from app.services.real_portfolios import RealPortfolioService

            RealPortfolioService().resync_movements(user_id, portfolio_id)
        return MutationResult(
            PortfolioDetail(**updated).model_dump(mode="json"),
            action=model_action(
                user_id, portfolio_id, before, model_snapshot(portfolio_id)
            )
            if supported
            else None,
            invalidate_history=not supported,
        )

    def delete(self, user_id: str, portfolio_id: str) -> None:
        with transaction():
            if not delete_portfolio(portfolio_id, user_id=user_id):
                raise NotFoundError("Portafoglio non trovato.")
            record_external_change(user_id)

    def composition(
        self,
        user_id: str,
        portfolio_id: str,
        companies_limit: int = 100,
    ) -> PortfolioComposition:
        portfolio = require_portfolio(portfolio_id, user_id=user_id)

        mode = str(portfolio.get("allocation_mode") or "shares")
        warnings: list[str] = []
        active = enabled_positions(portfolio)
        if not active and portfolio.get("positions"):
            warnings.append(
                diagnostic_warning(
                    "portfolios.tutte_le_posizioni_sono_spente.89d374",
                    "Tutte le posizioni sono spente: riaccendine almeno una per vedere "
                    "la composizione.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            )
        positions = [self._build_position(position, mode) for position in active]

        self._assign_weights(
            positions,
            mode,
            warnings,
            some_switched_off=len(active) < len(portfolio.get("positions") or []),
        )
        _warn_about_missing_rates(positions, warnings)

        aggregate = aggregate_holdings(positions, companies_limit)

        total_market_value = None
        if mode == "shares":
            values = [p.market_value for p in positions if p.market_value is not None]
            total_market_value = round(sum(values), 2) if values else None

        return PortfolioComposition(
            portfolio_id=str(portfolio["id"]),
            name=str(portfolio["name"]),
            allocation_mode=mode,  # type: ignore[arg-type]
            total_market_value=total_market_value,
            currency=BASE_CURRENCY,
            positions=positions,
            **aggregate.composition_fields(),
            warnings=warnings,
        )

    def refresh_prices(
        self, user_id: str, portfolio_id: str, *, force: bool = False
    ) -> PortfolioPricesRefreshResponse:
        portfolio = require_portfolio(portfolio_id, user_id=user_id)
        positions = portfolio.get("positions") or []
        if not positions:
            raise PortfolioError("Il portafoglio non ha posizioni da aggiornare.")

        card_service = InstrumentCardService()
        results: list[PortfolioPriceRefreshItem] = []
        for position in positions:
            card_id = str(position["card_id"])
            card_name = position.get("card_name")
            try:
                refresh = card_service.refresh_prices(card_id, force=force)
            except ServiceError as exc:
                results.append(
                    PortfolioPriceRefreshItem(
                        card_id=card_id,
                        card_name=card_name,
                        status="error",
                        message=str(exc),
                    )
                )
                continue
            # Una scheda puo' avere piu' simboli (il ripiego su Yahoo): basta che uno
            # abbia portato prezzi nuovi perche' la scheda sia aggiornata. Se nessuno lo
            # ha fatto, la scheda e' ferma, e il titolo piu' fermo e' quello da mostrare.
            rows_received = sum(result.rows_received for result in refresh.results)
            new_rows = sum(result.new_rows for result in refresh.results)
            updated = [r for r in refresh.results if r.status == "updated"]
            stalest = max(
                refresh.results,
                key=lambda result: (
                    result.stale_days if result.stale_days is not None else -1
                ),
                default=None,
            )
            source = updated[0] if updated else (stalest or refresh.results[0])
            # 'skipped' vale per la scheda solo se vale per ogni suo simbolo: se
            # uno e' stato saltato e l'altro no, la scheda e' stata aggiornata.
            skipped_all = bool(refresh.results) and all(
                result.status == "skipped" for result in refresh.results
            )
            if updated:
                status = "updated"
            elif skipped_all:
                status = "skipped"
            else:
                status = "unchanged"
            results.append(
                PortfolioPriceRefreshItem(
                    card_id=card_id,
                    card_name=card_name,
                    status=status,
                    rows_received=rows_received,
                    new_rows=new_rows,
                    last_date=source.last_date,
                    stale_days=source.stale_days,
                    dormant=not updated and source.dormant,
                    message=source.message,
                )
            )

        # Come nell'analisi: si fallisce solo se e' fallito tutto. Dieci titoli fermi
        # perche' e' domenica non sono un errore.
        if results and all(result.status == "error" for result in results):
            details = "; ".join(
                f"{result.card_name or result.card_id}: {result.message}"
                for result in results
                if result.message
            )
            raise PortfolioError(details or "Aggiornamento prezzi non riuscito.")

        return PortfolioPricesRefreshResponse(
            portfolio_id=portfolio_id, results=results
        )

    def aggregate_composition(
        self,
        user_id: str,
        portfolio_ids: list[str],
        companies_limit: int = 100,
        *,
        valuations: dict[str, dict[str, Any]] | None = None,
    ) -> PortfolioComposition:
        """Composizione aggregata di piu' portafogli in modalita' quote:
        le posizioni della stessa scheda vengono sommate tra portafogli."""
        merged: dict[str, dict[str, Any]] = {}
        names: list[str] = []
        for portfolio_id in portfolio_ids:
            portfolio = require_portfolio(portfolio_id, user_id=user_id)
            names.append(str(portfolio["name"]))
            for position in enabled_positions(portfolio):
                entry = merged.get(str(position["card_id"]))
                if entry is None:
                    merged[str(position["card_id"])] = dict(position)
                else:
                    entry["shares"] = (entry.get("shares") or 0) + (
                        position.get("shares") or 0
                    )

        warnings: list[str] = []
        positions = [
            self._build_position(
                position,
                "shares",
                valuation=valuations.get(str(position["card_id"]))
                if valuations is not None
                else None,
            )
            for position in merged.values()
        ]
        self._assign_weights(positions, "shares", warnings)
        _warn_about_missing_rates(positions, warnings)
        aggregate = aggregate_holdings(positions, companies_limit)
        values = [p.market_value for p in positions if p.market_value is not None]
        return PortfolioComposition(
            portfolio_id="aggregate",
            name=" + ".join(names) if names else "Aggregato",
            allocation_mode="shares",
            total_market_value=round(sum(values), 2) if values else None,
            currency=BASE_CURRENCY,
            positions=positions,
            **aggregate.composition_fields(),
            warnings=warnings,
        )

    def _validate_account(self, user_id: str, account_id: str) -> None:
        from app.db.accounts import get_account

        account = get_account(account_id, user_id=user_id)
        if account is None:
            raise PortfolioError(
                "Conto non trovato per il collegamento al portafoglio."
            )
        if account.get("parent_account_id"):
            raise PortfolioError(
                "Un portafoglio si collega al conto principale: le operazioni "
                "regolate in valuta vanno da sole sulla sua sezione."
            )
        # Le operazioni regolate in euro addebitano il conto in euro (amount_eur):
        # su un conto in un'altra valuta il saldo sommerebbe euro e dollari.
        if str(account.get("currency") or "EUR") != "EUR":
            raise PortfolioError(
                "Un portafoglio si collega solo a un conto in EUR: le operazioni "
                "addebitano il conto in euro. Per i dollari aggiungi al conto una "
                "sezione in USD."
            )

    def _validate_benchmark(
        self,
        portfolio_id: str,
        updates: dict[str, Any],
        fields_set: set[str],
        current: dict[str, Any],
    ) -> None:
        """Il benchmark salvato: al piu' uno, esistente, e non se stesso.

        Si controlla lo stato *risultante*, non solo cio' che arriva: chi manda
        una sola delle due chiavi non deve poterne avere due impostate alla fine.
        """
        if not fields_set & {
            "benchmark_card_id",
            "benchmark_portfolio_id",
            "model_portfolio_id",
            "target_model_id",
            "pac_amount",
        }:
            return
        if str(current.get("kind")) != "real":
            raise PortfolioError(
                "Solo un portafoglio reale ha un andamento da confrontare con un "
                "benchmark, posizioni da riallineare a un modello, e una rata PAC."
            )

        def resolved(column: str) -> str | None:
            value = updates.get(column) if column in fields_set else current.get(column)
            return str(value).strip() or None if value else None

        card_id = resolved("benchmark_card_id")
        benchmark_id = resolved("benchmark_portfolio_id")
        if card_id and benchmark_id:
            raise PortfolioError(
                "Scegli un solo benchmark: una scheda oppure un portafoglio."
            )
        if card_id and get_instrument_card(card_id) is None:
            raise PortfolioError("Scheda del benchmark non trovata.")
        if benchmark_id:
            if benchmark_id == portfolio_id:
                raise PortfolioError(
                    "Un portafoglio non puo' essere il benchmark di se stesso."
                )
            source = get_portfolio(benchmark_id, user_id=str(current["user_id"]))
            if source is None:
                raise PortfolioError("Portafoglio del benchmark non trovato.")
            if str(source.get("kind")) == "real":
                raise PortfolioError(
                    "Un portafoglio reale non puo' fare da benchmark: e' fatto di "
                    "operazioni, non di pesi."
                )

        target_id = resolved("target_model_id")
        if target_id:
            from app.services.target_models import get_target_model

            get_target_model(str(current["user_id"]), target_id)
        model_id = resolved("model_portfolio_id")
        if not model_id:
            return
        if model_id == portfolio_id:
            raise PortfolioError(
                "Un portafoglio non puo' essere il modello di se stesso."
            )
        model = get_portfolio(model_id, user_id=str(current["user_id"]))
        if model is None:
            raise PortfolioError("Modello non trovato.")
        if str(model.get("kind")) == "real":
            raise PortfolioError(
                "Un portafoglio reale non puo' fare da modello: e' fatto di operazioni, "
                "non di pesi obiettivo."
            )
        # Un modello a quote non ha un'allocazione obiettivo: il riallineamento non
        # avrebbe pesi a cui puntare. Meglio dirlo ora che al primo consiglio.
        if str(model.get("allocation_mode")) != "weight":
            raise PortfolioError(
                f"'{model.get('name')}' e' definito a quote, non a pesi: non ha "
                "un'allocazione obiettivo da inseguire."
            )

    def _validate_positions(self, positions: list[PortfolioPositionInput]) -> None:
        seen: set[str] = set()
        for position in positions:
            if position.card_id in seen:
                raise PortfolioError(
                    "La stessa scheda strumento compare più volte nel portafoglio."
                )
            seen.add(position.card_id)
            if get_instrument_card(position.card_id) is None:
                raise PortfolioError(
                    f"Scheda strumento non trovata per la posizione (id {position.card_id})."
                )

    def _build_position(
        self,
        position: dict[str, Any],
        mode: str,
        *,
        valuation: dict[str, Any] | None = None,
    ) -> PortfolioCompositionPosition:
        built = PortfolioCompositionPosition(
            holdings_download_policy=position.get(
                "holdings_download_policy", "enabled"
            ),
            card_id=str(position["card_id"]),
            card_name=position.get("card_name"),
            isin=position.get("isin"),
            canonical_symbol=position.get("canonical_symbol"),
            instrument_type=position.get("instrument_type"),
            sector=position.get("sector"),
            country=position.get("country"),
            currency=position.get("currency"),
            shares=position.get("shares"),
            input_weight_pct=position.get("weight_pct"),
            holdings_available=bool(position.get("selected_snapshot_id")),
        )

        if mode == "shares":
            if built.shares is None or built.shares <= 0:
                built.warnings.append(
                    diagnostic_warning(
                        "portfolios.quote_non_impostate_la_posizione.37e542",
                        "Quote non impostate: la posizione è esclusa dai pesi.",
                        **warning_entity(position),
                    )
                )
                return built
            if valuation is not None:
                # La panoramica ha gia' valorizzato queste posizioni con
                # resolve_latest_price: riusarle tiene i pesi sulla stessa base.
                built.last_price = valuation.get("last_price")
                built.price_date = valuation.get("price_date")
                built.price_is_live = bool(valuation.get("price_is_live"))
                built.market_value = valuation.get("market_value")
                built.warnings.extend(valuation.get("warnings", []))
            else:
                matured = matured_price(position)
                if matured is not None:
                    built.warnings.append(
                        matured_warning(matured, built.instrument_type)
                    )
                    if matured.price is None:
                        return built
                    price = {"price": matured.price, "trade_date": matured.maturity}
                else:
                    price = resolve_latest_price(position)
                if price is None:
                    built.warnings.append(
                        diagnostic_warning(
                            "portfolios.nessun_prezzo_in_cache_aggiorna.29dfe7",
                            "Nessun prezzo in cache: aggiorna i prezzi dalla scheda strumento.",
                            **warning_entity(position),
                        )
                    )
                    return built
                built.last_price = float(price["price"])
                built.price_date = str(price["trade_date"])
                built.price_is_live = bool(price.get("is_live"))
                native_value = (
                    built.shares
                    * built.last_price
                    * price_factor(built.instrument_type)
                )
                built.market_value = _market_value_in_eur(native_value, built)
        elif built.input_weight_pct is None or built.input_weight_pct <= 0:
            built.warnings.append(
                diagnostic_warning(
                    "portfolios.percentuale_non_impostata_la_posizione.72c0f5",
                    "Percentuale non impostata: la posizione è esclusa dai pesi.",
                    **warning_entity(position),
                )
            )

        # Azioni, obbligazioni e certificati espongono se stessi nelle
        # distribuzioni: nessuno snapshot holdings richiesto.
        if position.get("holdings_download_policy") == "not_applicable":
            built.warnings.append(not_applicable_note(built.card_id))
        if (
            position.get("holdings_download_policy") != "not_applicable"
            and not built.holdings_available
            and built.instrument_type not in SELF_EXPOSING_TYPES
        ):
            built.warnings.append(
                diagnostic_warning(
                    "portfolios.nessuno_snapshot_holdings_attivo_la.84f37c",
                    "Nessuno snapshot holdings attivo: la posizione non contribuisce alle distribuzioni.",
                    **warning_entity(position),
                )
            )
        return built

    def _assign_weights(
        self,
        positions: list[PortfolioCompositionPosition],
        mode: str,
        warnings: list[str],
        some_switched_off: bool = False,
    ) -> None:
        if mode == "shares":
            total = sum(p.market_value or 0 for p in positions)
            if total <= 0:
                if positions:
                    warnings.append(
                        diagnostic_warning(
                            "portfolios.nessun_controvalore_calcolabile_imposta_le.0c5f22",
                            "Nessun controvalore calcolabile: imposta le quote e aggiorna i prezzi.",
                        )
                    )
                return
            for position in positions:
                if position.market_value is not None:
                    position.weight_pct = round(position.market_value / total * 100, 4)
            return

        total = sum(p.input_weight_pct or 0 for p in positions)
        if total <= 0:
            if positions:
                warnings.append(
                    diagnostic_warning(
                        "portfolios.nessuna_percentuale_impostata_sulle_posizioni.2d8d8d",
                        "Nessuna percentuale impostata sulle posizioni.",
                    )
                )
            return
        if abs(total - 100) > 0.5:
            # Con qualche posizione spenta il totale che conta non e' piu' quello
            # digitato: dirlo "inserito" farebbe cercare all'utente un errore di
            # battitura che non c'e'.
            subject = (
                "Le percentuali delle posizioni accese"
                if some_switched_off
                else "Le percentuali inserite"
            )
            warnings.append(
                diagnostic_warning(
                    "portfolios.sommano_a_i_pesi_sono.9a864d",
                    f"{subject} sommano a {total:.2f}%: i pesi sono normalizzati a 100%.",
                )
            )
        for position in positions:
            if position.input_weight_pct:
                position.weight_pct = round(position.input_weight_pct / total * 100, 4)


def price_factor(instrument_type: str | None) -> float:
    """Le obbligazioni quotano in percentuale del nominale (corso /100)."""
    return 0.01 if instrument_type == "bond" else 1.0


def missing_rate_warning(currency: str | None) -> str:
    return diagnostic_warning(
        "portfolios.nessun_tasso_di_cambio_eur.887ee1",
        f"Nessun tasso di cambio {currency}/EUR in cache: la posizione e' esclusa "
        "dal controvalore. Aggiorna i cambi.",
    )


def _market_value_in_eur(native_value: float, position: Any) -> float | None:
    # Non arrotondato: si arrotondano i totali, dopo la somma, come nella curva.
    converted = convert_to_eur(native_value, position.currency)
    if converted is None:
        position.warnings.append(
            missing_rate_warning(normalize_currency(position.currency))
        )
    return converted


def _warn_about_missing_rates(positions: list[Any], warnings: list[str]) -> None:
    missing = sorted(
        {
            normalize_currency(position.currency) or "?"
            for position in positions
            if position.market_value is None and position.last_price is not None
        }
    )
    if missing:
        warnings.append(
            diagnostic_warning(
                "portfolios.tassi_di_cambio_mancanti_i.e5e453",
                f"Tassi di cambio mancanti ({', '.join(missing)}): i controvalori e i pesi "
                "escludono le posizioni interessate.",
            )
        )


@dataclass(frozen=True)
class Matured:
    """Uno strumento arrivato a scadenza. `price` e' None se non sappiamo a quanto."""

    maturity: str
    price: float | None


def matured_price(card_like: dict[str, Any], on: date | None = None) -> Matured | None:
    """Come si valuta uno strumento dopo la sua scadenza. None se non e' scaduto.

    Dopo la scadenza il titolo sparisce dai listini e i prezzi in cache restano stantii:
    tenerlo appeso all'ultimo prezzo noto vorrebbe dire mostrare per sempre un
    controvalore che non esiste piu'.

    Le obbligazioni si valutano al **corso di rimborso**: sappiamo quanto vale un titolo
    scaduto, perche' rimborsa il nominale -- 100 (alla pari) salvo diverso `redemption_price`.

    Un **ETF o fondo a scadenza** (gli iBonds e simili) invece no: liquida al NAV finale, e
    quel NAV non lo si inventa. Se l'utente non l'ha scritto sulla scheda, si dichiara la
    scadenza e si rinuncia al controvalore -- meglio nessun numero che uno falso. La app sa
    gia' convivere con una posizione non valorizzata: la esclude dal totale e lo dice.
    """
    terms = maturity_terms(card_like)
    if terms is None or terms[0] > (on or date.today()):
        return None
    return Matured(maturity=terms[0].isoformat(), price=terms[1])


def maturity_terms(card_like: dict[str, Any]) -> tuple[date, float | None] | None:
    """(giorno di scadenza, prezzo di rimborso) -- il prezzo e' None se non si sa.

    Una scadenza illeggibile vale come una scadenza assente: i profili dei
    fornitori scrivono sulla scheda *dopo* la validazione, e una data storta da
    li' non deve far cadere l'andamento di un portafoglio con un 500.
    """
    try:
        maturity = date.fromisoformat(str(card_like.get("maturity_date") or "").strip())
    except ValueError:
        return None
    redemption = card_like.get("redemption_price")
    if redemption:
        return maturity, float(redemption)
    if str(card_like.get("instrument_type") or "") == "bond":
        # Alla pari: e' il valore di rimborso, non l'ultimo prezzo di mercato.
        return maturity, 100.0
    return maturity, None


def matured_warning(matured: Matured, kind: str | None) -> str:
    if matured.price is None:
        return diagnostic_warning(
            "portfolios.scaduto_il_e_non_piu.6f9d7d",
            f"Scaduto il {matured.maturity} e non piu' quotato: senza un prezzo di rimborso "
            "non si puo' valorizzare. Scrivilo sulla scheda strumento, oppure registra la "
            "operazione di rimborso per chiudere la posizione.",
        )
    what = "Obbligazione scaduta" if kind == "bond" else "Strumento scaduto"
    return diagnostic_warning(
        "portfolios.il_valutato_al_prezzo_di.ad3851",
        f"{what} il {matured.maturity}: valutato al prezzo di rimborso. "
        "Registra l'operazione di rimborso per chiudere la posizione.",
    )


def resolve_latest_price(position: dict[str, Any]) -> dict[str, Any] | None:
    """Il prezzo piu' recente che si conosca per una scheda.

    Due passaggi, non uno. Prima l'ultima chiusura, la piu' recente fra le
    rotte di _price_providers (vedi _freshest_close). Poi la quotazione
    corrente, che vive sotto le stesse chiavi ma in un'altra tabella: se e' di
    un giorno successivo all'ultima chiusura, vince lei.

    Perche' due passaggi e non un unico giro: il NAV di un ETF sta su
    Morningstar ed e' di ieri, il suo prezzo di mercato sta su Yahoo ed e' di
    adesso. Scorrendo le rotte in ordine ci si fermerebbe alla prima che ha un
    numero -- Morningstar -- e la quotazione non verrebbe mai guardata.

    Il confronto e' stretto: se la chiusura del giorno esiste gia', batte la
    quotazione intraday dello stesso giorno, che era una fotografia a meta'
    seduta. Il campo 'is_live' dice a chi legge quale dei due sta guardando.
    """
    routes = _price_providers(position)
    close = _freshest_close(_latest_closes(routes))

    quote = _resolve_current_quote(routes)
    if quote is None:
        return close

    quote_day = str(quote["trade_date"])
    if close is None or quote_day > str(close["trade_date"]):
        return quote
    return close


def resolve_price_on(position: dict[str, Any], day: date) -> dict[str, Any] | None:
    """L'ultima chiusura nota al giorno indicato, come resolve_latest_price ma senza
    quotazione corrente. Un prezzo piu' vecchio di PEER_LAG_DAYS non vale per quel
    giorno: meglio nessun numero che il valore di un altro mese."""
    closes = _latest_closes(
        _price_providers(position),
        start_date=day - timedelta(days=PEER_LAG_DAYS),
        end_date=day,
    )
    return _freshest_close(closes)


def _resolve_current_quote(
    routes: list[tuple[str, str]],
) -> dict[str, Any] | None:
    """La quotazione corrente piu' recente fra le rotte di una scheda.

    Il giorno e' quello dell'istante di mercato, non della lettura: un titolo
    sospeso letto oggi ha un ultimo prezzo di mesi fa, e deve dirlo. E' "in
    tempo reale" solo una quotazione della seduta di oggi; le altre valgono
    come una chiusura alla loro data, cosi' l'avviso di prezzo fermo funziona.
    """
    best: dict[str, Any] | None = None
    today = date.today().isoformat()
    for provider, symbol in routes:
        quote = current_quote_if_fresh(provider, symbol)
        if quote is None:
            continue
        moment = quote.get("quoted_at") or quote.get("fetched_at")
        day = quote_day(moment)
        if day is None:
            continue
        candidate = {
            "provider": provider,
            "symbol": symbol,
            "kind": "quote",
            "price": quote["price"],
            # Il giorno locale, non i primi dieci caratteri dell'istante UTC:
            # si confronta con la data di una seduta, che locale lo e'.
            "trade_date": day,
            "is_live": day == today,
            # L'orario di mercato, se il provider lo da'; altrimenti solo quello
            # della lettura, che chi mostra il prezzo deve chiamare cosi'.
            "quoted_at": quote.get("quoted_at"),
            "fetched_at": quote.get("fetched_at"),
        }
        if best is None or candidate["trade_date"] > best["trade_date"]:
            best = candidate
    return best


def _price_providers(position: dict[str, Any]) -> list[tuple[str, str]]:
    """Dove cercare i prezzi di una scheda, dal piu' attendibile in giu'.

    La risposta la da' price_routing, che e' anche quella che usa chi scrive: e'
    l'unico modo perche' le due non divergano. Restituisce coppie invece di
    PriceRoute perche' e' cio' che i chiamanti storici si aspettano di spacchettare.
    """
    card_id = str(position.get("price_card_id") or position["card_id"])
    return [(route.provider, route.symbol) for route in read_routes(card_id, position)]


def _latest_closes(
    routes: list[tuple[str, str]],
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[tuple[str, str, dict[str, Any]]]:
    """L'ultima chiusura di ogni rotta con almeno un prezzo nella finestra."""
    closes = []
    for provider, symbol in routes:
        row = get_latest_price(provider, symbol, until=end_date)
        if row is not None and (
            start_date is None or str(row["trade_date"]) >= start_date.isoformat()
        ):
            closes.append((provider, symbol, row))
    return closes


def _source_chain(
    closes: list[tuple[str, str, dict[str, Any]]],
) -> list[tuple[str, str, dict[str, Any]]]:
    """Le rotte da cui prendere i prezzi, una dopo la fine dell'altra.

    Vale la priorita' delle rotte: la prima con dati e' la fonte, e la curva non
    mescola due fonti finche' quella regge. Ma una serie interrotta (security ID
    cambiato, fondo non piu' coperto) non deve valorizzare per sempre: se resta
    indietro di oltre PEER_LAG_DAYS rispetto alla rotta piu' aggiornata, da dove
    finisce prosegue quella. Un prezzo registrato a mano piu' recente vince
    comunque: e' la scelta esplicita di chi ha visto la fonte ferma.
    """
    if not closes:
        return []
    chain = [closes[0]]
    end = str(closes[0][2]["trade_date"])
    # max() tiene il primo fra pari merito: a parita' di data, la priorita'.
    freshest = max(closes, key=lambda item: str(item[2]["trade_date"]))
    lag = date.fromisoformat(str(freshest[2]["trade_date"])) - date.fromisoformat(end)
    if lag.days > PEER_LAG_DAYS:
        chain.append(freshest)
        end = str(freshest[2]["trade_date"])
    manual = next((item for item in closes if item[0] == "manual"), None)
    if manual is not None and manual not in chain and manual[2]["trade_date"] > end:
        chain.append(manual)
    return chain


def _freshest_close(
    closes: list[tuple[str, str, dict[str, Any]]],
) -> dict[str, Any] | None:
    """L'ultima chiusura che valorizza una posizione: la piu' recente fra le rotte.

    Si valorizza al prezzo piu' recente che si conosca, di qualunque fonte: il
    NAV Morningstar di ieri cede alla chiusura di borsa Yahoo di oggi. A parita'
    di data decide la priorita' delle rotte (max() tiene il primo fra pari
    merito). Un prezzo manuale piu' recente vince da se'.

    Le curve no: accodano le fonti solo dove la precedente finisce (vedi
    _source_chain), perche' mescolarle giorno per giorno ne mescolerebbe le
    convenzioni. 'replaces' resta per la fonte principale davvero ferma, oltre
    PEER_LAG_DAYS (un giorno fra NAV e chiusura di borsa e' la norma), o
    coperta da un prezzo manuale.
    """
    if not closes:
        return None
    provider, symbol, row = max(closes, key=lambda item: str(item[2]["trade_date"]))
    close = {
        **row,
        "provider": provider,
        "symbol": symbol,
        "kind": price_kind(provider),
    }
    primary = closes[0]
    if primary[0] != provider:
        lag = date.fromisoformat(str(row["trade_date"])) - date.fromisoformat(
            str(primary[2]["trade_date"])
        )
        # Un prezzo manuale che copre il provider si dice sempre: e' quello che
        # si registra quando la fonte e' ferma, e chi legge deve saperlo.
        if lag.days > PEER_LAG_DAYS or provider == "manual":
            close["replaces"] = {
                "provider": primary[0],
                "trade_date": str(primary[2]["trade_date"]),
            }
    return close


def price_checked_at(price: dict[str, Any]) -> str | None:
    """Quando l'app ha controllato la fonte di questo prezzo, andata a buon fine.

    Per una quotazione e' l'ora della lettura; per una chiusura l'ultimo giro
    riuscito sulla serie (get_series_checked_at); un prezzo manuale non ha fonte
    da controllare.
    """
    if price.get("kind") == "quote":
        return price.get("fetched_at")
    provider = price.get("provider")
    if provider and provider != "manual" and price.get("symbol"):
        return get_series_checked_at(str(provider), str(price["symbol"]))
    return None


def price_kind(provider: str | None, is_quote: bool = False) -> str | None:
    """Che prezzo e', per chi lo legge: quotazione, NAV, chiusura o manuale.

    Morningstar da' il NAV del fondo (close = nav, vedi morningstar.py); Yahoo e
    Borsa Italiana il prezzo di borsa di fine seduta; 'manual' e' un prezzo
    scritto dall'utente. Una quotazione corrente e' sempre 'quote': se e' di
    oggi lo dice is_live.
    """
    if provider is None:
        return None
    if is_quote:
        return "quote"
    if provider == "morningstar":
        return "nav"
    if provider == "manual":
        return "manual"
    return "close"


def resolve_price_series(
    position: dict[str, Any],
    start_date: date,
    end_date: date,
    total_return: bool = False,
) -> dict[date, float]:
    """Serie storica dei prezzi di una scheda, con le rotte di resolve_latest_price.

    Le fonti si accodano solo dove la precedente finisce (vedi _source_chain):
    mai due fonti sullo stesso giorno, perche' mescolarle giorno per giorno ne
    mescolerebbe anche le convenzioni di prezzo.

    Con total_return=True espone 'adj_close' invece di 'close', cioe' la serie
    con i dividendi reinvestiti. Serve per *misurare un rendimento* (il confronto
    con un benchmark), non per valorizzare una posizione: quante ne possiedi lo
    dice la quantita', e il prezzo di mercato e' il close. Qui resta una fonte
    sola: due indici total return non hanno livelli confrontabili, e accodarli
    inventerebbe un rendimento nel punto di giunzione. Quale, lo dice
    return_series.total_return_route: la piu' lunga fra le aggiornate.
    """
    from app.services.listing_history import frozen_series

    frozen = frozen_series(position, start_date, end_date, total_return)
    if frozen is not None:
        return frozen
    if total_return:
        card_id = str(position.get("price_card_id") or position["card_id"])
        route = total_return_route(card_id, position, start_date, end_date)
        chain = [(route.provider, route.symbol, {})] if route else []
        fetch = get_prices
    else:
        chain = _source_chain(
            _latest_closes(_price_providers(position), start_date, end_date)
        )
        fetch = get_valuation_prices

    series: dict[date, float] = {}
    for provider, symbol, _ in chain:
        since = max(series) + timedelta(days=1) if series else start_date
        for row in fetch(provider, symbol, since, end_date):
            if row.get("price") is not None:
                series[date.fromisoformat(str(row["date"]))] = float(row["price"])
    return series


_NOT_NULL_FIELDS = (
    "kind",
    "allocation_mode",
    "rebalancing",
    "construction_mode",
    "categories",
    "category_sort",
    "position_sort",
)


def _check_structure_update(
    current: dict[str, Any], updates: dict[str, Any], fields_set: set[str]
) -> None:
    """Campi obbligatori, modalita' di costruzione e struttura delle categorie."""
    if any(key in fields_set and updates[key] is None for key in _NOT_NULL_FIELDS):
        raise PortfolioError(
            "Tipo, modalità di allocazione e ribilanciamento non possono essere nulli."
        )
    if (
        "construction_mode" in fields_set
        and updates["construction_mode"] != current["construction_mode"]
    ):
        raise PortfolioError("La modalità di costruzione si sceglie alla creazione.")
    if (
        current.get("construction_mode") == "categories"
        and updates.get("positions") is not None
    ):
        for position in updates["positions"]:
            position["weight_pct"] = None
    if updates.get("categories") is not None:
        updates["categories"] = catalog_categories(updates["categories"])
    validate_structure(
        {
            **current,
            **{k: v for k, v in updates.items() if k != "positions" or v is not None},
        }
    )


def _check_kind_update(
    current: dict[str, Any], updates: dict[str, Any], fields_set: set[str]
) -> str:
    """Il tipo dopo la modifica. Un portafoglio reale resta tale, a quote, e le sue
    posizioni non si scrivono a mano."""
    kind = str(updates.get("kind") or current.get("kind") or "portfolio")
    if str(current.get("kind")) == "real" and updates.get("kind") not in (None, "real"):
        raise PortfolioError(
            "Un portafoglio reale non può cambiare tipo: contiene operazioni."
        )
    if kind == "real":
        if "positions" in fields_set:
            raise PortfolioError(
                "Le posizioni di un portafoglio reale derivano dalle operazioni "
                "e non sono modificabili direttamente."
            )
        updates["allocation_mode"] = "shares"
        fields_set.add("allocation_mode")
    return kind


def _normalize_followed_model(updates: dict[str, Any], fields_set: set[str]) -> None:
    """Target per categorie e modello a strumenti sono alternativi: sceglierne uno
    azzera l'altro."""
    for target_field in ("target_model_id", "model_portfolio_id"):
        if target_field in fields_set:
            updates[target_field] = (
                str(updates[target_field]).strip() or None
                if updates[target_field]
                else None
            )
    if updates.get("target_model_id") and updates.get("model_portfolio_id"):
        raise PortfolioError("Scegli un solo modello obiettivo.")
    for selected, other in (
        ("target_model_id", "model_portfolio_id"),
        ("model_portfolio_id", "target_model_id"),
    ):
        if updates.get(selected):
            updates[other] = None
            fields_set.add(other)


def _positions_key(rows: list[dict[str, Any]], current: dict[str, Any]) -> list[tuple]:
    """Le posizioni come si confrontano: nei modelli per categorie il peso non conta."""
    return [
        (
            row["card_id"],
            row.get("shares"),
            None
            if current.get("construction_mode") == "categories"
            else row.get("weight_pct"),
            bool(row.get("enabled", True)),
            row.get("category_id"),
            row.get("relative_weight_pct"),
            row.get("absolute_weight_pct"),
            row.get("sort_order", 0),
        )
        for row in sorted(
            rows, key=lambda row: (row.get("sort_order", 0), row["card_id"])
        )
    ]
