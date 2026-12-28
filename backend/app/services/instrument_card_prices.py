"""Prezzi di una scheda: aggiornamento per tipo, scadenza, prezzi manuali, esclusioni e serie."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from app.db.cache import (
    add_price_exclusion,
    get_latest_price,
    get_price_coverage,
    get_price_exclusions,
    get_price_points,
    remove_price_exclusion,
)
from app.db.instrument_cards import (
    require_instrument_card,
)
from app.schemas.instrument_card import (
    ManualPriceRequest,
    ManualPriceResponse,
    PriceAnomalyCandidate,
    PriceExclusionItem,
    PriceExclusionRequest,
    PriceExclusionResponse,
    PricePoint,
    PriceSeriesResponse,
)
from app.schemas.market import (
    PriceRefreshRequest,
    PriceRefreshResponse,
    PriceRefreshResult,
)
from app.schemas.price_validation import with_validation
from app.services.acquisition_lock import card_operation
from app.services.errors import MarketDataError
from app.services.instrument_card_profiles import (
    InstrumentCardError,
    int_or_zero,
    morningstar_identifiers_from_data,
)
from app.services.market_data import AnalysisService
from app.services.price_anomalies import detect_spikes
from app.services.price_freshness import refresh_result, skip_reason, skipped_result
from app.services.price_ingestion import (
    PriceStorageError,
    persist_history,
    price_attempt,
)
from app.services.price_routing import (
    default_price_provider as _default_price_provider,
)
from app.services.price_routing import (
    price_symbol_for_card as _price_symbol_for_card,
)
from app.services.price_routing import (
    write_route,
)
from app.services.price_routing import (
    yahoo_symbol_for_card as _yahoo_symbol_for_card,
)
from app.services.price_validation import source_today
from app.services.provider_contract import ProviderFailure, provider_error_code
from app.services.text import clean_text as _clean_text


class InstrumentCardPrices:
    """Aggiornamento e correzione dei prezzi delle schede."""

    @card_operation(method=True, activity="history")
    def refresh_prices(
        self, card_id: str, *, force: bool = False, end_date: date | None = None
    ) -> PriceRefreshResponse:
        current = require_instrument_card(card_id)
        start_date = date(1900, 1, 1)
        end_date = end_date or date.today()

        # Senza ISIN non c'e' fonte da interrogare: la serie si calcola dal
        # rendimento fisso, se c'e', altrimenti valgono i prezzi scritti a mano.
        from app.services import fixed_yield

        if fixed_yield.has_fixed_yield(current):
            return fixed_yield.sync_prices(card_id, current, end_date)
        if fixed_yield.is_unlisted(current):
            return fixed_yield.unlisted_skip(card_id, end_date)

        instrument_type = str(current.get("instrument_type") or "etf")
        # Uno strumento a scadenza sparisce dai listini il giorno del rimborso, e
        # da li' in poi non c'e' piu' niente da scaricare: vale per gli ETF e i
        # fondi a scadenza, che dopo la liquidazione non quotano piu' da nessuna
        # parte.
        #
        # Non vale piu' per le obbligazioni e i certificati: Borsa Italiana ne
        # conserva la serie fino al giorno del rimborso, e ricostruirla e'
        # l'unico modo di vedere com'e' andato un titolo tenuto fino alla fine.
        # Il controvalore resta comunque quello che dice matured_price -- il
        # corso di rimborso per un bond, niente per un certificato finche' non
        # lo si scrive -- e non lo decidono i prezzi in cache. Con un prezzo di
        # rimborso noto, la serie si chiude li' (_close_matured).
        maturity = _clean_text(current.get("maturity_date"))
        if (
            instrument_type not in {"bond", "certificate"}
            and maturity
            and maturity <= date.today().isoformat()
        ):
            redemption = current.get("redemption_price")
            if redemption:
                how = f"La posizione è valutata al prezzo di rimborso ({redemption})"
            else:
                how = (
                    "La posizione non è valorizzata, perché il prezzo di rimborso non è "
                    "impostato sulla scheda"
                )
            raise InstrumentCardError(
                f"Strumento scaduto il {maturity}: i prezzi non sono più aggiornabili. "
                f"{how}; registra l'operazione di rimborso nel portafoglio."
            )
        if instrument_type in ("bond", "certificate"):
            closed = self._close_matured(
                card_id, current, start_date=start_date, end_date=end_date, force=force
            )
            if closed is not None:
                return closed
        if instrument_type in ("bond", "certificate"):
            return self._refresh_routed_prices(
                card_id, current, start_date=start_date, end_date=end_date, force=force
            )
        if (
            instrument_type in {"index", "stock"}
            or current.get("price_provider") == "yahoo"
        ):
            route = write_route(card_id, current)
            if route is None:
                raise InstrumentCardError(
                    "La scheda non ha un ticker Yahoo configurato."
                )
            try:
                return AnalysisService().refresh_history(
                    _price_refresh_request(
                        provider=route.provider,
                        symbol=route.symbol,
                        start_date=start_date,
                        end_date=end_date,
                        force=force,
                    )
                )
            except MarketDataError as exc:
                raise InstrumentCardError(
                    f"Prezzi non aggiornati (Yahoo {route.symbol}): {exc}"
                ) from exc

        # Dove vive la serie di questa scheda lo dice una funzione sola, la
        # stessa che lo dira' a chi legge: sotto il securityID del listing, non
        # sotto l'ISIN (vedi price_symbols).
        route = write_route(card_id, current)
        if route is None:
            raise InstrumentCardError(
                "La scheda non ha un ISIN da cui ricavare i prezzi Morningstar."
            )
        symbol = route.symbol
        before = get_price_coverage("morningstar", symbol)
        # Stessa regola della via comune: se la serie e' gia' all'ultima seduta,
        # o se si e' appena chiesto, non c'e' niente da chiedere. Qui pesa piu'
        # che altrove, perche' un NAV Morningstar arriva sempre con l'intera
        # storia dietro -- ed e' anche il caso per cui esiste il freno breve: il
        # NAV di venerdi' esce sabato, quindi il calendario da solo non basta
        # mai a fermare due click di fila.
        reason = None if force else skip_reason(before)
        if reason is not None:
            return PriceRefreshResponse(
                provider="morningstar",
                start_date=start_date,
                end_date=end_date,
                results=[skipped_result(symbol, before, reason)],
            )

        try:
            with price_attempt("morningstar", symbol):
                history = self.morningstar_service.fetch_history(
                    symbol,
                    start_date=start_date,
                    end_date=end_date,
                    item_range=int_or_zero(current.get("morningstar_item_range")),
                    morningstar_identifiers=morningstar_identifiers_from_data(current),
                )
                validation = persist_history(
                    "morningstar",
                    symbol,
                    {
                        "provider": "morningstar",
                        "symbol": symbol,
                        "display_name": history.fund.get("name")
                        or current.get("name")
                        or symbol,
                        "currency": history.fund.get("currency"),
                        "security_id": history.fund.get("code"),
                        "isin": history.fund.get("isin"),
                        "quote_type": history.fund.get("asset_type")
                        or current.get("quote_type"),
                        "exchange_name": history.fund.get("exchange")
                        or current.get("exchange"),
                    },
                    history.rows,
                    instrument_type=instrument_type,
                    expected={
                        "currency": current.get("currency"),
                        "isin": current.get("isin"),
                        "security_id": current.get("morningstar_security_id"),
                    },
                )
        except ProviderFailure as morningstar_error:
            if (
                isinstance(morningstar_error, PriceStorageError)
                or provider_error_code(morningstar_error) == "invalid_data"
            ):
                raise InstrumentCardError(str(morningstar_error)) from morningstar_error
            yahoo_symbol = _clean_text(
                current.get("yahoo_symbol")
            ) or _yahoo_symbol_for_card(current)
            if not yahoo_symbol:
                raise InstrumentCardError(
                    f"Prezzi Morningstar non disponibili ({morningstar_error}); "
                    "nessun ticker Yahoo ricavabile dalla scheda."
                ) from morningstar_error
            try:
                return AnalysisService().refresh_history(
                    _price_refresh_request(
                        provider="yahoo",
                        symbol=yahoo_symbol,
                        start_date=start_date,
                        end_date=end_date,
                        force=force,
                    )
                )
            except MarketDataError as yahoo_error:
                raise InstrumentCardError(
                    f"Prezzi non aggiornati. Morningstar: {morningstar_error}; "
                    f"Yahoo {yahoo_symbol}: {yahoo_error}"
                ) from yahoo_error

        after = get_price_coverage("morningstar", symbol)
        # Anche qui l'esito lo decide la copertura, non il fatto che Morningstar abbia
        # risposto: un fondo chiuso continua a restituire la sua storia per mesi.
        return PriceRefreshResponse(
            provider="morningstar",
            start_date=start_date,
            end_date=end_date,
            results=[
                with_validation(
                    refresh_result(symbol, validation.rows_received, before, after),
                    validation.public(),
                )
            ],
        )

    def _refresh_routed_prices(
        self,
        card_id: str,
        current: dict[str, Any],
        *,
        start_date: date,
        end_date: date,
        force: bool = False,
    ) -> PriceRefreshResponse:
        """Prezzi di un'obbligazione o di un certificato, dalla rotta di scrittura.

        Obbligazione: Borsa Italiana (il MOT quota per ISIN, l'unico
        identificativo che si ha sempre sotto mano), salvo ticker Yahoo
        esplicito per i titoli quotati altrove: scriverlo sulla scheda e' una
        scelta, e ha la precedenza. Certificato: l'API che alimenta il grafico
        del sito, sotto ('borsaitaliana', ISIN). La scelta la fa write_route, che
        e' anche quella che chi legge poi ripercorre.

        Il tipo arriva al registro dei provider solo per i certificati: il
        servizio delle obbligazioni, interrogato su un certificato, risponde zero
        righe invece che un errore. Prima i certificati saltavano il registro, e
        senza l'incrementale riscaricavano milleduecento righe a ogni click.
        """
        certificate = current.get("instrument_type") == "certificate"
        route = write_route(card_id, current)
        if route is None:
            raise InstrumentCardError(
                "La scheda non ha un ISIN valido da cui scaricare i prezzi."
                if certificate
                else "La scheda non ha un ISIN né un ticker Yahoo da cui scaricare i prezzi."
            )

        try:
            return AnalysisService().refresh_history(
                _price_refresh_request(
                    provider=route.provider,
                    symbol=route.symbol,
                    start_date=start_date,
                    end_date=end_date,
                    instrument_type="certificate" if certificate else None,
                    force=force,
                )
            )
        except MarketDataError as exc:
            raise InstrumentCardError(
                f"Prezzi non aggiornati ({route.label} {route.symbol}): {exc}"
            ) from exc

    def _close_matured(
        self,
        card_id: str,
        current: dict[str, Any],
        *,
        start_date: date,
        end_date: date,
        force: bool = False,
    ) -> PriceRefreshResponse | None:
        """La serie di un titolo rimborsato si chiude al prezzo di rimborso.

        Vale per le obbligazioni e per i certificati che hanno un prezzo di
        rimborso sulla scheda. Un certificato richiamato in anticipo esce dalle
        quotazioni e Borsa Italiana ne cancella presto la serie: senza la
        chiusura il suo andamento restava senza punti fino al rimborso. Un
        certificato senza prezzo di rimborso resta com'era: quanto rimborsa
        dipende dal sottostante, e non lo si inventa.

        Il MOT smette di quotare un titolo qualche seduta prima della scadenza:
        la chiusura del giorno del rimborso non la pubblica mai. Chi la aspettava
        -- le automazioni, che la mettono come ultima seduta attesa -- restava in
        attesa per sempre, riscaricando ogni volta la stessa serie ferma. Ma quel
        prezzo si conosce: e' il corso di rimborso. Si scrive come prezzo manuale
        (provider 'manual', symbol = card_id), che le letture accodano dove la
        serie del fornitore finisce, e da li' la serie e' completa.

        None se il titolo non e' ancora scaduto, o se del rimborso non si sa il
        prezzo: si aggiorna come sempre.
        """
        from app.services.portfolios import maturity_terms

        terms = maturity_terms(current)
        if terms is None or terms[0] > date.today() or terms[1] is None:
            return None
        maturity, redemption = terms
        route = write_route(card_id, current)
        provider = route.provider if route is not None else "borsaitaliana"
        symbol = route.symbol if route is not None else card_id
        closing = get_latest_price("manual", card_id, until=maturity)
        closed = (
            closing is not None
            and str(closing["trade_date"]) == maturity.isoformat()
            and float(closing["price"] or 0) == redemption
        )
        if closed and not force:
            coverage = get_price_coverage("manual", card_id)
            return PriceRefreshResponse(
                provider=provider,
                start_date=start_date,
                end_date=end_date,
                results=[
                    PriceRefreshResult(
                        symbol=symbol,
                        status="skipped",
                        last_date=maturity.isoformat(),
                        before=coverage,
                        after=coverage,
                        message=(
                            f"Rimborso del {maturity.isoformat()} a {redemption:g}: "
                            "serie chiusa."
                        ),
                    )
                ],
            )

        # Un ultimo giro dal fornitore, fino alla scadenza, per le sedute che
        # mancano. Se non risponde piu' la chiusura si scrive lo stesso: il
        # rimborso non dipende dal listino.
        note = ""
        if route is not None:
            try:
                self._refresh_routed_prices(
                    card_id,
                    current,
                    start_date=start_date,
                    end_date=min(end_date, maturity),
                    force=force,
                )
            except InstrumentCardError as exc:
                note = f" {exc}"
        before = get_price_coverage("manual", card_id)
        with price_attempt("manual", card_id):
            validation = persist_history(
                "manual",
                card_id,
                {
                    "display_name": current.get("name"),
                    "currency": current.get("currency"),
                    "quote_type": current.get("quote_type"),
                    "last_synced_at": datetime.now(UTC).isoformat(),
                },
                [
                    {
                        "trade_date": maturity.isoformat(),
                        "close": redemption,
                        "fetched_at": datetime.now(UTC).isoformat(),
                    }
                ],
                instrument_type=str(current.get("instrument_type") or "bond"),
            )
        after = get_price_coverage("manual", card_id)
        return PriceRefreshResponse(
            provider=provider,
            start_date=start_date,
            end_date=end_date,
            results=[
                with_validation(
                    PriceRefreshResult(
                        symbol=symbol,
                        status="updated",
                        rows_received=1,
                        new_rows=max(
                            int(after.get("row_count") or 0)
                            - int(before.get("row_count") or 0),
                            0,
                        ),
                        last_date=maturity.isoformat(),
                        before=before,
                        after=after,
                        message=(
                            f"Rimborso del {maturity.isoformat()}: chiusura impostata "
                            f"al prezzo di rimborso ({redemption:g}).{note}"
                        ),
                    ),
                    validation.public(),
                )
            ],
        )

    def add_manual_price(
        self, card_id: str, payload: ManualPriceRequest
    ) -> ManualPriceResponse:
        """Registra un prezzo inserito a mano (provider 'manual', symbol = card_id).

        Il ripiego quando nessuna fonte copre il titolo: le obbligazioni fuori
        dal MOT e senza ticker Yahoo, o scadute da cosi' tanto che Borsa Italiana
        non ne conserva piu' la serie. Disponibile per qualsiasi scheda.
        """
        current = require_instrument_card(card_id)
        if payload.trade_date > source_today("Europe/Rome"):
            raise InstrumentCardError(
                "La data del prezzo manuale non può essere nel futuro."
            )

        now = datetime.now(UTC).isoformat()
        with price_attempt("manual", card_id):
            validation = persist_history(
                "manual",
                card_id,
                {
                    "display_name": current.get("name"),
                    "currency": current.get("currency"),
                    "quote_type": current.get("quote_type"),
                    "last_synced_at": now,
                },
                [
                    {
                        "trade_date": payload.trade_date.isoformat(),
                        "close": payload.price,
                        "fetched_at": now,
                    }
                ],
                instrument_type=current.get("instrument_type"),
            )
        from app.services.card_prices import save_manual_price_note

        note = save_manual_price_note(card_id, payload.trade_date, payload.note)
        return ManualPriceResponse(
            card_id=card_id,
            trade_date=payload.trade_date.isoformat(),
            price=payload.price,
            note=note,
            **validation.public(),
        )

    def get_price_series(
        self, card_id: str, provider: str | None = None
    ) -> PriceSeriesResponse:
        """Serie storica grezza di una scheda, con spike proposti ed esclusioni.

        Serve alla revisione: mostra ogni punto (esclusi compresi, marcati), i
        candidati anomali da confermare e i punti gia' esclusi. La correzione e'
        sempre riferita alla coppia (provider, symbol) giusta -- attenzione ai
        multi-listing Morningstar chiavati sul securityID.
        """
        current = require_instrument_card(card_id)

        resolved_provider = _clean_text(provider) or _default_price_provider(
            str(current.get("instrument_type") or "etf")
        )
        symbol = _price_symbol_for_card(card_id, current, resolved_provider)
        if not symbol:
            raise InstrumentCardError(
                "Impossibile determinare il simbolo dei prezzi per questa scheda "
                f"con il provider '{resolved_provider}'."
            )

        start_date = date(1900, 1, 1)
        end_date = date.today()
        points = get_price_points(resolved_provider, symbol, start_date, end_date)
        exclusions = get_price_exclusions(resolved_provider, symbol)
        excluded_dates = {str(row["trade_date"]) for row in exclusions}
        candidates = [
            PriceAnomalyCandidate(
                trade_date=str(candidate["date"]),
                price=candidate["price"],
                prev_price=candidate["prev_price"],
                next_price=candidate["next_price"],
                pct_change=candidate["pct_change"],
                reason=candidate["reason"],
            )
            for candidate in detect_spikes(points)
            # Chi e' gia' escluso non e' un candidato: sta nell'elenco esclusioni.
            if str(candidate["date"]) not in excluded_dates
        ]

        notes = {}
        if resolved_provider == "manual":
            from app.services.card_prices import manual_price_notes

            notes = manual_price_notes(card_id)
        return PriceSeriesResponse(
            card_id=card_id,
            provider=resolved_provider,
            symbol=symbol,
            points=[
                PricePoint(
                    trade_date=str(point["date"]),
                    price=point.get("price"),
                    excluded=bool(point.get("excluded")),
                    exclusion_reason=point.get("exclusion_reason"),
                    note=notes.get(str(point["date"])),
                )
                for point in points
            ],
            candidates=candidates,
            exclusions=[
                PriceExclusionItem(
                    trade_date=str(row["trade_date"]),
                    reason=row.get("reason"),
                    created_at=row.get("created_at"),
                    created_by=row.get("created_by"),
                )
                for row in exclusions
            ],
        )

    def exclude_price(
        self,
        card_id: str,
        payload: PriceExclusionRequest,
        created_by: str | None = None,
    ) -> PriceExclusionResponse:
        """Marca un giorno come anomalo: sparisce dai calcoli, il grezzo resta."""
        current = require_instrument_card(card_id)

        provider = _clean_text(payload.provider)
        if provider not in {"morningstar", "yahoo", "borsaitaliana", "manual"}:
            raise InstrumentCardError("Provider dei prezzi non valido.")
        symbol = _price_symbol_for_card(card_id, current, provider)
        if not symbol:
            raise InstrumentCardError(
                "Impossibile determinare il simbolo dei prezzi per questa scheda."
            )
        if payload.trade_date > date.today():
            raise InstrumentCardError(
                "La data del prezzo da escludere non può essere nel futuro."
            )

        existing = get_price_points(
            provider, symbol, payload.trade_date, payload.trade_date
        )
        if not existing:
            raise InstrumentCardError(
                "Nessun prezzo su quella data per la serie indicata: niente da escludere."
            )

        add_price_exclusion(
            provider,
            symbol,
            payload.trade_date.isoformat(),
            _clean_text(payload.reason),
            created_by,
        )
        return PriceExclusionResponse(
            card_id=card_id,
            provider=provider,
            trade_date=payload.trade_date.isoformat(),
            excluded=True,
        )

    def restore_price(
        self, card_id: str, provider: str, trade_date: str
    ) -> PriceExclusionResponse:
        """Toglie l'esclusione di un giorno: il prezzo grezzo torna a valere."""
        current = require_instrument_card(card_id)

        provider_clean = _clean_text(provider)
        if provider_clean not in {"morningstar", "yahoo", "borsaitaliana", "manual"}:
            raise InstrumentCardError("Provider dei prezzi non valido.")
        symbol = _price_symbol_for_card(card_id, current, provider_clean)
        if not symbol:
            raise InstrumentCardError(
                "Impossibile determinare il simbolo dei prezzi per questa scheda."
            )

        remove_price_exclusion(provider_clean, symbol, trade_date)
        return PriceExclusionResponse(
            card_id=card_id,
            provider=provider_clean,
            trade_date=trade_date,
            excluded=False,
        )


def _price_refresh_request(
    *,
    provider: str,
    symbol: str,
    start_date: date,
    end_date: date,
    instrument_type: str | None = None,
    force: bool = False,
) -> PriceRefreshRequest:
    return PriceRefreshRequest(
        provider=provider,  # type: ignore[arg-type]
        symbol=symbol,
        start_date=start_date,
        end_date=end_date,
        instrument_type=instrument_type,
        force=force,
    )
