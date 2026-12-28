"""L'analisi comparata di strumenti e portafogli, dalla cache locale.

`AnalysisService` compone le serie degli strumenti (qui) e dei portafogli
(`composite_series`), le passa ai calcoli di `analysis_frames` e scrive le note di
metodo. Ricerca e download dai provider sono in `market_downloads`.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any

import pandas as pd

from app.db.cache import (
    get_instrument,
    get_price_coverage,
    get_prices,
)
from app.db.instrument_cards import (
    find_instrument_card_candidates,
    get_instrument_card,
)
from app.db.portfolios import get_portfolio
from app.schemas.market import (
    AnalysisInstrumentInput,
    AnalysisProviderLiteral,
    AnalysisRequest,
    AnalysisResponse,
    InstrumentSummary,
    MaxStartRequest,
    MaxStartResponse,
    PositionContribution,
)
from app.services.analysis_frames import (
    build_correlation_matrix,
    build_drawdown_frame,
    build_metrics,
    build_normalized_frame,
    build_rolling_frame,
    frame_return_pct,
    frame_to_payload,
    window_label,
)
from app.services.composite_series import CompositeSeries, rebalancing_label
from app.services.errors import MarketDataError, NotFoundError
from app.services.fx import get_rate_series, normalize_currency
from app.services.instrument_labels import abbreviate_name, legend_label
from app.services.market_downloads import MarketDownloads
from app.services.price_symbols import canonical_symbol
from app.services.risk_free import load_estr
from app.services.text import clean_text

#: Oltre questo numero di serie il grafico non e' piu' leggibile e la pagina non e'
#: piu' usabile: meglio dirlo che disegnarlo. Il tetto morde solo espandendo i
#: componenti -- senza, il massimo e' 12 strumenti + 6 portafogli.
_MAX_SERIES = 40


def _risk_free(payload):
    """Il tasso privo di rischio dello Sharpe: fisso, €STR o zero, con la sua nota."""
    if payload.risk_free_rate is not None:
        fixed_rate = payload.risk_free_rate
        note = f"Lo Sharpe usa un tasso privo di rischio del {fixed_rate * 100:.2f}% annuo."
        return (
            {"source": "fixed", "rate_pct": round(fixed_rate * 100, 4)},
            note,
            lambda start, end: fixed_rate,
        )
    estr = load_estr()
    if estr is not None:
        note = (
            "Lo Sharpe sottrae il rendimento dell'€STR (BCE) nel periodo di ogni voce"
            + (
                f"; prima del {estr.first.strftime('%d/%m/%Y')}, quando l'€STR non c'era, il tasso è zero."
                if payload.start_date and payload.start_date < estr.first
                else "."
            )
        )
        return (
            {"source": "estr", "since": estr.first, "until": estr.last},
            note,
            estr.annual_rate,
        )
    note = (
        "Lo Sharpe usa un tasso privo di rischio dello 0%: l'€STR non è ancora "
        "stato importato (Analisi › Dati e fonti, Aggiorna BCE)."
    )
    return {"source": "zero"}, note, lambda start, end: 0.0


def _method_notes(payload, rolling_window_label, sharpe_note, response_provider):
    """Le note di metodo che dipendono solo dalla richiesta."""
    instruments = payload.instruments
    rolling_position_label = (
        "iniziale" if payload.rolling_window_position == "start" else "finale"
    )
    notes = [
        "Il confronto normalizzato usa 100 come base alla prima data comune disponibile per tutti i simboli selezionati all'interno del periodo visualizzato.",
        f"Il rolling return usa una finestra di {rolling_window_label} e viene assegnato alla data {rolling_position_label} della finestra.",
        "L'analisi legge solo la cache locale. Usa 'Aggiorna prezzi in cache' per scaricare o aggiornare le serie storiche dai provider.",
        f"Volatilita' e Sharpe annualizzano i rendimenti giornalieri su 252 giorni di borsa. {sharpe_note}",
    ]
    if payload.currency_mode == "eur":
        notes.append(
            "Le serie sono convertite in euro ai cambi in cache: rendimenti, "
            "volatilita' e drawdown includono quindi il rendimento di cambio, "
            "come li vede chi investe in euro."
        )
    else:
        notes.append(
            "Ogni serie e' nella sua valuta di quotazione: il rendimento di cambio "
            "e' escluso. Attenzione a confrontare strumenti in valute diverse, e con "
            "i portafogli, che restano in euro."
        )
    if response_provider == "mixed":
        notes.append(
            "Ogni strumento usa il provider indicato: ticker con Yahoo Finance, ISIN con Morningstar/mstarpy."
        )
    if any(instrument.leverage != 1 for instrument in instruments):
        notes.append(
            "La leva moltiplica il rendimento giornaliero nella valuta di misura "
            "(ribilanciamento giornaliero, come un ETF a leva) e non include il "
            "costo del finanziamento."
        )
    if any(instrument.provider == "morningstar" for instrument in instruments):
        notes.append(
            "Con Morningstar i ticker brevi possono essere ambigui: se un lookup fallisce o punta allo strumento sbagliato, usa ISIN o nome completo."
        )
    return notes


def _portfolio_notes(composites):
    notes = []
    for composite in composites:
        if (composite.get("allocation_mode") or "shares") == "weight":
            notes.append(
                f"'{composite.get('name')}' e' calcolato a pesi target con "
                f"{rebalancing_label(str(composite.get('rebalancing') or 'daily'))}, "
                "base 100 in euro alla prima data comune delle posizioni "
                "(include il rendimento di cambio)."
            )
    if any((c.get("allocation_mode") or "shares") == "shares" for c in composites):
        notes.append(
            "I portafogli in modalita' quote sono la somma dei controvalori "
            "(quote x prezzo) convertiti in euro ai cambi in cache."
        )
    return notes


def _with_contributions(summary, composite, components):
    """Da dove viene il risultato: sempre, non solo con le posizioni a schermo.
    Le serie delle posizioni restano una scelta."""
    return summary.model_copy(
        update={
            "portfolio_id": str(composite.get("id")),
            "portfolio_kind": (
                "benchmark" if str(composite.get("kind")) == "benchmark" else "model"
            ),
            "contributions": [
                PositionContribution(
                    name=component.name,
                    card_id=component.card_id,
                    weight_pct=component.weight_pct,
                    return_pct=frame_return_pct(component.frame),
                    contribution_pct=component.contribution_pct,
                )
                for component in components
            ],
        }
    )


def _component_summary(component, component_key, parent_key):
    return InstrumentSummary(
        symbol=component_key,
        provider="composite",
        analysis_key=component_key,
        display_name=component.name,
        label=abbreviate_name(component.name) or component.name,
        currency="EUR",
        quote_type="Componente",
        exchange_name=None,
        first_date=component.frame["date"].min().date(),
        last_date=component.frame["date"].max().date(),
        last_fetched_at=None,
        observations=len(component.frame),
        parent_key=parent_key,
        weight_pct=component.weight_pct,
        contribution_pct=component.contribution_pct,
    )


class AnalysisService(CompositeSeries, MarketDownloads):
    def build_analysis(
        self,
        payload: AnalysisRequest,
        user_id: str | None = None,
    ) -> AnalysisResponse:
        instruments = payload.instruments
        analysis_keys = _analysis_keys(instruments)
        composites = self._load_composites(payload.portfolios, user_id)
        if not instruments and not composites:
            raise MarketDataError("Seleziona almeno uno strumento o un portafoglio.")
        response_provider = _response_provider(
            instruments, has_composites=bool(composites)
        )
        rolling_window_label = window_label(
            payload.rolling_window_value,
            payload.rolling_window_unit,
        )
        risk_free, sharpe_note, rate_for = _risk_free(payload)
        notes = _method_notes(
            payload, rolling_window_label, sharpe_note, response_provider
        )
        series_by_symbol: dict[str, pd.DataFrame] = {}
        instrument_summaries: list[InstrumentSummary] = []
        for instrument, analysis_key in zip(instruments, analysis_keys, strict=True):
            frame, summary = self._instrument_series(instrument, analysis_key, payload)
            series_by_symbol[analysis_key] = frame
            instrument_summaries.append(summary)

        all_keys = list(analysis_keys)
        expanded = {
            selection.portfolio_id
            for selection in payload.portfolios
            if selection.include_components
        }
        for composite in composites:
            key = _unique_composite_key(str(composite["name"]), all_keys)
            all_keys.append(key)
            if str(composite.get("kind")) == "real":
                frame, summary, real_notes = self._build_real_series(
                    composite,
                    analysis_key=key,
                    user_id=user_id,
                    start_date=payload.start_date,
                    end_date=payload.end_date,
                )
                series_by_symbol[key] = frame
                instrument_summaries.append(summary)
                notes.extend(real_notes)
                continue
            frame, summary, components = self._build_composite_series(
                composite,
                analysis_key=key,
                start_date=payload.start_date,
                end_date=payload.end_date,
            )
            series_by_symbol[key] = frame
            instrument_summaries.append(
                _with_contributions(summary, composite, components)
            )
            if str(composite.get("id")) not in expanded:
                continue
            for component in components:
                component_key = _unique_composite_key(
                    f"{key} · {component.name}", all_keys
                )
                all_keys.append(component_key)
                series_by_symbol[component_key] = component.frame
                instrument_summaries.append(
                    _component_summary(component, component_key, key)
                )
            notes.append(
                f"Le posizioni di '{composite.get('name')}' sono mostrate a parte: la "
                "curva di ognuna e' il suo prezzo in euro, il contributo e' quanti punti "
                "percentuali del rendimento del portafoglio vengono da lei "
                "(ribilanciamento compreso, e la somma fa il rendimento del portafoglio)."
            )

        if len(all_keys) > _MAX_SERIES:
            raise MarketDataError(
                f"{len(all_keys)} serie da confrontare: oltre {_MAX_SERIES} il grafico "
                "non si legge piu'. Togli qualche strumento, oppure mostra le posizioni "
                "di un portafoglio alla volta."
            )
        notes += _portfolio_notes(composites)
        index_keys = [
            summary.analysis_key or summary.symbol
            for summary in instrument_summaries
            if (summary.quote_type or "").upper() == "INDEX"
        ]
        if index_keys:
            notes.append(
                f"Attenzione: {', '.join(index_keys)} e' un indice Yahoo. Molti indici sono "
                "price return (senza dividendi): per confronti corretti con ETF ad accumulazione "
                "usa la variante total return dell'indice, se disponibile."
            )

        normalized_frame, base_date = build_normalized_frame(series_by_symbol)
        rolling_frame = build_rolling_frame(
            series_by_symbol=series_by_symbol,
            requested_start=payload.start_date,
            requested_end=payload.end_date,
            rolling_window_value=payload.rolling_window_value,
            rolling_window_unit=payload.rolling_window_unit,
            rolling_window_position=payload.rolling_window_position,
        )
        drawdown_frame = build_drawdown_frame(series_by_symbol)
        metrics = build_metrics(
            series_by_symbol=series_by_symbol,
            instrument_summaries=instrument_summaries,
            rolling_frame=rolling_frame,
            risk_free=rate_for,
        )
        correlation_matrix = build_correlation_matrix(series_by_symbol)

        return AnalysisResponse(
            provider=response_provider,
            requested_symbols=all_keys,
            base_date=base_date,
            analysis_period={
                "start_date": payload.start_date,
                "end_date": payload.end_date,
                "effective_start_date": payload.start_date,
            },
            rolling_window={
                "value": payload.rolling_window_value,
                "unit": payload.rolling_window_unit,
                "label": rolling_window_label,
                "position": payload.rolling_window_position,
            },
            normalized_series=frame_to_payload(normalized_frame),
            rolling_returns=frame_to_payload(rolling_frame),
            drawdown_series=frame_to_payload(drawdown_frame),
            instruments=instrument_summaries,
            metrics=metrics,
            correlation_matrix=correlation_matrix,
            notes=notes,
            risk_free=risk_free,
        )

    def _instrument_series(self, instrument, analysis_key, payload):
        """La serie di uno strumento dalla cache, nella valuta e con la leva scelte."""
        provider_name = instrument.provider
        symbol = instrument.symbol
        # L'utente indica un ETF con l'ISIN, ma i prezzi vivono sotto il
        # securityID del listing: si traduce per leggere la cache, e si tiene
        # l'ISIN per quello che l'utente legge nei grafici e nella tabella.
        source_name, cache_symbol, card = _instrument_source(
            instrument, payload.start_date, payload.end_date
        )
        rows = get_prices(
            provider=source_name,
            symbol=cache_symbol,
            start_date=payload.start_date,
            end_date=payload.end_date,
        )
        if not rows:
            raise MarketDataError(
                f"Nessun dato disponibile in cache per {_instrument_label(instrument, card)} "
                "nel periodo richiesto. Aggiorna prima i prezzi in cache."
            )

        metadata = get_instrument(source_name, cache_symbol) or {
            "provider": source_name,
            "symbol": symbol,
            "display_name": (card or {}).get("name") or symbol,
            "currency": (card or {}).get("currency"),
            "quote_type": None,
            "exchange_name": None,
        }

        raw_frame = pd.DataFrame(rows)
        frame = pd.DataFrame(
            {
                "date": pd.to_datetime(raw_frame["date"]).to_numpy(),
                "price": pd.to_numeric(raw_frame["price"], errors="coerce").to_numpy(),
            }
        )
        frame = (
            frame.dropna(subset=["price"]).sort_values("date").reset_index(drop=True)
        )
        if frame.empty:
            raise MarketDataError(f"Serie storica vuota per {symbol}.")
        if (frame["price"] <= 0).any():
            raise MarketDataError(
                f"Rendimenti non calcolabili per {symbol}: la serie contiene prezzi zero."
            )

        frame, display_currency = self._to_display_currency(
            frame,
            currency=metadata.get("currency"),
            currency_mode=payload.currency_mode,
            label=str(metadata.get("display_name") or symbol),
            start_date=payload.start_date,
            end_date=payload.end_date,
        )

        frame = _apply_daily_leverage(
            frame,
            instrument.leverage,
            label=str(metadata.get("display_name") or symbol),
        )
        coverage = get_price_coverage(source_name, cache_symbol)

        label = _instrument_legend_label(provider_name, symbol, metadata)
        if instrument.leverage != 1:
            label = f"{label} {_leverage_text(instrument.leverage)}"
        summary = InstrumentSummary(
            symbol=symbol,
            provider=provider_name,
            source_provider=source_name if source_name != provider_name else None,
            analysis_key=analysis_key,
            display_name=metadata.get("display_name"),
            label=label,
            currency=display_currency,
            quote_type=metadata.get("quote_type"),
            exchange_name=metadata.get("exchange_name"),
            first_date=frame["date"].min().date(),
            last_date=frame["date"].max().date(),
            last_fetched_at=(
                str(coverage["last_fetched_at"])
                if coverage.get("last_fetched_at")
                else None
            ),
            observations=len(frame),
            leverage=instrument.leverage,
        )
        return frame[["date", "price"]].copy(), summary

    def _to_display_currency(
        self,
        frame: pd.DataFrame,
        *,
        currency: Any,
        currency_mode: str,
        label: str,
        start_date: date,
        end_date: date,
    ) -> tuple[pd.DataFrame, str | None]:
        """Porta in euro la serie di uno strumento, se e' quotato in altra valuta.

        Serve a rendere confrontabile cio' che sta sullo stesso grafico: le serie
        composite sono sempre in euro, quindi lasciare un ETF in dollari accanto a
        loro metteva a confronto due misure diverse: una col rendimento di cambio
        dentro e una senza. Per chi investe in euro il cambio e' rendimento vero,
        ed e' per questo che 'eur' e' il default.

        In modalita' 'native' non si converte nulla e ogni serie resta nella sua
        valuta: e' la vista giusta per giudicare lo strumento in se', ma i
        confronti fra valute diverse vanno letti sapendolo.
        """
        normalized = normalize_currency(currency)
        if currency_mode != "eur" or not normalized or normalized == "EUR":
            return frame, normalized

        rates = get_rate_series(normalized, start_date, end_date)
        if not rates:
            raise MarketDataError(
                f"Nessun tasso {normalized}/EUR in cache per '{label}': aggiorna i "
                "cambi prima dell'analisi, oppure passa alla valuta di quotazione."
            )

        converted = frame.copy()
        factors = converted["date"].dt.date.map(rates).to_numpy()
        # .loc e non converted["price"] = ...: con pandas 3 l'assegnazione
        # concatenata smette di aggiornare il DataFrame originale.
        converted.loc[:, "price"] = converted["price"].to_numpy() * factors
        # I giorni scoperti dai cambi cadono: meglio una serie piu' corta che un
        # prezzo convertito a un tasso inventato.
        converted = converted.dropna(subset=["price"]).reset_index(drop=True)
        if converted.empty:
            raise MarketDataError(
                f"I cambi {normalized}/EUR in cache non coprono il periodo richiesto "
                f"per '{label}': aggiorna i cambi prima dell'analisi."
            )
        return converted, "EUR"

    def _load_composites(
        self,
        selections: list[Any],
        user_id: str | None,
    ) -> list[dict[str, Any]]:
        composites: list[dict[str, Any]] = []
        for selection in selections or []:
            portfolio = (
                get_portfolio(selection.portfolio_id, user_id=user_id)
                if user_id
                else None
            )
            if portfolio is None:
                raise NotFoundError(
                    f"Portafoglio o benchmark non trovato (id {selection.portfolio_id})."
                )
            composites.append(portfolio)
        return composites

    def resolve_max_start(
        self,
        payload: MaxStartRequest,
        user_id: str | None = None,
    ) -> MaxStartResponse:
        instruments = payload.instruments
        per_symbol: list[dict[str, date | str]] = []
        start_dates: list[date] = []

        for instrument in instruments:
            resolved_start = _instrument_first_date(instrument, payload.end_date)
            if resolved_start is None:
                card = (
                    get_instrument_card(instrument.card_id)
                    if instrument.card_id
                    else None
                )
                raise MarketDataError(
                    f"Nessuna copertura storica in cache per {_instrument_label(instrument, card)}. "
                    "Aggiorna prima i prezzi in cache."
                )

            start_dates.append(resolved_start)
            per_symbol.append(
                {
                    "provider": instrument.provider,
                    "symbol": instrument.symbol,
                    "start_date": resolved_start,
                }
            )

        for composite in self._load_composites(payload.portfolios, user_id):
            resolved_start = self._composite_min_start(composite)
            start_dates.append(resolved_start)
            per_symbol.append(
                {
                    "provider": "composite",
                    "symbol": str(composite.get("name") or composite.get("id")),
                    "start_date": resolved_start,
                }
            )

        if not start_dates:
            raise MarketDataError("Nessuna copertura storica disponibile.")

        chosen_start = (
            min(start_dates) if payload.strategy == "oldest" else max(start_dates)
        )

        return MaxStartResponse(
            provider=_response_provider(
                instruments,
                has_composites=bool(payload.portfolios),
            ),
            strategy=payload.strategy,
            start_date=chosen_start,
            per_symbol=per_symbol,
        )


def _instrument_source(
    instrument: AnalysisInstrumentInput, start_date: date, end_date: date
) -> tuple[str, str, dict[str, Any] | None]:
    """Da dove leggere la serie di una voce: (provider, simbolo in cache, scheda).

    Una voce che viene da una scheda si cerca fra le fonti della scheda, con la
    regola di return_series (la serie piu' lunga fra le aggiornate): lo storico
    puo' stare su Yahoo anche se l'ETF si indica con l'ISIN. Senza scheda, o se
    la scheda non c'e' piu', vale la coppia provider:simbolo scritta dall'utente.
    """
    card = get_instrument_card(instrument.card_id) if instrument.card_id else None
    if card is not None:
        from app.services.return_series import total_return_route

        route = total_return_route(str(card["id"]), card, start_date, end_date)
        if route is not None:
            return route.provider, route.symbol, card
    return (
        instrument.provider,
        canonical_symbol(instrument.provider, instrument.symbol),
        card,
    )


def _instrument_first_date(
    instrument: AnalysisInstrumentInput, end_date: date
) -> date | None:
    """Il primo giorno di storico della voce, sulla fonte che l'analisi userebbe."""
    card = get_instrument_card(instrument.card_id) if instrument.card_id else None
    if card is not None:
        from app.services.return_series import total_return_start

        chosen = total_return_start(str(card["id"]), card, end_date)
        if chosen is not None:
            return chosen[1]
    coverage = get_price_coverage(
        instrument.provider, canonical_symbol(instrument.provider, instrument.symbol)
    )
    min_date = coverage.get("min_date")
    return date.fromisoformat(str(min_date)) if min_date else None


def _instrument_label(
    instrument: AnalysisInstrumentInput, card: dict[str, Any] | None
) -> str:
    if card is not None:
        return str(card.get("name") or instrument.symbol)
    return f"{instrument.provider}:{instrument.symbol}"


def _response_provider(
    instruments: list[AnalysisInstrumentInput],
    has_composites: bool = False,
) -> AnalysisProviderLiteral:
    providers: set[str] = {instrument.provider for instrument in instruments}
    if has_composites:
        providers.add("composite")
    if providers == {"yahoo"}:
        return "yahoo"
    if providers == {"morningstar"}:
        return "morningstar"
    if providers == {"composite"}:
        return "composite"
    return "mixed"


def _unique_composite_key(name: str, used_keys: list[str]) -> str:
    used = {key.upper() for key in used_keys}
    key = name
    suffix = 2
    while key.upper() in used:
        key = f"{name} ({suffix})"
        suffix += 1
    return key


def _analysis_keys(instruments: list[AnalysisInstrumentInput]) -> list[str]:
    # La leva entra nella chiave solo quando e' diversa da 1: le chiavi delle
    # analisi senza leva (e le serie spente salvate con esse) restano quelle.
    counts = Counter(
        (instrument.symbol.upper(), instrument.leverage) for instrument in instruments
    )
    used: set[str] = set()
    keys: list[str] = []

    for instrument in instruments:
        base_key = (
            instrument.symbol
            if counts[(instrument.symbol.upper(), instrument.leverage)] == 1
            else f"{instrument.provider}:{instrument.symbol}"
        )
        if instrument.leverage != 1:
            base_key = f"{base_key} {_leverage_text(instrument.leverage)}"
        key = base_key
        suffix = 2
        while key in used:
            key = f"{base_key} ({suffix})"
            suffix += 1
        used.add(key)
        keys.append(key)

    return keys


def _leverage_text(leverage: float) -> str:
    """2 -> "2×", 1.5 -> "1,5×": la forma breve per chiavi ed etichette."""
    return f"{leverage:g}×".replace(".", ",")


def _apply_daily_leverage(
    frame: pd.DataFrame, leverage: float, label: str
) -> pd.DataFrame:
    """Serie con leva ribilanciata ogni giorno, senza costo del finanziamento.

    Ogni rendimento giornaliero e' moltiplicato per la leva e i livelli si
    ricompongono dal primo prezzo. Un giorno in cui la perdita con leva arriva al
    100% azzera la serie per sempre: invece di proseguire da zero (e rendere
    incalcolabili rendimenti e volatilita') si ferma l'analisi dicendo quando.
    """
    if leverage == 1 or len(frame) < 2:
        return frame
    returns = frame["price"].pct_change().fillna(0.0)
    growth = 1.0 + leverage * returns
    wiped = growth <= 0
    if wiped.any():
        first = wiped.idxmax()
        day = pd.Timestamp(frame.loc[first, "date"]).strftime("%d/%m/%Y")
        raise MarketDataError(
            f"Con leva {_leverage_text(leverage)} la serie di {label} si azzera il "
            f"{day}: quel giorno lo strumento perde il {abs(returns[first]) * 100:.1f}%. "
            "Riduci la leva o sposta l'inizio del periodo dopo quella data."
        )
    leveraged = frame.copy()
    leveraged["price"] = float(frame["price"].iloc[0]) * growth.cumprod()
    return leveraged


def _find_card_for_symbol(symbol: str) -> dict[str, Any] | None:
    """La scheda che porta il ticker per un simbolo di analisi.

    Il simbolo puo' essere un ISIN, un securityID Morningstar o un ticker Yahoo:
    si prova su tutti e tre gli ancoraggi e si prende la prima scheda. Serve
    solo a leggere il ticker/nome per la legenda, quindi un match qualsiasi va
    bene.
    """
    cleaned = (symbol or "").strip()
    if not cleaned:
        return None
    candidates = find_instrument_card_candidates(
        isin=cleaned,
        morningstar_security_id=cleaned,
        yahoo_symbol=cleaned,
    )
    return candidates[0] if candidates else None


def _instrument_legend_label(
    provider: str, symbol: str, metadata: dict[str, Any]
) -> str:
    card = _find_card_for_symbol(symbol)
    if card:
        ticker = clean_text(card.get("canonical_symbol")) or clean_text(
            card.get("yahoo_symbol")
        )
        category = card.get("instrument_type") or metadata.get("quote_type")
        name = card.get("name") or metadata.get("display_name")
    else:
        ticker = None
        category = metadata.get("quote_type")
        name = metadata.get("display_name")

    # Per Yahoo il simbolo e' gia' il ticker; per un indice il "ticker" e' il
    # simbolo stesso (^GSPC). Cosi' azioni e indici restano col loro simbolo
    # anche senza una scheda salvata.
    if not ticker and (
        provider == "yahoo" or (category or "").strip().lower() == "index"
    ):
        ticker = symbol

    return legend_label(
        provider=provider,
        symbol=symbol,
        category=category,
        ticker=ticker,
        name=name,
    )
