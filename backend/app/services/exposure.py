"""Quanto uno strumento espone, distinto da quanto vale.

Per quasi tutti gli strumenti le due cose coincidono: 100 euro di un ETF azionario
sono 100 euro di azioni. Uno strumento a leva no. NTSG tiene il 90% in azioni e
aggiunge il 60% di Treasury con dei futures, il cui nozionale e' finanziato: 100
euro di NTSG sono 90 di azioni, 60 di obbligazioni e -50 di finanziamento. Il
capitale -- quello che si compra e si vende -- somma sempre a 100; l'esposizione
no, e la differenza e' la leva.

Le gambe sono in euro e non in percentuale del controvalore apposta: un future ha
controvalore quasi nullo (il margine maturato) e un'esposizione piena. Espresso
come percentuale di quasi zero non si potrebbe sommare a niente; in euro e' una
gamba come le altre. Vedi docs/planning/FUTURES_E_CREDITO_LOMBARD.md.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from app.db.instrument_cards import (
    EXPOSURE_OVERRIDE_FIELDS,
    delete_exposure_override,
    get_asset_allocation,
    get_exposure_override,
    get_instrument_card,
    upsert_exposure_override,
)
from app.services.errors import NotFoundError, ServiceError

#: Sotto questa soglia una liquidita' negativa non e' leva: e' un regolamento in
#: sospeso, o l'arrotondamento del fornitore. Trattarla come finanziamento
#: trasformerebbe un ETF qualsiasi in uno strumento a leva dello 0,3%.
LEVERAGE_THRESHOLD_PCT = 5.0

#: La ripartizione manuale deve sommare a 100 al netto del finanziamento.
_NET_TOLERANCE = 0.5

#: Le classi del fornitore non hanno oro e materie prime (sono 'Altro'): le
#: aggiunge la ripartizione manuale, e le ricava dalla categoria il portafoglio.
_PROVIDER_FIELDS = ("equity", "bond", "cash", "other", "not_classified")

#: In quale categoria del portafoglio finisce ciascuna classe. Altro e non
#: classificato restano nella categoria assegnata allo strumento: indovinare
#: dove vadano sarebbe una supposizione.
CLASS_CATEGORIES = {
    "equity": "equity",
    "bond": "bonds",
    "cash": "cash",
    "gold": "commodities",
    "commodity": "commodities",
}


@dataclass(frozen=True)
class EffectiveAllocation:
    """La ripartizione che vale, in percentuale del controvalore.

    La liquidita' e' negativa solo oltre la soglia della leva; ogni altra quota e'
    positiva.
    """

    shares: dict[str, float]
    source: str
    as_of: str | None = None

    @property
    def financing_pct(self) -> float:
        """Il finanziamento, come numero positivo: 50 per NTSG."""
        return max(0.0, -self.shares.get("cash", 0.0))

    @property
    def leveraged(self) -> bool:
        return self.financing_pct > 0

    @property
    def gross_pct(self) -> float:
        return sum(value for value in self.shares.values() if value > 0)

    @property
    def leverage(self) -> float:
        """Esposizione lorda sul capitale: 1,5 per NTSG, 1 senza leva."""
        net = sum(self.shares.values())
        return self.gross_pct / net if net > 0 else 1.0


@dataclass(frozen=True)
class ExposureLeg:
    """Una parte dell'esposizione di una posizione, in euro.

    La somma delle gambe di una posizione e' il suo controvalore. 'duration' e'
    vuota finche' non servira' confrontare obbligazioni con scadenze diverse in
    termini di sensibilita' ai tassi (un future sul decennale contro la scala
    2/5/10/30 anni di NTSG).
    """

    asset_class: str
    amount: float
    duration: float | None = None


def effective_allocation(card_id: str) -> EffectiveAllocation | None:
    """La ripartizione manuale se c'e', altrimenti quella del fornitore."""
    override = get_exposure_override(card_id)
    if override is not None:
        shares = {
            field: float(override[field])
            for field in EXPOSURE_OVERRIDE_FIELDS
            if override.get(field)
        }
        return EffectiveAllocation(
            shares=shares, source="manual", as_of=override.get("updated_at")
        )
    stored = get_asset_allocation(card_id)
    if stored is None:
        return None
    shares: dict[str, float] = {}
    for field in _PROVIDER_FIELDS:
        value = stored.get(field)
        if value is None:
            continue
        value = float(value)
        if value > 0 or (field == "cash" and value <= -LEVERAGE_THRESHOLD_PCT):
            shares[field] = value
    if not any(value > 0 for value in shares.values()):
        return None
    return EffectiveAllocation(
        shares=shares,
        source=str(stored.get("source") or "morningstar"),
        as_of=stored.get("as_of"),
    )


def exposure_legs(
    market_value: float, allocation: EffectiveAllocation | None, home_class: str
) -> list[ExposureLeg]:
    """Le gambe di una posizione. Senza ripartizione, una sola: se stessa."""
    if allocation is None:
        return [ExposureLeg(home_class, market_value)]
    net = sum(allocation.shares.values())
    if net <= 0:
        return [ExposureLeg(home_class, market_value)]
    # Una ripartizione che somma 99,6 non lascia per strada lo 0,4% del valore:
    # le gambe devono sommare al controvalore, o il totale non tornerebbe.
    return [
        ExposureLeg(asset_class, market_value * share / net)
        for asset_class, share in allocation.shares.items()
    ]


def category_shares(
    allocation: EffectiveAllocation, home_category: str
) -> dict[str, float]:
    """Le quote positive per categoria del portafoglio, in frazione del capitale.

    Il finanziamento non e' una categoria: e' cio' che rende possibile sommare
    oltre 1, e si legge da financing_pct.
    """
    net = sum(allocation.shares.values())
    scale = 100 / net if net > 0 else 1.0
    result: dict[str, float] = {}
    for asset_class, share in allocation.shares.items():
        if share <= 0:
            continue
        category = CLASS_CATEGORIES.get(asset_class, home_category)
        result[category] = result.get(category, 0.0) + share * scale / 100
    return result


def financing_ratio(allocation: EffectiveAllocation) -> float:
    """Euro di finanziamento per euro di capitale: 0,5 per NTSG."""
    net = sum(allocation.shares.values())
    return allocation.financing_pct / net if net > 0 else 0.0


def validate_override(shares: dict[str, Any]) -> dict[str, float]:
    """Le regole della ripartizione manuale, con messaggi leggibili."""
    clean: dict[str, float] = {}
    for field in EXPOSURE_OVERRIDE_FIELDS:
        value = float(shares.get(field) or 0)
        if not math.isfinite(value):
            raise ServiceError("Le quote devono essere numeri.")
        if field != "cash" and value < 0:
            raise ServiceError(
                "Solo la liquidità può essere negativa: è il finanziamento della leva."
            )
        if abs(value) > 400:
            raise ServiceError("Una quota non può superare il 400%.")
        clean[field] = value
    net = sum(clean.values())
    if abs(net - 100) > _NET_TOLERANCE:
        total = f"{net:.2f}".replace(".", ",")
        raise ServiceError(
            f"Le quote devono sommare al 100% al netto del finanziamento (ora {total}%)."
        )
    if -LEVERAGE_THRESHOLD_PCT < clean["cash"] < 0:
        threshold = f"{LEVERAGE_THRESHOLD_PCT:.0f}"
        raise ServiceError(
            f"Una liquidità negativa sotto il {threshold}% non è leva: "
            "indicala come zero."
        )
    return clean


def save_override(
    card_id: str,
    shares: dict[str, Any],
    notes: str | None,
    updated_by: str | None,
) -> None:
    if get_instrument_card(card_id) is None:
        raise NotFoundError("Scheda strumento non trovata.")
    clean = validate_override(shares)
    upsert_exposure_override(card_id, clean, (notes or "").strip() or None, updated_by)


def clear_override(card_id: str) -> None:
    if get_instrument_card(card_id) is None:
        raise NotFoundError("Scheda strumento non trovata.")
    delete_exposure_override(card_id)


def describe(card_id: str) -> dict[str, Any] | None:
    """Cosa la scheda mostra: la ripartizione che vale e da dove viene."""
    allocation = effective_allocation(card_id)
    if allocation is None:
        return None
    return {
        "shares": allocation.shares,
        "source": allocation.source,
        "as_of": allocation.as_of,
        "financing_pct": round(allocation.financing_pct, 4),
        "gross_pct": round(allocation.gross_pct, 4),
        "leverage": round(allocation.leverage, 4),
        "leveraged": allocation.leveraged,
    }
