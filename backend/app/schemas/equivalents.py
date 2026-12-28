"""Gruppi di strumenti equivalenti: piu' schede che valgono come una posizione sola.

Due ETF dello stesso indice di gestori diversi, comprati quando conveniva l'uno o
l'altro, restano due strumenti per la contabilita' e il fisco. Per pianificare e
ribilanciare sono una posizione: il target ne fissa il peso una volta, e quale
membro comprare o vendere si sceglie al momento.
"""

from pydantic import Field, field_validator

from app.schemas.base import BaseModel

#: Gli id dei gruppi stanno dove sta l'id di una scheda (target, confronto,
#: ribilanciamento): il prefisso li distingue. Le schede hanno uuid4, senza ':'.
GROUP_PREFIX = "equivalenti:"
MAX_MEMBERS = 20


def is_group_id(value: str | None) -> bool:
    return bool(value) and str(value).startswith(GROUP_PREFIX)


class EquivalentGroupValues(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    #: In ordine: il primo e' il ripiego quando non c'e' altro criterio di scelta.
    card_ids: list[str] = Field(min_length=2, max_length=MAX_MEMBERS)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Inserisci il nome del gruppo.")
        return value

    @field_validator("card_ids")
    @classmethod
    def distinct_cards(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Uno strumento compare due volte nel gruppo.")
        return value


class EquivalentGroupUpdate(EquivalentGroupValues):
    expected_revision: int = Field(ge=0)


class MemberHolding(BaseModel):
    """Quanto se ne possiede oggi in un portafoglio reale (nominale, per un'obbligazione)."""

    portfolio_id: str
    portfolio_name: str
    quantity: float


class EquivalentMember(BaseModel):
    card_id: str
    name: str | None = None
    isin: str | None = None
    instrument_type: str | None = None
    currency: str | None = None
    #: I portafogli reali che lo contengono oggi; vuoto se non lo possiedi.
    holdings: list[MemberHolding] = Field(default_factory=list)


class LinkedTarget(BaseModel):
    id: str
    name: str
    #: Dove conta il gruppo nel target: la categoria ("leveraged" per la quota a
    #: leva) e il peso dentro di essa, alla prima voce che lo nomina.
    category_id: str | None = None
    weight_pct: float | None = None
    #: Il membro che il target nomina al posto del gruppo, se non nomina il gruppo.
    via_card_id: str | None = None


class EquivalentGroup(BaseModel):
    id: str
    name: str
    revision: int
    created_at: str
    updated_at: str
    members: list[EquivalentMember]
    #: I target che usano il gruppo, direttamente o tramite un suo membro.
    targets: list[LinkedTarget] = Field(default_factory=list)
    #: Solo nella risposta a un salvataggio: cio' che il cambio ha toccato altrove.
    warnings: list[str] = Field(default_factory=list)


class EquivalentRef(BaseModel):
    """Il gruppo nella forma che serve ai calcoli: chi ne fa parte, e come si chiama."""

    id: str
    name: str
    card_ids: list[str]
