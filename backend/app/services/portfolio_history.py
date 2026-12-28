"""Valore di un portafoglio, e del patrimonio, giorno per giorno.

Il valore di oggi lo sa gia' calcolare RealPortfolioService.performance(): qui
si fa la stessa cosa a ogni data, incrociando le quantita' rigiocate dalle
operazioni con i prezzi e i cambi in cache.

Regola condivisa con _build_totals: se una posizione non e' valorizzabile viene
esclusa e lo si dice, mai stimata. E la serie non parte finche' ogni posizione
aperta non ha un prezzo: sommarne solo una parte disegnerebbe un gradino che
sembra una perdita.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.db.accounts import list_accounts, list_movements
from app.db.portfolios import list_portfolios, require_portfolio
from app.schemas.transactions import (
    PortfolioHistory,
    PortfolioHistoryEvent,
    PortfolioHistoryPoint,
)
from app.services.fx import get_rate_series, normalize_currency
from app.services.portfolio_benchmark import BenchmarkCurves
from app.services.portfolio_contribution import ContributionCurves
from app.services.portfolio_series import (
    EPSILON,
    VOLATILITY_WINDOW_DAYS,
    ForwardFilledSeries,
    PortfolioHistoryError,
    annualized_twr,
    anomaly_warnings,
    cumulative,
    list_transactions,
    period_volatility,
    position_label,
    rolling_volatility,
    twr_and_drawdown,
)
from app.services.portfolios import (
    maturity_terms,
    price_factor,
    resolve_latest_price,
    resolve_price_series,
)
from app.services.position_replay import (
    CASH_FLOW_TYPES,
    DIVIDEND_TYPES,
    ReplayStep,
    replay,
)

# Da quanti giorni senza prezzi la curva sta "tenendo fermo" un titolo invece di
# seguirlo. Sotto questa soglia e' un ponte o una borsa chiusa; sopra, e' sospetto.
_PRICE_LAG_DAYS = 10


@dataclass
class _Curve:
    """Valori per data, gia' in euro."""

    values: dict[date, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    #: False se una posizione e' stata esclusa (niente prezzo o cambio): il
    #: valore della curva e' parziale e un "guadagno" calcolato sopra mentirebbe.
    complete: bool = True
    #: Nei giorni con operazioni: quanto varrebbero ai prezzi del giorno le
    #: posizioni del giorno prima. Separa il mercato dall'operazione (vedi
    #: twr_and_drawdown).
    held: dict[date, float] = field(default_factory=dict)
    #: I giorni della curva che contengono operazioni (dal giorno precedente
    #: della curva escluso), con o senza 'held'.
    traded: set[date] = field(default_factory=set)

    @property
    def start(self) -> date | None:
        return min(self.values) if self.values else None


@dataclass
class _Positions:
    """Le posizioni del portafoglio, valorizzabili a una data qualsiasi."""

    start: date
    states: dict[str, dict[str, Any]] = field(default_factory=dict)
    prices: dict[str, ForwardFilledSeries] = field(default_factory=dict)
    rates: dict[str, dict[date, float]] = field(default_factory=dict)
    quantities: dict[str, list[tuple[date, float]]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    #: Vedi _Curve.complete: diventa False quando una posizione viene esclusa.
    complete: bool = True
    past: _Positions | None = None
    cutoff: date | None = None
    past_keys: dict[str, list[str]] = field(default_factory=dict)
    current_prices: dict[str, ForwardFilledSeries] = field(default_factory=dict)

    def value(
        self, card_id: str, day: date, held_on: date | None = None
    ) -> float | None:
        """Controvalore in euro a fine giornata. None se manca il prezzo o il
        cambio: mai una stima, come ovunque nella app.

        Una posizione chiusa vale zero, e vale zero *senza bisogno di un prezzo*:
        cercarne uno escluderebbe dall'andamento un titolo venduto e poi delistato.

        Con 'held_on' la quantita' e' quella di quel giorno, il prezzo quello di
        'day'. Attraverso una sostituzione di listing le due posizioni non si
        corrispondono, e il valore non si dice.
        """
        if self.past is not None and self.cutoff is not None and day < self.cutoff:
            keys = self.past_keys.get(card_id, [card_id])
            values = [
                self.past.value(key, day, held_on)
                for key in keys
                if key in self.past.states
            ]
            return None if any(v is None for v in values) else sum(values)
        if held_on is not None and self.cutoff is not None and held_on < self.cutoff:
            return None
        state = self.states[card_id]
        quantity = _quantity_at(self.quantities.get(card_id, []), held_on or day)
        if abs(quantity) <= EPSILON:
            return 0.0
        price = _price_at(
            self.current_prices.get(card_id, self.prices[card_id]), state, day
        )
        rate = self.rates[normalize_currency(state.get("currency")) or "EUR"].get(day)
        if price is None or rate is None:
            return None
        return quantity * price * price_factor(state.get("instrument_type")) * rate


#: Positions not computed by the caller: distinct from None, "nothing to value".
_UNSET = object()


class PortfolioHistoryService(BenchmarkCurves, ContributionCurves):
    def regression_series(
        self,
        user_id: str,
        portfolio_id: str,
        start: date | None,
        end: date,
    ) -> tuple[str, dict[date, float], set[date], list[str]]:
        """TWR and dates unsuitable for inference, using the accounting engine.

        The UI history may carry prices forward; inference must additionally
        reject intervals containing unpriced capital or quotes over seven days old.
        No partial portfolio is admitted. Ownership is checked by build().
        """
        transactions = list_transactions(portfolio_id)
        positions = self._positions(transactions, start, end)
        # The curve is valued from the same positions; their rates are
        # replaced below only after build() has used them.
        history = self.build(user_id, portfolio_id, start, end, positions=positions)
        if positions is not None and not positions.complete:
            raise PortfolioHistoryError(
                "Storico parziale: aggiorna prezzi e cambi di tutte le posizioni prima della regressione."
            )
        series = {
            date.fromisoformat(p.date): p.twr_index
            for p in history.points
            if p.twr_index is not None
        }
        first = min(series) if series else end
        if positions is not None:
            cursor = positions
            while cursor is not None:
                for currency in cursor.rates:
                    cursor.rates[currency] = get_rate_series(
                        currency, first, end, max_age_days=7
                    )
                cursor = cursor.past
        invalid: set[date] = set()
        from app.services.listing_history import actual_positions_on

        for offset in range((end - first).days + 1):
            day = first + timedelta(days=offset)
            if positions is None:
                invalid.add(day)
                continue
            total = 0.0
            observed = actual_positions_on(positions, day)
            for card_id in observed.states:
                value = observed.value(card_id, day)
                if value is None:
                    invalid.add(day)
                    continue
                total += value
                if not _is_still_held(observed.quantities.get(card_id, []), day):
                    continue
                prices = observed.current_prices.get(card_id, observed.prices[card_id])
                index = bisect_right(prices.days, day)
                if index == 0 or (day - prices.days[index - 1]).days > 7:
                    invalid.add(day)
            if total <= EPSILON:
                invalid.add(day)
        return history.name, series, invalid, history.warnings

    def build(
        self,
        user_id: str,
        portfolio_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        benchmark_card_id: str | None = None,
        benchmark_portfolio_id: str | None = None,
        *,
        positions: _Positions | None | object = _UNSET,
    ) -> PortfolioHistory:
        portfolio = require_portfolio(portfolio_id, user_id=user_id)
        if str(portfolio.get("kind")) != "real":
            raise PortfolioHistoryError(
                "L'andamento nel tempo e' disponibile solo per i portafogli reali."
            )

        transactions = list_transactions(portfolio_id)
        end = end_date or date.today()
        curve = self._portfolio_curve(
            transactions, start_date, end, positions=positions
        )
        warnings = list(curve.warnings)
        points = self._points(
            curve, transactions, end, performance_curve=curve, warnings=warnings
        )

        benchmark = self._benchmark(
            user_id,
            points,
            warnings,
            benchmark_card_id=benchmark_card_id,
            benchmark_portfolio_id=benchmark_portfolio_id,
            context_portfolio_id=portfolio_id,
        )

        return PortfolioHistory(
            portfolio_id=str(portfolio["id"]),
            name=str(portfolio["name"]),
            points=points,
            events=_capital_events(transactions, points),
            start_date=points[0].date if points else None,
            end_date=points[-1].date if points else None,
            twr_pct=round(points[-1].twr_index - 100, 2) if points else None,
            twr_annualized_pct=annualized_twr(points),
            max_drawdown_pct=(
                round(
                    min(p.drawdown_pct for p in points if p.drawdown_pct is not None), 2
                )
                if points
                else None
            ),
            volatility_pct=period_volatility(points),
            volatility_window_days=VOLATILITY_WINDOW_DAYS,
            benchmark=benchmark,
            value_complete=curve.complete,
            warnings=warnings,
        )

    def build_wealth(
        self,
        user_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        portfolio_ids: list[str] | None = None,
        account_ids: list[str] | None = None,
        benchmark_card_id: str | None = None,
        benchmark_portfolio_id: str | None = None,
        include_accounts: bool = True,
    ) -> PortfolioHistory:
        """Curva del patrimonio nel tempo. Con portfolio_ids/account_ids None
        aggrega tutti i reali e tutti i conti; passando un sottoinsieme (un
        gruppo) restringe a quei portafogli e a quei conti.
        Con include_accounts=False i saldi non vengono ricostruiti: valore
        e capitale investito si riferiscono entrambi ai soli strumenti.

        Il TWR che accompagna la curva e' quello della sola componente
        investita: la somma dei portafogli, senza i conti. E' il TWR del
        "portafoglio unione" -- stessa formula del singolo, con le operazioni
        di tutti i membri come flussi esterni -- ed e' cio' che rende sensato
        un benchmark anche qui: sul totale un bonifico sembrerebbe un
        rendimento, sull'investito un acquisto e' solo denaro che si sposta
        dalla liquidita' agli strumenti, e l'indice non si muove."""
        end = end_date or date.today()
        warnings: list[str] = []
        curves: list[_Curve] = []
        transactions: list[dict[str, Any]] = []
        # Le stesse operazioni, ma sul giorno in cui la curva del loro
        # portafoglio le vede: e' su quei giorni che l'indice le deve contare.
        flows: list[dict[str, Any]] = []

        wanted = set(portfolio_ids) if portfolio_ids is not None else None
        value_complete = True
        for portfolio in list_portfolios(user_id, kind="real"):
            if wanted is not None and str(portfolio["id"]) not in wanted:
                continue
            rows = list_transactions(str(portfolio["id"]))
            if not rows:
                continue
            transactions.extend(rows)
            curve = self._portfolio_curve(rows, start_date, end)
            # Il flag va guardato anche se la curva e' vuota: un portafoglio
            # interamente non prezzabile sparisce dal valore ma le sue
            # transazioni restano nel capitale investito, e il "guadagno"
            # calcolato sopra sarebbe inventato.
            if not curve.complete:
                value_complete = False
            if curve.values:
                curves.append(curve)
                flows.extend(_on_curve_days(rows, curve))
            for warning in curve.warnings:
                if warning not in warnings:
                    warnings.append(warning)

        # I conti vanno ricostruiti almeno da quando esiste il primo portafoglio,
        # altrimenti la loro curva inizierebbe oggi e accorcerebbe il patrimonio.
        accounts_start = min(
            [curve.start for curve in curves if curve.start] or [start_date or end]
        )
        accounts_curve = (
            self._accounts_curve(user_id, accounts_start, end, account_ids)
            if include_accounts
            else _Curve()
        )
        warnings.extend(accounts_curve.warnings)

        merged = self._merge(curves, accounts_curve)
        # Il TWR non si misura sul patrimonio (la curva mescola investimenti e
        # liquidita', e un bonifico falserebbe rendimento e drawdown) ma sulla
        # sola componente investita: la fusione delle curve dei portafogli,
        # senza i conti. Con una curva parziale niente indice: un rendimento
        # misurato su un valore a cui manca un pezzo sarebbe inventato.
        invested = self._merge(curves, _Curve()) if value_complete else None
        if not value_complete and merged.values:
            warnings.append(
                diagnostic_warning(
                    "portfolio_history.rendimento_twr_non_calcolato_una.d00bfd",
                    "Rendimento TWR non calcolato: una posizione e' esclusa dalla "
                    "curva e l'indice misurato su un valore parziale sarebbe "
                    "inventato. Aggiorna prezzi o cambi delle schede segnalate.",
                )
            )
        points = self._points(
            merged,
            transactions,
            end,
            performance_curve=invested,
            flows=flows,
            warnings=warnings,
        )

        # Il calendario dei conti può aggiungere giorni senza una nuova
        # osservazione degli strumenti. Usarlo nelle statistiche del benchmark
        # o nella volatilità cambierebbe il risultato al cambio di prospettiva.
        performance_points = (
            self._points(
                invested, transactions, end, performance_curve=invested, flows=flows
            )
            if invested is not None
            else []
        )
        benchmark = self._benchmark(
            user_id,
            performance_points,
            warnings,
            benchmark_card_id=benchmark_card_id,
            benchmark_portfolio_id=benchmark_portfolio_id,
        )

        benchmark_indices = {
            point.date: point.benchmark_index for point in performance_points
        }
        for point in points:
            point.benchmark_index = benchmark_indices.get(point.date)

        last_index = points[-1].twr_index if points else None
        drawdowns = [p.drawdown_pct for p in points if p.drawdown_pct is not None]
        return PortfolioHistory(
            name="Patrimonio" if include_accounts else "Investimenti",
            points=points,
            start_date=points[0].date if points else None,
            end_date=points[-1].date if points else None,
            twr_pct=round(last_index - 100, 2) if last_index is not None else None,
            twr_annualized_pct=annualized_twr(points),
            max_drawdown_pct=round(min(drawdowns), 2) if drawdowns else None,
            volatility_pct=period_volatility(performance_points),
            volatility_window_days=VOLATILITY_WINDOW_DAYS,
            benchmark=benchmark,
            includes_accounts=bool(accounts_curve.values),
            value_complete=value_complete,
            warnings=[*warnings, *merged.warnings],
        )

    # ------------------------------------------------------------------
    # Portafogli

    def _portfolio_curve(
        self,
        transactions: list[dict[str, Any]],
        start_date: date | None,
        end_date: date,
        *,
        positions: _Positions | None | object = _UNSET,
    ) -> _Curve:
        """Total value per day. 'positions' reuses _positions() of the same inputs."""
        curve = _Curve()
        if positions is _UNSET:
            positions = self._positions(transactions, start_date, end_date)
        if positions is None:
            return curve

        curve.warnings.extend(positions.warnings)
        curve.complete = positions.complete
        if not positions.states:
            return curve

        trade_days = sorted(
            {
                date.fromisoformat(str(row["trade_date"]))
                for row in transactions
                if str(row["type"]) in CASH_FLOW_TYPES and row.get("card_id")
            }
        )
        last_skipped: date | None = None
        previous: date | None = None
        for day in _calendar(
            positions.prices, positions.quantities, positions.start, end_date
        ):
            total = 0.0
            complete = True
            for card_id in positions.states:
                value = positions.value(card_id, day)
                if value is None:
                    complete = False
                    break
                total += value
            if not complete:
                last_skipped = day
                continue
            curve.values[day] = round(total, 2)
            if previous is not None and bisect_right(
                trade_days, previous
            ) < bisect_right(trade_days, day):
                curve.traded.add(day)
                held = [
                    positions.value(card_id, day, held_on=previous)
                    for card_id in positions.states
                ]
                if all(value is not None for value in held):
                    curve.held[day] = round(sum(v for v in held if v is not None), 2)
            previous = day

        if last_skipped is not None and curve.values:
            curve.warnings.append(_late_start_warning(positions, last_skipped))
        return curve

    def _positions(
        self,
        transactions: list[dict[str, Any]],
        start_date: date | None,
        end_date: date,
    ) -> _Positions | None:
        """Prezzi, cambi e quantita' di ogni posizione, pronti per essere valorizzati
        a una data qualsiasi. None se non c'e' nulla da valorizzare.

        Sta qui e non dentro _portfolio_curve perche' serve a due cose: sommare le
        posizioni (la curva) e guardarle una per una (il contributo nel tempo).
        """
        if not transactions:
            return None

        result = replay(transactions)
        first_trade = min(step.trade_date for step in result.steps)
        start = max(first_trade, start_date) if start_date else first_trade
        if start > end_date:
            return None

        positions = _Positions(start=start, quantities=_quantity_steps(result.steps))
        for card_id, state in result.states.items():
            if not _is_ever_held(
                positions.quantities.get(card_id, []), start, end_date
            ):
                continue

            # Le serie partono dalla prima operazione, non da 'start': una
            # posizione comprata prima dell'inizio del grafico va valorizzata lo
            # stesso, e il suo prezzo va cercato da quando esiste.
            series = resolve_price_series(state, first_trade, end_date)
            if end_date >= date.today():
                # Oggi la curva vale quanto il portafoglio e Patrimonio: stesso
                # prezzo corrente, compresa la quotazione della seduta, e lo stesso
                # ultimo prezzo noto per un titolo che non quota dalla data
                # dell'acquisto.
                current = resolve_latest_price(state)
                if current is not None:
                    day = date.fromisoformat(str(current["trade_date"]))
                    if not series or day > max(series):
                        series[day] = float(current["price"])
            currency = normalize_currency(state.get("currency"))
            matured = maturity_terms(state)
            if not series and matured is None:
                positions.warnings.append(
                    diagnostic_warning(
                        "portfolio_history.nessun_prezzo_in_cache_nel.4dc382",
                        f"{position_label(state)}: nessun prezzo in cache nel periodo, la posizione e' "
                        "esclusa dall'andamento. Aggiorna i prezzi della scheda.",
                        card_id=card_id,
                        entity_type="card",
                        entity_id=card_id,
                    )
                )
                positions.complete = False
                continue

            if matured is not None and matured[1] is None and matured[0] <= end_date:
                # Scaduto e non piu' quotato, e non sappiamo a quanto e' stato rimborsato:
                # da quel giorno il portafoglio non ha piu' un valore che si possa dire.
                # Meglio fermare la curva che tirarla avanti su un numero inventato.
                positions.warnings.append(
                    diagnostic_warning(
                        "portfolio_history.scaduto_il_senza_un_prezzo.b0d40b",
                        f"{position_label(state)}: scaduto il {matured[0].isoformat()} senza un prezzo di "
                        "rimborso, e l'andamento si ferma li'. Scrivi il prezzo di rimborso sulla "
                        "scheda, oppure registra l'operazione di rimborso.",
                        card_id=card_id,
                        entity_type="card",
                        entity_id=card_id,
                        last_date=matured[0].isoformat(),
                    )
                )
            elif series and _is_still_held(
                positions.quantities.get(card_id, []), end_date
            ):
                # I prezzi finiscono prima della fine del grafico: da li' in poi la curva
                # tiene il titolo fermo all'ultimo prezzo noto. Lo faceva gia', ma in
                # silenzio -- ed e' esattamente come si nasconde un titolo delistato.
                last_priced = max(series)
                lag = (end_date - last_priced).days
                if lag > _PRICE_LAG_DAYS:
                    positions.warnings.append(
                        diagnostic_warning(
                            "portfolio_history.i_prezzi_finiscono_il_giorni.99cfba",
                            f"{position_label(state)}: i prezzi finiscono il {last_priced.isoformat()}, "
                            f"{lag} giorni prima della fine. Da li' in poi la curva lo tiene fermo "
                            "a quel valore: se non quota piu', registra l'operazione di rimborso.",
                            card_id=card_id,
                            entity_type="card",
                            entity_id=card_id,
                            last_date=last_priced.isoformat(),
                            age_days=lag,
                        )
                    )

            key = currency or "EUR"
            if key not in positions.rates:
                positions.rates[key] = get_rate_series(currency, first_trade, end_date)
            if not positions.rates[key]:
                positions.warnings.append(
                    diagnostic_warning(
                        "portfolio_history.nessun_tasso_di_cambio_eur.023448",
                        f"{position_label(state)}: nessun tasso di cambio {currency}/EUR in cache, la "
                        "posizione e' esclusa dall'andamento. Aggiorna i cambi.",
                        card_id=card_id,
                        entity_type="card",
                        entity_id=card_id,
                        currency=currency,
                    )
                )
                positions.complete = False
                continue

            positions.states[card_id] = state
            positions.prices[card_id] = ForwardFilledSeries(series)

        from app.services.listing_history import preserve_positions

        return preserve_positions(self, positions, transactions, start_date, end_date)

    # ------------------------------------------------------------------
    # Conti

    def _accounts_curve(
        self,
        user_id: str,
        start_date: date,
        end_date: date,
        account_ids: list[str] | None = None,
    ) -> _Curve:
        """Saldo dei conti all'indietro: saldo(d) = saldo di oggi meno i
        movimenti successivi a d.

        E' esatto finche' i movimenti registrati sono completi. Prima del primo
        movimento la ricostruzione resta piatta, perche' non c'e' nulla da cui
        dedurre com'era il saldo. Con account_ids restringe ai soli conti
        indicati (la liquidita' di un gruppo).
        """
        curve = _Curve()
        accounts = list_accounts(user_id)
        if account_ids is not None:
            wanted = set(account_ids)
            accounts = [a for a in accounts if str(a["id"]) in wanted]
        if not accounts:
            return curve

        start = min(start_date, end_date)
        for account in accounts:
            account_id = str(account["id"])
            movements, _ = list_movements(account_id, limit=100_000)
            currency = normalize_currency(account.get("currency"))
            rates = get_rate_series(currency, start, end_date)
            if not rates:
                curve.warnings.append(
                    diagnostic_warning(
                        "portfolio_history.conto_nessun_tasso_eur_in.21bac8",
                        f"Conto {account['name']}: nessun tasso {currency}/EUR in cache, "
                        "escluso dall'andamento del patrimonio.",
                    )
                )
                continue

            by_day: dict[date, float] = {}
            after: dict[date, float] = {}
            for movement in movements:
                day = date.fromisoformat(str(movement["movement_date"]))
                after[day] = after.get(day, 0.0) + float(movement["amount"])

            # saldo(d) = saldo di oggi meno TUTTI i movimenti successivi a d.
            #
            # 'balance' e' il saldo di oggi, ma la curva puo' finire prima: i
            # movimenti fra la fine della curva e oggi vanno tolti lo stesso.
            # Scorrendo i giorni all'indietro e consumando i movimenti man mano
            # che restano indietro, la regola vale sia per l'ultimo giorno della
            # curva sia per tutti gli altri. Prima invece il primo giorno partiva
            # dal saldo di oggi cosi' com'era, e una curva che finiva nel passato
            # riportava una liquidita' sbagliata di tutti i movimenti nel mezzo.
            movement_days = sorted(after, reverse=True)
            running = float(account["balance"])
            consumed = 0
            for day in sorted(rates, reverse=True):
                while consumed < len(movement_days) and movement_days[consumed] > day:
                    running -= after[movement_days[consumed]]
                    consumed += 1
                by_day[day] = running

            for day, native in by_day.items():
                curve.values[day] = curve.values.get(day, 0.0) + native * rates[day]

        if curve.values:
            curve.warnings.append(
                diagnostic_warning(
                    "portfolio_history.il_saldo_storico_dei_conti.b11d45",
                    "Il saldo storico dei conti e' ricostruito dai movimenti registrati: "
                    "e' corretto solo se non ne mancano.",
                )
            )
        return curve

    # ------------------------------------------------------------------

    def _merge(self, curves: list[_Curve], accounts: _Curve) -> _Curve:
        """Somma le curve, riportando in avanti l'ultimo valore noto di ciascuna.

        Il patrimonio inizia quando l'ultima delle curve inizia: prima di allora
        una componente sarebbe silenziosamente contata zero.
        """
        merged = _Curve()
        parts = [curve for curve in [*curves, accounts] if curve.values]
        if not parts:
            return merged

        start = max(curve.start for curve in parts if curve.start)
        days = sorted({day for curve in parts for day in curve.values if day >= start})
        series = [ForwardFilledSeries(curve.values) for curve in parts]

        for day in days:
            values = [part.at(day) for part in series]
            if any(value is None for value in values):
                continue
            merged.values[day] = round(
                sum(value for value in values if value is not None), 2
            )
            if any(day in part.held for part in parts):
                # Chi non ha operato quel giorno ha le posizioni di ieri: il suo
                # valore va com'e'. Chi ha operato ma non ha 'held' (un listing
                # sostituito) lascia l'indice alla formula senza rivalutazione.
                if all(day in part.held or day not in part.traded for part in parts):
                    merged.held[day] = round(
                        sum(
                            part.held.get(day, value)
                            for part, value in zip(parts, values)
                            if value is not None
                        ),
                        2,
                    )
        return merged

    def _points(
        self,
        curve: _Curve,
        transactions: list[dict[str, Any]],
        end_date: date,
        performance_curve: _Curve | None = None,
        *,
        flows: list[dict[str, Any]] | None = None,
        warnings: list[str] | None = None,
    ) -> list[PortfolioHistoryPoint]:
        """I punti della curva, con l'indice TWR misurato su 'performance_curve'.

        Per un portafoglio le due curve coincidono. Per il patrimonio no: i
        punti stanno sul totale (investimenti + conti), l'indice sulla sola
        componente investita. Il calendario dei punti puo' essere piu' fitto
        (i giorni dei conti): fra due giorni della curva di performance il suo
        valore e' fermo per costruzione, quindi riportare avanti indice e
        drawdown e' esatto, non una stima. None = nessun indice.

        'flows' sono le operazioni come le vede l'indice, se diverse da
        quelle della curva dell'investito (vedi _on_curve_days). In
        'warnings' finiscono i giorni di rendimento anomalo.
        """
        invested = cumulative(transactions, CASH_FLOW_TYPES, sign=-1.0)
        dividends = cumulative(transactions, DIVIDEND_TYPES, sign=1.0)
        days = [day for day in sorted(curve.values) if day <= end_date]

        twr: dict[date, tuple[float, float]] = {}
        if performance_curve is not None and performance_curve.values:
            performance_days = [
                day for day in sorted(performance_curve.values) if day <= end_date
            ]
            anomalies: list[tuple[date, float]] = []
            twr = twr_and_drawdown(
                performance_days,
                performance_curve.values,
                transactions if flows is None else flows,
                anomalies,
                held=performance_curve.held,
            )
            if warnings is not None:
                for warning in anomaly_warnings(anomalies):
                    if warning not in warnings:
                        warnings.append(warning)
        index_series = ForwardFilledSeries({day: pair[0] for day, pair in twr.items()})
        drawdown_series = ForwardFilledSeries(
            {day: pair[1] for day, pair in twr.items()}
        )
        # La volatilita' resta sui giorni in cui e' calcolata davvero: riportarla
        # avanti mostrerebbe una finestra vecchia come se fosse di oggi.
        volatility = (
            rolling_volatility({day: twr[day][0] for day in twr}) if twr else {}
        )

        points: list[PortfolioHistoryPoint] = []
        for day in days:
            points.append(
                PortfolioHistoryPoint(
                    date=day.isoformat(),
                    value_eur=curve.values[day],
                    net_invested_eur=round(invested.at(day) or 0.0, 2),
                    dividends_eur=round(dividends.at(day) or 0.0, 2),
                    twr_index=index_series.at(day),
                    drawdown_pct=drawdown_series.at(day),
                    rolling_volatility_pct=volatility.get(day),
                )
            )
        return points

    # ------------------------------------------------------------------
    # Contributo nel tempo

    # ------------------------------------------------------------------
    # Benchmark


def _on_curve_days(
    transactions: list[dict[str, Any]], curve: _Curve
) -> list[dict[str, Any]]:
    """Le operazioni spostate sul primo giorno in cui la curva le contiene.

    Serve al patrimonio, che somma curve con calendari diversi. Se il giorno di
    un acquisto manca dalla curva del suo portafoglio (una posizione senza
    prezzo), il patrimonio riporta avanti il valore di prima: il flusso va
    contato il giorno in cui quel portafoglio torna ad avere un valore, che
    contiene l'acquisto, non prima. Le operazioni dopo la fine della curva
    restano fuori, come il valore che non si muove piu'.
    """
    days = sorted(curve.values)
    moved: list[dict[str, Any]] = []
    for row in transactions:
        trade_date = date.fromisoformat(str(row["trade_date"]))
        position = bisect_right(days, trade_date - timedelta(days=1))
        if position == len(days):
            continue
        moved.append({**row, "trade_date": days[position].isoformat()})
    return moved


def _capital_events(
    transactions: list[dict[str, Any]],
    points: list[PortfolioHistoryPoint],
) -> list[PortfolioHistoryEvent]:
    """Le operazioni che spostano capitale, per marcarle sulla curva dell'investito.

    Sono gli scalini della curva, spiegati: dove il capitale investito fa un salto,
    un pallino dice quanto grosso e' stato quel versamento. I dividendi restano
    fuori -- non li versi tu -- e gli split pure, che di capitale non ne muovono.
    """
    if not points:
        return []
    first, last = points[0].date, points[-1].date

    events: list[PortfolioHistoryEvent] = []
    for row in transactions:
        if str(row.get("type")) not in CASH_FLOW_TYPES:
            continue
        trade_date = str(row["trade_date"])
        if not first <= trade_date <= last:
            continue
        events.append(
            PortfolioHistoryEvent(
                date=trade_date,
                type=str(row["type"]),
                amount_eur=abs(float(row.get("amount_eur") or 0)),
                card_name=row.get("card_name"),
            )
        )
    return events


def _quantity_steps(steps: list[ReplayStep]) -> dict[str, list[tuple[date, float]]]:
    grouped: dict[str, list[tuple[date, float]]] = {}
    for step in steps:
        grouped.setdefault(step.card_id, []).append((step.trade_date, step.quantity))
    return grouped


def _quantity_at(steps: list[tuple[date, float]], day: date) -> float:
    """Quantita' posseduta a fine giornata: una funzione a gradini."""
    quantity = 0.0
    for trade_date, value in steps:
        if trade_date > day:
            break
        quantity = value
    return quantity


def _is_still_held(steps: list[tuple[date, float]], day: date) -> bool:
    """La posizione e' ancora aperta a quel giorno? Un titolo venduto e poi delistato
    non e' un problema di nessuno: i suoi prezzi possono finire quando vogliono."""
    return abs(_quantity_at(steps, day)) > EPSILON


def _is_ever_held(steps: list[tuple[date, float]], start: date, end: date) -> bool:
    if not steps:
        return False
    if abs(_quantity_at(steps, start)) > EPSILON:
        return True
    return any(
        start <= trade_date <= end and abs(value) > EPSILON
        for trade_date, value in steps
    )


def _price_at(
    series: ForwardFilledSeries, state: dict[str, Any], day: date
) -> float | None:
    """Il prezzo di un giorno. Dopo una scadenza vale il rimborso, non l'ultimo prezzo.

    E se il rimborso non lo sappiamo (un ETF a scadenza liquidato al NAV finale) il
    prezzo e' None: da quel giorno la posizione non e' valorizzabile, e la curva si ferma
    invece di proseguire su un valore che non esiste piu'.
    """
    matured = maturity_terms(state)
    if matured is not None and day >= matured[0]:
        return matured[1]
    return series.at(day)


def _calendar(
    prices: dict[str, ForwardFilledSeries],
    quantities: dict[str, list[tuple[date, float]]],
    start: date,
    end: date,
) -> list[date]:
    """Le date dei prezzi, piu' quelle delle operazioni perche' il gradino cada
    sulla trade_date, piu' l'ultimo giorno perche' l'ultimo punto valga come
    get_latest_price.
    """
    days = {
        day for series in prices.values() for day in series.days if start <= day <= end
    }
    days.update(
        trade_date
        for steps in quantities.values()
        for trade_date, _ in steps
        if start <= trade_date <= end
    )
    days.add(end)
    return sorted(days)


def _late_start_warning(positions: _Positions, last_skipped: date) -> str:
    """Perche' la curva parte tardi, e per colpa di chi.

    L'avviso diceva soltanto che il valore sarebbe stato parziale, ed era vero
    ma inservibile: su un portafoglio di dieci titoli non c'era modo di sapere
    quale andasse sistemato, e sei anni di storia potevano sparire per il prezzo
    mancante di una posizione sola.

    Il colpevole si trova sull'*ultimo* giorno saltato: e' quello in cui la
    copertura era ancora incompleta, quindi chi manca li' e' chi ha tenuto ferma
    la partenza. Si rivaluta un giorno solo, e non si tocca l'uscita anticipata
    del ciclo che sta sopra -- quella gira su ogni giorno di ogni posizione.
    """
    blockers = [
        position_label(positions.states[card_id])
        for card_id in positions.states
        if positions.value(card_id, last_skipped) is None
    ]
    names = ", ".join(sorted(blockers))
    return diagnostic_warning(
        "portfolio_history.l_andamento_parte_dopo_il.403a42",
        f"L'andamento parte dopo il {last_skipped.isoformat()}: prima di allora manca "
        f"il prezzo (o il cambio) di {names}, e il valore sarebbe stato parziale. "
        "Aggiorna i prezzi di quella scheda, oppure registrane uno manuale alla data "
        "del primo acquisto: basta il primo punto, perche' da li' in poi la curva "
        "riporta in avanti l'ultimo prezzo noto.",
    )
