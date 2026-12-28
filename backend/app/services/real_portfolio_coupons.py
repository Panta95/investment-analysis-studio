"""Cedole dei portafogli reali: scadenze attese, rateo, cedole ignorate."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.db.instrument_cards import get_instrument_card
from app.db.transactions import (
    insert_coupon_dismissal,
    list_coupon_dismissals,
    list_transactions,
)
from app.schemas.transactions import (
    AccruedInterestPreview,
    CouponDismissRequest,
    CouponSuggestion,
    CouponSuggestionsResponse,
)
from app.services.accrued import accrued_interest, settlement_date
from app.services.dates import shift_months
from app.services.position_replay import ENTRY_TYPES, EPSILON, EXIT_TYPES
from app.services.real_portfolio_transactions import RealPortfolioBase


class RealPortfolioCoupons(RealPortfolioBase):
    """Cedole attese, rateo e cedole ignorate."""

    def coupon_suggestions(
        self,
        user_id: str,
        portfolio_id: str,
    ) -> CouponSuggestionsResponse:
        """Cedole gia' maturate ma non ancora registrate, stimate dal calendario
        cedolare delle obbligazioni in portafoglio (ancorato alla scadenza)."""
        self._load_real_portfolio(user_id, portfolio_id)
        transactions = list_transactions(portfolio_id)
        dismissed = list_coupon_dismissals(portfolio_id)
        today = date.today()

        by_card: dict[str, list[dict[str, Any]]] = {}
        for row in transactions:
            by_card.setdefault(str(row["card_id"]), []).append(row)

        suggestions: list[CouponSuggestion] = []
        for card_id, rows in by_card.items():
            if str(rows[0].get("instrument_type") or "") != "bond":
                continue
            card = get_instrument_card(card_id)
            if card is None:
                continue
            coupon_rate = float(card.get("coupon_rate") or 0)
            maturity_raw = str(card.get("maturity_date") or "").strip()
            if coupon_rate <= 0 or not maturity_raw:
                continue
            try:
                maturity = date.fromisoformat(maturity_raw)
            except ValueError:
                continue

            frequency = str(card.get("coupon_frequency") or "annual")
            step_months = _COUPON_STEP_MONTHS.get(frequency, 12)
            payments_per_year = 12 / step_months
            first_trade = date.fromisoformat(str(rows[0]["trade_date"]))
            dividend_dates = [
                date.fromisoformat(str(row["trade_date"]))
                for row in rows
                if str(row["type"]) == "dividend"
            ]
            from app.services.tax.engine import effective_rate, resolve_profile
            from app.services.tax.profiles import get_profile

            tax_document = get_profile(user_id, card_id)

            for coupon_date in _coupon_schedule(
                maturity, step_months, first_trade, today
            ):
                tax_rate = float(
                    effective_rate(
                        resolve_profile(tax_document, coupon_date.isoformat())
                    )
                )
                quantity = _quantity_at(rows, coupon_date)
                if quantity <= EPSILON:
                    continue
                if (card_id, coupon_date.isoformat()) in dismissed:
                    continue
                # Una cedola registrata vicino alla data attesa la soddisfa.
                if any(
                    abs((paid - coupon_date).days) <= _COUPON_MATCH_DAYS
                    for paid in dividend_dates
                ):
                    continue
                gross = quantity * coupon_rate / 100 / payments_per_year
                suggestions.append(
                    CouponSuggestion(
                        card_id=card_id,
                        card_name=card.get("name"),
                        isin=card.get("isin"),
                        coupon_date=coupon_date.isoformat(),
                        quantity=quantity,
                        coupon_rate=coupon_rate,
                        coupon_frequency=frequency,
                        gross_amount=round(gross, 2),
                        suggested_tax_rate=tax_rate,
                        net_amount=round(gross * (1 - tax_rate / 100), 2),
                    )
                )

        suggestions.sort(key=lambda item: item.coupon_date, reverse=True)
        return CouponSuggestionsResponse(results=suggestions, total=len(suggestions))

    def accrued_interest_preview(
        self,
        user_id: str,
        portfolio_id: str,
        card_id: str,
        trade_date: date,
        quantity: float,
    ) -> AccruedInterestPreview | None:
        """Il rateo che la app propone per un'operazione ancora da registrare.

        None quando la scheda non dice abbastanza per calcolarlo: il campo resta
        vuoto e lo si compila leggendo l'eseguito, che e' il numero vero.
        """
        self._load_real_portfolio(user_id, portfolio_id)
        card = self._load_card(card_id)
        computed = accrued_interest(card, trade_date, quantity)
        if computed is None:
            return None
        return AccruedInterestPreview(card_id=card_id, **vars(computed))

    def dismiss_coupon(
        self,
        user_id: str,
        portfolio_id: str,
        payload: CouponDismissRequest,
    ) -> None:
        self._load_real_portfolio(user_id, portfolio_id)
        insert_coupon_dismissal(
            portfolio_id, payload.card_id, payload.coupon_date.isoformat()
        )


_COUPON_STEP_MONTHS = {"annual": 12, "semiannual": 6, "quarterly": 3}


# Una cedola registrata entro questo intervallo dalla data attesa la soddisfa
# (le date di stacco reali possono differire di qualche giorno dal calendario).
_COUPON_MATCH_DAYS = 20


# Limite di sicurezza sul calendario generato a ritroso dalla scadenza.
_MAX_COUPON_DATES = 200


def _coupon_schedule(
    maturity: date,
    step_months: int,
    first_trade: date,
    today: date,
) -> list[date]:
    """Date cedola maturate: dal primo acquisto a oggi (scadenza inclusa)."""
    upper = min(maturity, today)
    schedule: list[date] = []
    current = maturity
    for _ in range(_MAX_COUPON_DATES):
        if current < first_trade:
            break
        if current <= upper:
            schedule.append(current)
        current = shift_months(current, -step_months)
    schedule.sort()
    return schedule


def _quantity_at(rows: list[dict[str, Any]], target: date) -> float:
    """Nominale che incassa la cedola della data indicata.

    La cedola va a chi ha il titolo regolato prima dello stacco: un acquisto o una
    vendita contano dal regolamento (T+2), non dal giorno dell'eseguito. Chi
    compra il giorno della cedola, o il giorno prima, la cedola non la prende; chi
    vende due giorni prima la prende ancora. Un'obbligazione trasferita da un
    altro intermediario stacca cedole come tutte le altre: conta dal suo giorno.
    """
    quantity = 0.0
    for row in rows:
        day = date.fromisoformat(str(row["trade_date"]))
        if str(row["type"]) in ("buy", "sell"):
            if settlement_date(day) >= target:
                continue
        elif day > target:
            continue
        if str(row["type"]) in ENTRY_TYPES:
            quantity += float(row.get("quantity") or 0)
        elif str(row["type"]) in EXIT_TYPES:
            quantity -= float(row.get("quantity") or 0)
    return quantity
