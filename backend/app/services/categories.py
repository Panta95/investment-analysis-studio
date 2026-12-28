"""Le categorie dei movimenti di conto, in un posto solo.

Prima vivevano in due: una costante TypeScript nel frontend, e delle stringhe scritte a
mano nel backend ("giroconto" nei giroconti, "investimento" e "dividendo" nei movimenti
generati dalle operazioni di borsa). Nessuno teneva allineate le due liste, e rinominare
da una parte sola avrebbe rotto i filtri senza un errore: il movimento veniva scritto con
la categoria nuova e cercato con quella vecchia. Qui la lista e' una, e il frontend la
chiede alla API invece di ricopiarla.

Ogni categoria porta con se' un TIPO, e non e' un'etichetta decorativa: e' cio' che
distingue il denaro che entra ed esce davvero dal denaro che si limita a cambiare posto.
Senza il tipo, un giroconto da 5.000 euro fra due conti tuoi comparirebbe come 5.000 di
entrate su uno e 5.000 di uscite sull'altro, e i totali del mese direbbero che hai
incassato e speso una cifra che non e' mai esistita. Stessa cosa per un acquisto di
titoli: non e' una spesa, e' risparmio che cambia forma. Un dividendo invece e'
un'entrata vera, e come tale conta.
"""

from __future__ import annotations

from typing import Literal

#: 'neutral' non significa "poco importante": significa che il movimento non e' ne' un
#: guadagno ne' un consumo, e che sommarlo a entrate o uscite falserebbe la risposta alla
#: sola domanda che conta -- quanto e' rimasto.
CategoryKind = Literal["income", "expense", "neutral"]


class MovementCategory:
    __slots__ = ("value", "label", "kind")

    def __init__(self, value: str, label: str, kind: CategoryKind) -> None:
        self.value = value
        self.label = label
        self.kind = kind


MOVEMENT_CATEGORIES: list[MovementCategory] = [
    MovementCategory("stipendio", "Stipendio", "income"),
    MovementCategory("interessi", "Interessi", "income"),
    MovementCategory("dividendo", "Dividendo/cedola", "income"),
    MovementCategory("altre entrate", "Altre entrate", "income"),
    MovementCategory("casa", "Casa", "expense"),
    MovementCategory("alimentari", "Alimentari", "expense"),
    MovementCategory("trasporti", "Trasporti", "expense"),
    MovementCategory("salute", "Salute", "expense"),
    MovementCategory("svago", "Svago", "expense"),
    MovementCategory("imposte", "Imposte", "expense"),
    MovementCategory("altre spese", "Altre spese", "expense"),
    MovementCategory("giroconto", "Giroconto", "neutral"),
    MovementCategory("investimento", "Investimento", "neutral"),
]

_BY_VALUE = {category.value: category for category in MOVEMENT_CATEGORIES}

#: Scritte dal codice, non scelte dall'utente: il giroconto le mette sui due movimenti che
#: crea, e le operazioni di borsa sul movimento di cassa che ne deriva. Stanno qui perche'
#: chi le usa le importi invece di riscriverle.
TRANSFER_CATEGORY = "giroconto"
INVESTMENT_CATEGORY = "investimento"
DIVIDEND_CATEGORY = "dividendo"
INTEREST_CATEGORY = "interessi"


def category_kind(value: str | None) -> CategoryKind:
    """Il tipo di una categoria. Quella sconosciuta e' neutra, e per prudenza.

    Una categoria che non riconosciamo (una riga vecchia, un dato importato) resta fuori
    dai totali invece di entrarci a caso: un'esclusione si nota leggendo l'elenco, una
    somma sbagliata no.
    """
    category = _BY_VALUE.get(str(value or ""))
    return category.kind if category else "neutral"


def is_valid_category(value: str | None) -> bool:
    return str(value or "") in _BY_VALUE
