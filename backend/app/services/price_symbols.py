"""Sotto quale simbolo vive in cache la serie storica di una scheda.

Unico posto che lo decide: prima la chiave era l'ISIN, ed era sbagliata.
"""

from __future__ import annotations

from typing import Any

from app.services.text import clean_text as _clean


def morningstar_symbol(card_like: dict[str, Any]) -> str | None:
    """Simbolo di cache dei prezzi Morningstar: il securityID del listing.

    Un ISIN non identifica un listing. La stessa ETF e' quotata piu' volte, in
    valute diverse, e ognuna ha il suo securityID: IE00B4L5Y983 e' 0P0000TSO8 in
    dollari e 0P0000N5XS in euro, con NAV diversi. Usando l'ISIN come chiave le
    due serie collidevano sulla stessa riga di cache, e l'ultima scritta vinceva:
    bastava aggiornare i prezzi dall'analisi per ritrovarsi il NAV in euro sotto
    una scheda dichiarata in dollari, e una valorizzazione sbagliata del 12%.

    Il ripiego sull'ISIN serve solo alle schede che un securityID non ce l'hanno
    (create prima che lo salvassimo): per quelle la chiave resta quella vecchia,
    ed e' anche cio' che rende la migrazione dei dati un semplice rename.
    """
    security_id = _clean(card_like.get("morningstar_security_id"))
    if security_id:
        return security_id
    return _clean(card_like.get("isin"))


def canonical_symbol(provider: str, symbol: str) -> str:
    """Traduce un simbolo indicato dall'utente nella chiave usata dalla cache.

    L'analisi e le watchlist indicano gli ETF con l'ISIN: e' cosi' che l'utente
    li conosce, ed e' cosi' che stanno scritti nelle watchlist gia' salvate. I
    prezzi pero' vivono sotto il securityID del listing, quindi qui l'ISIN viene
    tradotto nel securityID della scheda che lo rappresenta. Senza questa
    traduzione una watchlist salvata smetterebbe di trovare i suoi prezzi.

    Se l'ISIN non ha una scheda, o la scheda non ha un securityID, il simbolo
    resta com'e': e' anche il caso in cui la cache e' ancora quella vecchia.
    """
    cleaned = _clean(symbol)
    if provider != "morningstar" or not cleaned:
        return symbol

    from app.db.instrument_cards import get_security_id_for_isin

    return get_security_id_for_isin(cleaned) or symbol
