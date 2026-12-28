"""Quanto vale, in euro, una quota di uno strumento: oggi o a un giorno passato.

La stessa catena della valorizzazione dei portafogli: scadenza, ultimo prezzo
(chiusura o quotazione di oggi), corso percentuale delle obbligazioni, cambio. A un
giorno passato contano la chiusura e il cambio noti quel giorno. Un prezzo o un
cambio mancante lasciano il valore vuoto e lo dicono: mai un 1:1.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from types import SimpleNamespace
from typing import Any

from app.core.application_warnings import diagnostic_warning
from app.db.instrument_cards import get_instrument_card
from app.services.fx import get_rate, get_rate_on, normalize_currency
from app.services.portfolios import (
    matured_price,
    matured_warning,
    missing_rate_warning,
    price_factor,
    resolve_latest_price,
    resolve_price_on,
)
from app.services.price_freshness import PEER_LAG_DAYS
from app.services.rebalance_trades import trading_step


@dataclass(frozen=True)
class UnitValue:
    card: dict[str, Any]
    price: float | None = None
    price_date: str | None = None
    is_live: bool = False
    #: Euro per quota (per unita' di nominale); None se manca prezzo o cambio.
    value: float | None = None
    #: Di quanto in quanto si negozia, a quote intere: il lotto per le obbligazioni.
    step: float | None = None
    warning: str | None = None


def unit_value(card_id: str, on: date | None = None) -> UnitValue | None:
    """None se la scheda non esiste. Con `on`, il valore a quel giorno."""
    card = get_instrument_card(card_id)
    if card is None:
        return None
    state = {**card, "card_id": card_id}
    kind = str(card.get("instrument_type") or "")
    step = trading_step(SimpleNamespace(**card), None, whole_quantities=True)
    warning = None
    matured = matured_price(state, on)
    if matured is not None:
        warning = matured_warning(matured, kind)
        if matured.price is None:
            return UnitValue(card, step=step, warning=warning)
        price = {"price": matured.price, "trade_date": matured.maturity}
    else:
        price = (
            resolve_latest_price(state) if on is None else resolve_price_on(state, on)
        )
    if price is None and on is not None:
        return UnitValue(
            card,
            step=step,
            warning=diagnostic_warning(
                "unit_values.nessun_prezzo_alla_data",
                f"Nessun prezzo nei {PEER_LAG_DAYS} giorni prima del "
                f"{on.strftime('%d/%m/%Y')}: aggiorna lo storico prezzi della scheda "
                "o registra un prezzo manuale a quella data.",
                entity_type="card",
                entity_id=card_id,
            ),
        )
    if price is None:
        return UnitValue(
            card,
            step=step,
            warning=diagnostic_warning(
                "unit_values.nessun_prezzo_in_cache",
                "Nessun prezzo in cache: aggiorna i prezzi della scheda o registra "
                "un prezzo manuale.",
                entity_type="card",
                entity_id=card_id,
            ),
        )
    found = UnitValue(
        card,
        price=float(price["price"]),
        price_date=str(price["trade_date"]),
        is_live=bool(price.get("is_live")),
        step=step,
        warning=warning,
    )
    currency = card.get("currency")
    if on is not None:
        dated = get_rate_on(currency, on, on)
        if dated is None:
            return replace(
                found,
                warning=diagnostic_warning(
                    "unit_values.nessun_cambio_alla_data",
                    f"Nessun cambio {normalize_currency(currency)}/EUR al "
                    f"{on.strftime('%d/%m/%Y')}: aggiorna i cambi.",
                    entity_type="card",
                    entity_id=card_id,
                ),
            )
        return replace(found, value=found.price * price_factor(kind) * dated)
    rate = get_rate(currency)
    if rate is None:
        return replace(
            found,
            warning=missing_rate_warning(normalize_currency(currency)),
        )
    return replace(found, value=found.price * price_factor(kind) * float(rate["rate"]))
