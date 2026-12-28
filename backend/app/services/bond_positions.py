"""Un'obbligazione in portafoglio: quanto rende al prezzo pagato, e cosa succede vendendo.

Il rendimento di un acquisto è quello a scadenza al prezzo e alla data
dell'acquisto (bond_math). Quello della posizione mette insieme gli acquisti
ancora in carico, ciascuno con il suo prezzo e la sua data.

La vendita simulata risponde alla domanda di chi vende prima della scadenza:
genero una plusvalenza o una minusvalenza? Il risultato fiscale è il ricavo
meno il carico, meno lo scarto di emissione maturato nel possesso, che è
reddito di capitale e non entra nella plus/minus. Se il portafoglio ha uno
zainetto la stessa vendita passa dalla simulazione fiscale vera, con le
compensazioni delle minus pregresse.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.core.application_warnings import diagnostic_warning, warning_entity
from app.db.connection import get_connection
from app.db.transactions import list_transactions
from app.schemas.tax import SimulatedSale, SimulationRequest
from app.services.accrued import (
    COUPON_STEP_MONTHS,
    indexed_bond_warnings,
    settlement_date,
)
from app.services.bond_math import (
    accrued_at,
    as_date,
    cash_flows,
    coupon_dates,
    internal_rate,
    issue_discount,
    redemption,
    yields,
)
from app.services.errors import ServiceError
from app.services.real_portfolios import RealPortfolioService
from app.services.tax import wallets as tax_wallets
from app.services.tax.engine import dec, loss_weight, resolve_profile
from app.services.tax.profiles import get_profile

_INCOMING = {"buy", "transfer_in"}


def profile_rate(user_id: str, card_id: str, day: date) -> float:
    """L'aliquota del profilo fiscale dello strumento, in percento."""
    profile = resolve_profile(get_profile(user_id, card_id), day.isoformat())
    return float(profile["rate"])


def _yields_payload(result) -> dict[str, Any] | None:
    if result is None:
        return None
    return {
        "settlement_date": result.settlement_date,
        "gross": result.gross,
        "net": result.net,
        "net_without_gain_tax": result.net_without_gain_tax,
        "modified_duration": result.modified_duration,
    }


