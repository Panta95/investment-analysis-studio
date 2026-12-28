"""Strumenti senza ISIN e prezzi calcolati da un rendimento fisso.

Una polizza a gestione separata, un fondo non quotato: nessuna fonte li conosce,
quindi la scheda si identifica per nome e i prezzi non si scaricano. Se lo
strumento rende un tasso fisso, la serie si calcola: il valore della quota parte
dal prezzo iniziale (`issue_price`, 1 se manca) alla decorrenza (`issue_date`) e
si rivaluta del tasso (`fixed_yield`, % annuo) a ogni anniversario, composto.
Fra un anniversario e l'altro resta fermo, come lo mostra la compagnia: il
rendimento si consolida una volta l'anno. Dopo la scadenza (`maturity_date`) la
serie si ferma.

La serie vive sotto il provider 'computed' (simbolo = id della scheda), separata
dai prezzi scritti a mano: si ricalcola per intero a ogni aggiornamento, e un
cambio di tasso o di decorrenza la riscrive.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.db.cache import get_price_coverage
from app.db.connection import get_connection
from app.schemas.market import PriceRefreshResponse, PriceRefreshResult
from app.services.errors import ServiceError

#: Il provider della serie calcolata; il simbolo e' l'id della scheda.
COMPUTED = "computed"


def is_unlisted(card: dict[str, Any]) -> bool:
    """Una scheda identificata per nome: nessuna fonte esterna la conosce."""
    return str(card.get("primary_identifier_type") or "").lower() == "name"


def has_fixed_yield(card: dict[str, Any]) -> bool:
    return card.get("fixed_yield") is not None


def check_terms(card: dict[str, Any]) -> None:
    """Un rendimento fisso chiede la decorrenza; la scadenza non la precede."""
    if not has_fixed_yield(card):
        return
    start = card.get("issue_date")
    if not start:
        raise ServiceError(
            "Con il rendimento fisso serve la data di decorrenza (data di emissione)."
        )
    maturity = card.get("maturity_date")
    if maturity and str(maturity) <= str(start):
        raise ServiceError("La scadenza deve essere dopo la decorrenza.")


def _anniversary(start: date, years: int) -> date:
    try:
        return start.replace(year=start.year + years)
    except ValueError:  # 29 febbraio in un anno non bisestile
        return start.replace(year=start.year + years, day=28)


def fixed_yield_rows(card: dict[str, Any], end: date) -> list[dict[str, Any]]:
    """Un prezzo per ogni giorno feriale dalla decorrenza a `end` (o alla scadenza).

    Il giorno dell'anniversario il valore sale; se cade di sabato o domenica,
    lo si vede il lunedi'. Lo storico vuole un prezzo almeno ogni settimana, per
    questo la serie e' giornaliera e non fatta dei soli anniversari.
    """
    check_terms(card)
    start = date.fromisoformat(str(card["issue_date"])[:10])
    if card.get("maturity_date"):
        end = min(end, date.fromisoformat(str(card["maturity_date"])[:10]))
    base = float(card.get("issue_price") or 1.0)
    factor = 1 + float(card["fixed_yield"]) / 100
    now = datetime.now(UTC).isoformat()
    rows: list[dict[str, Any]] = []
    years = 0
    next_step = _anniversary(start, 1)
    day = start
    while day <= end:
        while day >= next_step:
            years += 1
            next_step = _anniversary(start, years + 1)
        if day.weekday() < 5 or day == start:
            close = round(base * factor**years, 8)
            rows.append(
                {
                    "trade_date": day.isoformat(),
                    "close": close,
                    "adj_close": close,
                    "fetched_at": now,
                }
            )
        day += timedelta(days=1)
    return rows


def clear_computed(card_id: str) -> None:
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM prices WHERE provider = ? AND symbol = ?", (COMPUTED, card_id)
        )


def sync_prices(
    card_id: str, card: dict[str, Any], end: date | None = None
) -> PriceRefreshResponse:
    """Riscrive la serie calcolata fino a `end` (oggi se manca)."""
    from app.services.price_ingestion import persist_history, price_attempt

    end = end or date.today()
    start = date.fromisoformat(str(card["issue_date"])[:10])
    before = get_price_coverage(COMPUTED, card_id)
    rows = fixed_yield_rows(card, end)
    with price_attempt(COMPUTED, card_id):
        clear_computed(card_id)
        if rows:
            persist_history(
                COMPUTED,
                card_id,
                {
                    "display_name": card.get("name"),
                    "currency": card.get("currency") or "EUR",
                    "quote_type": card.get("quote_type"),
                    "last_synced_at": datetime.now(UTC).isoformat(),
                },
                rows,
                instrument_type=str(card.get("instrument_type") or "fund"),
            )
    after = get_price_coverage(COMPUTED, card_id)
    rate = f"{float(card['fixed_yield']):g}".replace(".", ",")
    return PriceRefreshResponse(
        provider=COMPUTED,
        start_date=start,
        end_date=end,
        results=[
            PriceRefreshResult(
                symbol=card_id,
                status="updated" if rows else "unchanged",
                rows_received=len(rows),
                new_rows=max(
                    int(after.get("row_count") or 0)
                    - int(before.get("row_count") or 0),
                    0,
                ),
                last_date=rows[-1]["trade_date"] if rows else None,
                before=before,
                after=after,
                message=(
                    f"Prezzi calcolati dal rendimento fisso del {rate}% annuo, "
                    "rivalutato a ogni anniversario della decorrenza."
                ),
            )
        ],
    )


def unlisted_skip(card_id: str, end: date) -> PriceRefreshResponse:
    """Una scheda senza ISIN e senza rendimento fisso: niente da scaricare."""
    coverage = get_price_coverage("manual", card_id)
    return PriceRefreshResponse(
        provider="manual",
        start_date=end,
        end_date=end,
        results=[
            PriceRefreshResult(
                symbol=card_id,
                status="skipped",
                rows_received=0,
                new_rows=0,
                last_date=coverage.get("max_date"),
                before=coverage,
                after=coverage,
                message=(
                    "Strumento senza ISIN: nessuna fonte da cui scaricare i prezzi. "
                    "Registrali a mano, o indica un rendimento fisso sulla scheda."
                ),
            )
        ],
    )
