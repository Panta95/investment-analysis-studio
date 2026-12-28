"""La quotazione di uno strumento con sopra i propri acquisti.

Un elenco di operazioni non dice se hai comprato bene, e una linea di prezzo
nemmeno: lo dice la sovrapposizione delle due, piu' la linea a gradini del prezzo
medio di carico. Dove la quotazione sta sopra quella linea la posizione e' in
guadagno, dove sta sotto e' in perdita, e non c'e' un conto da fare per saperlo.

Due avvertenze che questo modulo prende sul serio.

La prima e' lo split. I prezzi in cache sono gia' rettificati su tutta la serie
(dopo un 4:1 la quotazione di tre anni fa risulta divisa per quattro), mentre le
operazioni conservano il prezzo davvero pagato all'epoca. Marcare gli acquisti al
prezzo grezzo staccherebbe i pallini dalla linea di un fattore quattro: si riusa
quindi split_adjusted(), che riporta quantita' e prezzi alle quote di oggi.

La seconda e' la valuta. Qui si lavora *tutto* nella valuta della scheda, e il
prezzo medio di carico viene ricalcolato in quello spazio invece di riusare il
cost_basis di replay(), che e' in euro. Non e' una duplicazione per pigrizia: il
carico in euro incorpora il cambio del giorno dell'acquisto e le commissioni, e
diviso per le quote non da' un prezzo confrontabile con la serie storica in
dollari. Sono due grandezze diverse, e mescolarle darebbe una linea che non
significa niente.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.db.instrument_cards import get_instrument_card
from app.db.portfolios import list_portfolios, require_portfolio
from app.db.transactions import list_transactions, list_transactions_for_card
from app.schemas.trade_timing import (
    AvgCostPoint,
    DividendMarker,
    PricePoint,
    SplitMarker,
    TradeMarker,
    TradeTimingResponse,
    TradeTimingSummary,
)
from app.services.errors import NotFoundError
from app.services.fx import BASE_CURRENCY, get_rate_series, normalize_currency
from app.services.portfolios import price_factor, resolve_price_series
from app.services.position_replay import split_adjusted
from app.services.return_series import ALL_HISTORY_START

#: Operazioni che portano quantita' e prezzo, e che quindi finiscono sul grafico
#: come pallini. Le stesse che split_adjusted() rettifica.
_MARKER_TYPES = {"buy", "sell", "redemption", "transfer_in"}
#: Operazioni che aumentano il posseduto: muovono il prezzo medio di carico.
_ENTRY_TYPES = {"buy", "transfer_in"}

#: Quanta storia mostrare prima del primo acquisto, quando l'utente non chiede un
#: periodo: senza un po' di respiro a sinistra il primo pallino nasce appiccicato
#: all'asse e non si capisce a che prezzo si stava comprando.
_LEAD_IN_DAYS = 30

#: Quanta storia mostrare per una scheda su cui non si e' mai operato, quando
#: l'utente non chiede un periodo. "Max" non passa di qui: chiede all_history,
#: che parte dal primo prezzo in cache (prima "Max" era questa finestra, e
#: risultava piu' corto di "5A").
_DEFAULT_SPAN_DAYS = 365 * 3

_EPSILON = 1e-9


class TradeTimingService:
    def build(
        self,
        user_id: str,
        card_id: str,
        portfolio_id: str | None = None,
        start: date | None = None,
        end: date | None = None,
        in_eur: bool = False,
        all_history: bool = False,
    ) -> TradeTimingResponse:
        card = get_instrument_card(card_id)
        if card is None:
            raise NotFoundError("Scheda non trovata.")

        native = normalize_currency(card.get("currency")) or BASE_CURRENCY
        # Per una scheda gia' in euro la vista in euro e' la stessa cosa: si ignora.
        show_eur = in_eur and native != BASE_CURRENCY

        transactions, portfolio_names = self._load_transactions(
            user_id, card_id, portfolio_id
        )
        # Ordinate e in quote di oggi: da qui in giu' nessuno pensa piu' agli split.
        ordered = split_adjusted(
            sorted(
                transactions,
                key=lambda row: (
                    str(row.get("trade_date")),
                    str(row.get("created_at") or ""),
                ),
            )
        )

        window_start, window_end = self._window(
            ordered, ALL_HISTORY_START if all_history else start, end
        )
        series = resolve_price_series(
            {**card, "card_id": card_id}, window_start, window_end
        )

        warnings: list[str] = []
        if show_eur:
            series, ordered, missing = self._to_eur(
                series, ordered, native, window_start, window_end
            )
            if missing:
                warnings.append(
                    diagnostic_warning(
                        "trade_timing.prima_del_primo_cambio_disponibile.61485c",
                        "Prima del primo cambio disponibile la curva in euro non parte: "
                        "quei giorni restano fuori dal grafico.",
                        entity_type="card",
                        entity_id=card_id,
                        card_id=card_id,
                    )
                )

        prices = [
            PricePoint(date=day.isoformat(), price=value)
            for day, value in sorted(series.items())
        ]

        # Il carico si costruisce su *tutte* le operazioni, anche quelle prima della
        # finestra: chi guarda l'ultimo anno di un titolo comprato cinque anni fa
        # deve comunque vedere il carico che si porta dietro.
        steps, final = self._average_cost_steps(ordered)
        factor = price_factor(card.get("instrument_type"))
        last_price = prices[-1].price if prices else None

        if not prices:
            warnings.append(
                diagnostic_warning(
                    "trade_timing.nessuna_quotazione_in_cache_per.dce906",
                    "Nessuna quotazione in cache per questa scheda: aggiorna i prezzi.",
                    entity_type="card",
                    entity_id=card_id,
                    card_id=card_id,
                )
            )

        return TradeTimingResponse(
            card_id=card_id,
            card_name=card.get("name"),
            currency=BASE_CURRENCY if show_eur else native,
            native_currency=native,
            instrument_type=card.get("instrument_type"),
            portfolio_id=portfolio_id,
            last_price=last_price,
            last_date=prices[-1].date if prices else None,
            prices=prices,
            avg_cost=self._avg_cost_series(prices, steps),
            trades=self._trades(
                ordered, window_start, window_end, portfolio_names, factor, last_price
            ),
            dividends=self._dividends(ordered, window_start, window_end),
            splits=self._splits(ordered, window_start, window_end),
            summary=self._summary(ordered, series, final, factor, last_price),
            first_trade_date=min(
                (
                    str(row["trade_date"])
                    for row in ordered
                    if row.get("type") in _MARKER_TYPES and row.get("trade_date")
                ),
                default=None,
            ),
            warnings=warnings,
        )

    def _to_eur(
        self,
        series: dict[date, float],
        transactions: list[dict[str, Any]],
        currency: str,
        window_start: date,
        window_end: date,
    ) -> tuple[dict[date, float], list[dict[str, Any]], bool]:
        """Lo stesso grafico, ma in euro. La distanza fra le due viste e' il cambio.

        Le due conversioni sono deliberatamente diverse, e non e' una svista. La serie
        storica si converte al cambio *del giorno*, perche' e' quanto varrebbe oggi in
        euro quella quotazione. Un acquisto invece si converte al cambio che hai
        davvero pagato -- quello registrato sull'operazione, lo stesso che usa replay()
        per il costo di carico -- e non al cambio ricostruito a posteriori: il pallino
        deve stare dove ti e' costato, non dove sarebbe costato.

        I giorni senza un cambio noto restano fuori: prima del primo tasso disponibile
        la curva in euro non parte, e non si assume 1:1 (la regola e' in fx.py).
        """
        rates = get_rate_series(currency, window_start, window_end)
        converted = {
            day: price * rates[day] for day, price in series.items() if day in rates
        }
        missing = len(converted) < len(series)

        rows: list[dict[str, Any]] = []
        for row in transactions:
            row = dict(row)
            fx_rate = float(row.get("fx_rate") or 1)
            if row.get("price") is not None:
                row["price"] = float(row["price"]) * fx_rate
            # Il lordo del dividendo in euro l'app ce l'ha gia' calcolato.
            if row.get("amount") is not None:
                row["amount"] = float(row.get("amount_eur") or 0)
            rows.append(row)

        return converted, rows, missing

    def _load_transactions(
        self,
        user_id: str,
        card_id: str,
        portfolio_id: str | None,
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        if portfolio_id is None:
            rows = list_transactions_for_card(card_id, user_id)
            names = {
                str(portfolio["id"]): str(portfolio.get("name") or "")
                for portfolio in list_portfolios(user_id)
            }
            return rows, names

        portfolio = require_portfolio(portfolio_id, user_id=user_id)
        rows = [
            row
            for row in list_transactions(portfolio_id)
            if str(row.get("card_id")) == card_id
        ]
        return rows, {portfolio_id: str(portfolio.get("name") or "")}

    def _window(
        self,
        transactions: list[dict[str, Any]],
        start: date | None,
        end: date | None,
    ) -> tuple[date, date]:
        window_end = end or date.today()
        if start is not None:
            return start, window_end

        trade_dates = [
            date.fromisoformat(str(row["trade_date"]))
            for row in transactions
            if row.get("trade_date")
        ]
        if trade_dates:
            return min(trade_dates) - timedelta(days=_LEAD_IN_DAYS), window_end
        return window_end - timedelta(days=_DEFAULT_SPAN_DAYS), window_end

    def _average_cost_steps(
        self,
        transactions: list[dict[str, Any]],
    ) -> tuple[list[tuple[date, float | None]], dict[str, float]]:
        """Il prezzo medio di carico dopo ogni operazione, in valuta della scheda.

        Una vendita non sposta la media: toglie quote al carico corrente, esattamente
        come fa replay() in euro. Le commissioni restano fuori, perche' questa e' una
        linea di *prezzo* e va confrontata con una serie di prezzi.
        """
        quantity = 0.0
        cost = 0.0
        steps: list[tuple[date, float | None]] = []
        for row in transactions:
            transaction_type = str(row.get("type"))
            if transaction_type not in _MARKER_TYPES:
                continue
            trade_date = date.fromisoformat(str(row["trade_date"]))
            size = float(row.get("quantity") or 0)
            price = float(row.get("price") or 0)

            if transaction_type in _ENTRY_TYPES:
                cost += size * price
                quantity += size
            else:
                average = cost / quantity if quantity > _EPSILON else 0.0
                sold = min(size, quantity)
                cost -= sold * average
                quantity -= sold
                if quantity <= _EPSILON:
                    quantity = 0.0
                    cost = 0.0

            steps.append((trade_date, cost / quantity if quantity > _EPSILON else None))

        return steps, {"quantity": quantity, "cost": cost}

    def _avg_cost_series(
        self,
        prices: list[PricePoint],
        steps: list[tuple[date, float | None]],
    ) -> list[AvgCostPoint]:
        """Il carico e' costante fra un'operazione e l'altra: da qui i gradini."""
        if not steps:
            return []
        points: list[AvgCostPoint] = []
        index = 0
        current: float | None = None
        for point in prices:
            day = date.fromisoformat(point.date)
            while index < len(steps) and steps[index][0] <= day:
                current = steps[index][1]
                index += 1
            points.append(AvgCostPoint(date=point.date, price=current))
        return points

    def _trades(
        self,
        transactions: list[dict[str, Any]],
        window_start: date,
        window_end: date,
        portfolio_names: dict[str, str],
        factor: float,
        last_price: float | None,
    ) -> list[TradeMarker]:
        markers: list[TradeMarker] = []
        for row in transactions:
            transaction_type = str(row.get("type"))
            if transaction_type not in _MARKER_TYPES:
                continue
            trade_date = date.fromisoformat(str(row["trade_date"]))
            if not window_start <= trade_date <= window_end:
                continue

            quantity = float(row.get("quantity") or 0)
            price = float(row.get("price") or 0)
            lot_return: float | None = None
            if (
                last_price is not None
                and price > 0
                and transaction_type in _ENTRY_TYPES
            ):
                lot_return = round((last_price / price - 1) * 100, 2)

            portfolio_id = str(row["portfolio_id"])
            markers.append(
                TradeMarker(
                    id=str(row["id"]),
                    portfolio_id=portfolio_id,
                    portfolio_name=portfolio_names.get(portfolio_id) or None,
                    date=trade_date.isoformat(),
                    type=transaction_type,
                    quantity=quantity,
                    price=price,
                    amount=round(quantity * price * factor, 2),
                    lot_return_pct=lot_return,
                )
            )
        return markers

    def _dividends(
        self,
        transactions: list[dict[str, Any]],
        window_start: date,
        window_end: date,
    ) -> list[DividendMarker]:
        markers: list[DividendMarker] = []
        for row in transactions:
            if str(row.get("type")) != "dividend":
                continue
            trade_date = date.fromisoformat(str(row["trade_date"]))
            if not window_start <= trade_date <= window_end:
                continue
            amount = row.get("amount")
            markers.append(
                DividendMarker(
                    date=trade_date.isoformat(),
                    amount=float(amount) if amount is not None else None,
                    amount_eur=float(row.get("amount_eur") or 0),
                )
            )
        return markers

    def _splits(
        self,
        transactions: list[dict[str, Any]],
        window_start: date,
        window_end: date,
    ) -> list[SplitMarker]:
        markers: list[SplitMarker] = []
        for row in transactions:
            if str(row.get("type")) != "split":
                continue
            trade_date = date.fromisoformat(str(row["trade_date"]))
            if not window_start <= trade_date <= window_end:
                continue
            ratio = float(row.get("split_ratio") or 0)
            if ratio > 0:
                markers.append(SplitMarker(date=trade_date.isoformat(), ratio=ratio))
        return markers

    def _summary(
        self,
        transactions: list[dict[str, Any]],
        series: dict[date, float],
        final: dict[str, float],
        factor: float,
        last_price: float | None,
    ) -> TradeTimingSummary:
        quantity = final["quantity"]
        cost = final["cost"]
        average = cost / quantity if quantity > _EPSILON else None
        market_value = (
            quantity * last_price * factor
            if last_price is not None and quantity
            else None
        )
        invested = cost * factor if quantity > _EPSILON else None

        unrealized: float | None = None
        if market_value is not None and invested:
            unrealized = round((market_value / invested - 1) * 100, 2)

        period_average, edge = self._timing_edge(transactions, series)

        return TradeTimingSummary(
            quantity=round(quantity, 6),
            avg_cost=round(average, 6) if average is not None else None,
            invested=round(invested, 2) if invested is not None else None,
            market_value=round(market_value, 2) if market_value is not None else None,
            unrealized_pct=unrealized,
            period_avg_price=period_average,
            timing_edge_pct=edge,
        )

    def _timing_edge(
        self,
        transactions: list[dict[str, Any]],
        series: dict[date, float],
    ) -> tuple[float | None, float | None]:
        """Il proprio prezzo medio contro il prezzo medio del periodo.

        Il termine di paragone e' chi avesse comprato senza guardare la quotazione,
        a intervalli regolari, nella stessa finestra in cui hai comprato tu: la sua
        media tende alla media semplice delle quotazioni. Se la tua e' piu' bassa,
        i tuoi ingressi sono caduti meglio del caso.

        Con un acquisto solo la domanda non ha senso -- non c'e' nessuna media da
        confrontare, e la finestra sarebbe un punto -- e la risposta e' None.
        """
        entries = [
            row
            for row in transactions
            if str(row.get("type")) in _ENTRY_TYPES
            and float(row.get("quantity") or 0) > 0
        ]
        if len(entries) < 2:
            return None, None

        days = [date.fromisoformat(str(row["trade_date"])) for row in entries]
        first, last = min(days), max(days)
        window = [price for day, price in series.items() if first <= day <= last]
        if len(window) < 2:
            return None, None

        period_average = sum(window) / len(window)
        quantity = sum(float(row["quantity"]) for row in entries)
        spent = sum(float(row["quantity"]) * float(row["price"]) for row in entries)
        if quantity <= _EPSILON or period_average <= 0:
            return None, None

        own_average = spent / quantity
        edge = (period_average - own_average) / period_average * 100
        return round(period_average, 6), round(edge, 2)