class BondPositionService:
    def __init__(self) -> None:
        self.portfolios = RealPortfolioService()

    def _context(self, user_id: str, portfolio_id: str, card_id: str):
        self.portfolios._load_real_portfolio(user_id, portfolio_id)
        card = self.portfolios._load_card(card_id)
        if card.get("instrument_type") != "bond":
            raise ServiceError(
                "Rendimento e vendita simulata valgono per le obbligazioni."
            )
        if (card.get("currency") or "EUR") != "EUR":
            # Il carico è in euro, prezzo e cedole nella valuta del titolo:
            # servirebbe il cambio di ogni flusso.
            raise ServiceError(
                "Rendimento e vendita simulata sono disponibili per le "
                "obbligazioni in euro."
            )
        performance = self.portfolios.performance(user_id, portfolio_id)
        position = next(
            (p for p in performance.positions if p.card_id == card_id), None
        )
        if position is None or position.quantity <= 0:
            raise ServiceError("L'obbligazione non è in portafoglio.")
        rows = [
            row for row in list_transactions(portfolio_id) if row["card_id"] == card_id
        ]
        return card, position, rows

    @staticmethod
    def _lots(rows: list[dict[str, Any]], held: float) -> list[dict[str, Any]]:
        """Gli acquisti, ridotti in proporzione a quanto è ancora in carico.

        Il carico è a costo medio: una vendita toglie la stessa quota da ogni
        acquisto, non i primi comprati.
        """
        bought = sum(float(r["quantity"]) for r in rows if r["type"] in _INCOMING)
        share = held / bought if bought else 0
        return [
            {**row, "held": float(row["quantity"]) * share}
            for row in rows
            if row["type"] in _INCOMING and row.get("price")
        ]

    def analysis(self, user_id: str, portfolio_id: str, card_id: str) -> dict[str, Any]:
        card, position, rows = self._context(user_id, portfolio_id, card_id)
        lots = self._lots(rows, position.quantity)
        purchases = []
        combined: list[tuple[date, float]] = []
        for lot in lots:
            trade = date.fromisoformat(lot["trade_date"])
            rate = profile_rate(user_id, card_id, trade)
            result = yields(card, float(lot["price"]), trade, rate)
            purchases.append(
                {
                    "transaction_id": lot["id"],
                    "trade_date": lot["trade_date"],
                    "quantity": float(lot["quantity"]),
                    "price": float(lot["price"]),
                    "yields": _yields_payload(result),
                }
            )
            flows = cash_flows(
                card,
                float(lot["price"]),
                settlement_date(trade),
                tax_rate=rate,
            )
            combined += [(day, amount * lot["held"] / 100) for day, amount in flows]
        combined.sort(key=lambda flow: flow[0])
        today = date.today()
        rate_now = profile_rate(user_id, card_id, today)
        current = (
            yields(card, position.last_price, today, rate_now)
            if position.last_price
            else None
        )
        warnings = self._warnings(card)
        return {
            "card_id": card_id,
            "quantity": position.quantity,
            "tax_rate": rate_now,
            "purchases": purchases,
            "position_net_yield": internal_rate(combined) if combined else None,
            "current_price": position.last_price,
            "current_price_date": position.price_date,
            "current": _yields_payload(current),
            "warnings": warnings,
        }

    def sale_preview(
        self,
        user_id: str,
        portfolio_id: str,
        card_id: str,
        *,
        quantity: float,
        price: float,
        trade_date: date,
        fees: float,
    ) -> dict[str, Any]:
        card, position, rows = self._context(user_id, portfolio_id, card_id)
        if quantity > position.quantity + 1e-9:
            raise ServiceError("La quantità supera il nominale in portafoglio.")
        maturity = as_date(card.get("maturity_date"))
        if maturity is not None and trade_date >= maturity:
            raise ServiceError("Alla scadenza il titolo si rimborsa: non si vende.")
        settlement = settlement_date(trade_date)
        rate = profile_rate(user_id, card_id, trade_date)
        tax = rate / 100
        share = quantity / position.quantity
        proceeds = quantity * price / 100
        cost = position.cost_basis * share
        accrued = accrued_at(card, settlement) * quantity / 100

        # Lo scarto maturato nel possesso: per ogni acquisto, dal suo
        # regolamento a quello della vendita. Ignoto senza data e prezzo di
        # emissione sulla scheda.
        discount = 0.0
        known = issue_discount(card, settlement) is not None
        if known:
            for lot in self._lots(rows, position.quantity):
                start = issue_discount(
                    card, settlement_date(date.fromisoformat(lot["trade_date"]))
                )
                end = issue_discount(card, settlement)
                discount += (end - start) * lot["held"] * share / 100
        result = proceeds - fees - cost - discount
        weight = float(loss_weight(dec(rate)))
        gain_tax = max(result, 0) * tax
        net_cash = proceeds - fees + accrued * (1 - tax) - discount * tax - gain_tax

        # Tenendo fino a scadenza: cedole nette, rimborso, imposte sullo scarto
        # residuo e sulla plus a scadenza rispetto al carico.
        hold = None
        if maturity is not None:
            coupons = coupon_dates(card, settlement)
            step = COUPON_STEP_MONTHS.get(str(card.get("coupon_frequency") or ""), 12)
            annual = float(card.get("coupon_rate") or 0) * quantity / 100
            coupon_net = annual * step / 12 * (1 - tax) * len(coupons)
            final_discount = (
                (issue_discount(card, maturity) - issue_discount(card, settlement))
                * quantity
                / 100
                if known
                else 0.0
            )
            principal = redemption(card) * quantity / 100
            maturity_result = principal - cost - discount - final_discount
            hold = {
                "maturity_date": maturity.isoformat(),
                "coupons": len(coupons),
                "coupons_net": coupon_net,
                "redemption": principal,
                "fiscal_result": maturity_result,
                "net_cash": coupon_net
                + principal
                - (discount + final_discount) * tax
                - max(maturity_result, 0) * tax,
                "net_yield_given_up": _yields_payload(
                    yields(card, price, trade_date, rate)
                ),
            }

        return {
            "card_id": card_id,
            "trade_date": trade_date.isoformat(),
            "settlement_date": settlement.isoformat(),
            "quantity": quantity,
            "price": price,
            "proceeds": proceeds,
            "fees": fees,
            "cost_basis": cost,
            "accrued": accrued,
            "accrued_tax": accrued * tax,
            "issue_discount": discount if known else None,
            "issue_discount_tax": discount * tax,
            "fiscal_result": result,
            "gain_tax": gain_tax,
            # Una minus entra nello zainetto pesata come l'aliquota: al 12,5%
            # vale il 48,08%, e si compensa con plus future tassate al 26%.
            "loss_carried": -result * weight if result < 0 else 0.0,
            "loss_weight": weight,
            "tax_rate": rate,
            "net_cash": net_cash,
            "break_even_price": (cost + fees + discount) / quantity * 100,
            "hold": hold,
            "wallet": self._wallet(
                user_id,
                portfolio_id,
                card_id,
                quantity=quantity,
                price=price,
                fees=fees,
                accrued=accrued,
                discount=discount if known else None,
                trade_date=trade_date,
            ),
            "warnings": self._warnings(card),
        }

    @staticmethod
    def _wallet(user_id, portfolio_id, card_id, **sale) -> dict[str, Any] | None:
        with get_connection() as connection:
            wallet_id = tax_wallets.wallet_for_portfolio(
                connection, user_id, portfolio_id
            )
        if not wallet_id:
            return None
        try:
            result = tax_wallets.simulate(
                user_id,
                wallet_id,
                SimulationRequest(
                    # Alla data della vendita: un acquisto ancora da regolare
                    # oggi è in carico quando si vende.
                    as_of=sale["trade_date"],
                    sales=[
                        SimulatedSale(
                            portfolio_id=portfolio_id,
                            card_id=card_id,
                            quantity=sale["quantity"],
                            price=sale["price"],
                            fees_eur=sale["fees"],
                            accrued_interest=round(sale["accrued"], 2),
                            capital_income_eur=None
                            if sale["discount"] is None
                            else round(max(sale["discount"], 0), 2),
                            fiscal_date=sale["trade_date"],
                        )
                    ],
                ),
            )
        except ServiceError as exc:
            return {"wallet_id": wallet_id, "error": str(exc)}
        return {
            "wallet_id": wallet_id,
            "totals": result["totals"],
            "incomplete": result["incomplete"],
        }

    @staticmethod
    def _warnings(card: dict[str, Any]) -> list[str]:
        warnings = list(indexed_bond_warnings(card))
        if card.get("issue_price") is None or not card.get("issue_date"):
            warnings.append(
                diagnostic_warning(
                    "bond_positions.emissione_mancante",
                    "Senza data e prezzo di emissione lo scarto di emissione non "
                    "si calcola: rendimento netto e plus/minus lo ignorano. Usa "
                    "Aggiorna anagrafica o scrivili nella scheda.",
                    **warning_entity(card),
                )
            )
        return warnings
