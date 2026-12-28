"""Contributo di ogni posizione al risultato del portafoglio, mese per mese."""

from __future__ import annotations

import itertools
from datetime import date, timedelta
from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.db.portfolios import require_portfolio
from app.schemas.transactions import (
    ContributionPeriod,
    PeriodPositionContribution,
    PortfolioContribution,
)
from app.services.portfolio_series import (
    PortfolioHistoryError,
    list_transactions,
    position_label,
)
from app.services.position_replay import (
    CASH_FLOW_TYPES,
    DIVIDEND_TYPES,
)


class ContributionCurves:
    """Contributo per posizione di PortfolioHistoryService."""

    def contribution(
        self,
        user_id: str,
        portfolio_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> PortfolioContribution:
        """Come si e' formato il risultato, mese per mese e posizione per posizione.

        Il risultato di una posizione fra due date e':

            (valore finale - valore iniziale) - denaro messo dentro + dividendi

        Cosi' comprare non e' guadagnare e vendere non e' perdere: si misura solo
        cio' che ha fatto il mercato. I mesi si sommano esattamente al risultato
        del periodo (la somma e' telescopica: il valore finale di un mese e'
        quello iniziale del mese dopo), e le posizioni si sommano esattamente al
        risultato del portafoglio. E' la stessa proprieta' additiva su cui si
        regge il pannello "Contributo al risultato", qui distesa nel tempo.
        """
        portfolio = require_portfolio(portfolio_id, user_id=user_id)
        if str(portfolio.get("kind")) != "real":
            raise PortfolioHistoryError(
                "Il contributo nel tempo e' disponibile solo per i portafogli reali."
            )

        transactions = list_transactions(portfolio_id)
        end = end_date or date.today()
        positions = self._positions(transactions, start_date, end)
        curve = self._portfolio_curve(
            transactions, start_date, end, positions=positions
        )

        result = PortfolioContribution(
            portfolio_id=str(portfolio["id"]),
            name=str(portfolio["name"]),
            warnings=list(curve.warnings),
            notes=[
                (
                    "Il risultato di un mese e' la variazione del controvalore meno il "
                    "denaro versato piu' i dividendi incassati: un acquisto non e' un "
                    "guadagno, una vendita non e' una perdita."
                ),
                (
                    "I mesi sommano esattamente al risultato del periodo, e le posizioni "
                    "al risultato del portafoglio. Le imposte non entrano nel conto: sono "
                    "gia' scalate dai dividendi."
                ),
            ],
        )
        if positions is None or not curve.values:
            return result

        days = sorted(curve.values)
        # Il primo periodo deve partire da un portafoglio *vuoto*, non dal
        # portafoglio gia' comprato: il giorno del primo acquisto il controvalore
        # c'e' gia', ma il denaro speso per averlo va sottratto, altrimenti il
        # costo di quel primo acquisto sparisce dal conto. Ancorando il giorno
        # prima, il valore iniziale e' zero (nessuna quantita' posseduta, e non
        # serve nemmeno un prezzo) e le operazioni del primo giorno rientrano nel
        # periodo. Senza questo, si perdevano le commissioni del primo acquisto e
        # lo scarto fra il prezzo pagato e la chiusura di quel giorno.
        opens_empty = start_date is None and days[0] == _first_trade(transactions)
        opening = days[0] - timedelta(days=1) if opens_empty else days[0]
        anchors = _month_anchors(days, opening)
        if len(anchors) < 2:
            result.warnings.append(
                diagnostic_warning(
                    "portfolio_history.il_periodo_non_copre_ancora.555049",
                    "Il periodo non copre ancora un mese intero: il contributo nel tempo "
                    "compare dal primo cambio di mese.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            )
            return result

        if not opens_empty:
            result.warnings.append(
                diagnostic_warning(
                    "portfolio_history.il_conteggio_parte_dal_valore.10f189",
                    f"Il conteggio parte dal valore del {days[0].isoformat()}: quel che e' "
                    "successo prima non e' attribuito a nessun mese, e la somma dei mesi non "
                    "coincide col risultato complessivo del portafoglio.",
                    entity_type="portfolio",
                    entity_id=portfolio_id,
                )
            )

        invested = _card_totals(transactions, CASH_FLOW_TYPES, sign=-1.0)
        dividends = _card_totals(transactions, DIVIDEND_TYPES, sign=1.0)
        cumulative: dict[str, float] = {}
        running_total = 0.0

        for previous, current in itertools.pairwise(anchors):
            rows: list[PeriodPositionContribution] = []
            period_total = 0.0

            for card_id, state in positions.states.items():
                opening = positions.value(card_id, previous)
                closing = positions.value(card_id, current)
                if opening is None or closing is None:
                    continue
                money_in = _between(invested.get(card_id, {}), previous, current)
                collected = _between(dividends.get(card_id, {}), previous, current)
                # Si arrotonda *qui*, e da qui in poi si somma solo cio' che e'
                # gia' arrotondato. Sommando i valori pieni e arrotondando i
                # totali, le cifre a schermo non tornerebbero fra loro per
                # qualche centesimo: e un conto che non torna non e' una misura,
                # per quanto piccolo sia lo scarto.
                pnl = round(closing - opening - money_in + collected, 2)
                # Una posizione non ancora comprata, o venduta da un pezzo, non ha
                # nulla da dire su questo mese: mostrarla a zero sarebbe rumore.
                if (
                    abs(pnl) <= _CENT
                    and abs(opening) <= _CENT
                    and abs(closing) <= _CENT
                ):
                    continue
                total = round(cumulative.get(card_id, 0.0) + pnl, 2)
                cumulative[card_id] = total
                period_total = round(period_total + pnl, 2)
                rows.append(
                    PeriodPositionContribution(
                        card_id=card_id,
                        card_name=position_label(state),
                        pnl=pnl,
                        cumulative_pnl=total,
                    )
                )

            running_total = round(running_total + period_total, 2)
            rows.sort(key=lambda row: row.pnl, reverse=True)
            result.periods.append(
                ContributionPeriod(
                    label=current.strftime("%Y-%m"),
                    start_date=previous.isoformat(),
                    end_date=current.isoformat(),
                    total_pnl=period_total,
                    cumulative_pnl=running_total,
                    positions=rows,
                )
            )

        result.total_pnl = running_total
        return result


# Sotto il centesimo un contributo e' rumore di arrotondamento, non un risultato.
_CENT = 0.005


def _month_anchors(days: list[date], opening: date) -> list[date]:
    """Gli estremi dei periodi mensili: l'apertura, poi l'ultimo giorno di ogni mese.

    Sono date *presenti nella curva*, non fine-mese di calendario: se il 31 non
    era un giorno di borsa il valore non esiste, e inventarlo sarebbe peggio che
    chiudere il mese sull'ultimo giorno quotato. L'ultimo periodo si chiude
    sull'ultimo giorno disponibile, anche se il mese non e' finito.
    """
    last_of_month: dict[tuple[int, int], date] = {}
    for day in days:
        last_of_month[(day.year, day.month)] = day
    return [opening, *[day for day in last_of_month.values() if day > opening]]


def _card_totals(
    transactions: list[dict[str, Any]],
    types: set[str],
    sign: float,
) -> dict[str, dict[date, float]]:
    """Somme per giorno degli importi di 'types', separate per scheda."""
    totals: dict[str, dict[date, float]] = {}
    for row in transactions:
        if str(row["type"]) not in types:
            continue
        card_id = str(row["card_id"])
        day = date.fromisoformat(str(row["trade_date"]))
        by_day = totals.setdefault(card_id, {})
        by_day[day] = by_day.get(day, 0.0) + sign * float(row.get("amount_eur") or 0.0)
    return totals


def _between(by_day: dict[date, float], previous: date, current: date) -> float:
    """Somma nell'intervallo (previous, current]: l'estremo iniziale appartiene al
    periodo precedente, che si e' gia' chiuso col valore di quel giorno."""
    return sum(value for day, value in by_day.items() if previous < day <= current)


def _first_trade(transactions: list[dict[str, Any]]) -> date:
    return min(date.fromisoformat(str(row["trade_date"])) for row in transactions)
