from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.base import BaseModel
from app.schemas.portfolio_organization import GROUP_ORDER

#: La liquidita' del conto collegato, come voce di un target: non e' una scheda
#: del catalogo, e sta solo nella categoria Liquidita'.
CASH_ID = "liquidita"
CASH_CATEGORY = "cash"

#: I titoli di stato come voce generica: quali comprare lo decide il mercato del
#: momento, non il modello. Sta solo nell'Obbligazionario, e la riempiono le
#: obbligazioni governative e sovranazionali possedute che il target non elenca.
GOVT_ID = "titoli-di-stato"
GOVT_CATEGORY = "bonds"
GOVT_LABEL = "Titoli di stato"

#: Le voci di un target che non sono schede del catalogo.
PLACEHOLDER_IDS = frozenset({CASH_ID, GOVT_ID})


class TargetInstrument(BaseModel):
    card_id: str = Field(min_length=1)
    weight_pct: float = Field(ge=0, le=100)
    #: Banda assoluta, in punti percentuali attorno al target.
    tolerance_pp: float | None = Field(default=None, ge=0, le=100)
    #: Banda relativa, in percentuale del target: 25 su un target del 4% e' ±1 p.p.
    #: Con entrambe vale la piu' stretta.
    tolerance_rel_pct: float | None = Field(default=None, ge=0, le=100)


class TargetCategory(BaseModel):
    category_id: str
    weight_pct: float = Field(ge=0, le=100)
    tolerance_pp: float | None = Field(default=None, ge=0, le=100)
    tolerance_rel_pct: float | None = Field(default=None, ge=0, le=100)
    instruments: list[TargetInstrument] = Field(default_factory=list)


#: Come si misurano le categorie. In capitale sommano a 100 e ogni strumento
#: conta per intero nella sua. In esposizione uno strumento a leva conta per cio'
#: che espone (NTSG: 90 azionario, 60 obbligazionario), le categorie sommano oltre
#: 100 e la differenza e' il finanziamento, che porta la quota a leva.
TargetMeasure = Literal["capital", "exposure"]

#: Il tetto dell'esposizione totale di un target: oltre il triplo del capitale
#: non e' piu' un'allocazione, e' una scommessa.
MAX_EXPOSURE_PCT = 300


class TargetModelValues(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    categories: list[TargetCategory] = Field(min_length=1, max_length=len(GROUP_ORDER))
    measure: TargetMeasure = "capital"
    #: La quota a leva, solo in esposizione: gli strumenti a leva e il peso di
    #: ciascuno dentro la quota (sommano a 100). Vuota, la quota si divide fra
    #: quelli posseduti in proporzione al valore.
    leveraged: list[TargetInstrument] = Field(default_factory=list)
    #: La cifra che il target ripartisce, per leggerne i pesi in euro. Non entra
    #: nei confronti: quelli usano il valore del portafoglio reale.
    target_amount: float | None = Field(default=None, gt=0)

    @field_validator("name", "description")
    @classmethod
    def trim_text(cls, value):
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def validate_tree(self):
        if not self.name:
            raise ValueError("Inserisci il nome del modello.")
        ids = [c.category_id for c in self.categories]
        if len(set(ids)) != len(ids) or not set(ids) <= set(GROUP_ORDER):
            raise ValueError("Categorie principali duplicate o non valide.")
        total = sum(c.weight_pct for c in self.categories)
        if self.measure == "capital":
            if abs(total - 100) > 0.000001:
                raise ValueError("I pesi delle categorie devono sommare al 100%.")
            if self.leveraged:
                raise ValueError(
                    "La quota a leva c'è solo nei target misurati in esposizione."
                )
        elif total < 100 - 0.000001 or total > MAX_EXPOSURE_PCT + 0.000001:
            raise ValueError(
                "In esposizione le categorie sommano almeno al 100% e al massimo "
                f"al {MAX_EXPOSURE_PCT}%: oltre il 100% è la leva."
            )
        if self.leveraged:
            leveraged_total = sum(i.weight_pct for i in self.leveraged)
            if abs(leveraged_total - 100) > 0.000001:
                raise ValueError("I pesi della quota a leva devono sommare al 100%.")
        cards: set[str] = set()
        for item in self.leveraged:
            if item.card_id == CASH_ID:
                raise ValueError("La liquidità del conto non è uno strumento a leva.")
            if item.card_id == GOVT_ID:
                raise ValueError("I titoli di stato non sono uno strumento a leva.")
            if item.card_id in cards:
                raise ValueError(
                    "Uno strumento può comparire una sola volta nel modello."
                )
            cards.add(item.card_id)

        for node in self.categories:
            if sum(i.weight_pct for i in node.instruments) > 100.000001:
                raise ValueError(
                    "Gli strumenti non possono superare il 100% del comparto."
                )
            for item in node.instruments:
                if item.card_id == CASH_ID and node.category_id != CASH_CATEGORY:
                    raise ValueError(
                        "La liquidità del conto sta solo nella categoria Liquidità."
                    )
                if item.card_id == GOVT_ID and node.category_id != GOVT_CATEGORY:
                    raise ValueError(
                        "I titoli di stato stanno solo nella categoria Obbligazionario."
                    )
                if item.card_id in cards:
                    raise ValueError(
                        "Uno strumento può comparire una sola volta nel modello."
                    )
                cards.add(item.card_id)
        return self


class TargetModelUpdate(TargetModelValues):
    expected_revision: int = Field(ge=0)


class LinkedPortfolio(BaseModel):
    id: str
    name: str


class TargetModel(TargetModelValues):
    id: str
    revision: int
    created_at: str
    updated_at: str
    linked_portfolios: list[LinkedPortfolio] = Field(default_factory=list)
    instrument_names: dict[str, str] = Field(default_factory=dict)


#: La riga della quota a leva nel confronto: sta fra le categorie, ma misura il
#: capitale degli strumenti a leva, non un'esposizione.
LEVERAGED_ID = "leveraged"


class ComparisonRow(BaseModel):
    id: str
    kind: Literal["category", "instrument"]
    label: str
    parent_id: str | None = None
    category_id: str | None = None
    market_value: float | None = None
    portfolio_pct: float | None = None
    actual_pct: float | None = None
    denominator: str = "Portafoglio"
    target_pct: float | None = None
    target_portfolio_pct: float | None = None
    tolerance_pp: float | None = None
    tolerance_rel_pct: float | None = None
    #: La banda che vale davvero, in p.p.: la piu' stretta fra assoluta e relativa.
    band_pp: float | None = None
    band_source: Literal["absolute", "relative"] | None = None
    lower_pct: float | None = None
    upper_pct: float | None = None
    drift_pp: float | None = None
    delta_value: float | None = None
    free_pct: float | None = None
    status: Literal[
        "below", "within", "above", "no_band", "no_target", "unavailable", "mismatch"
    ] = "no_target"
    partial: bool = False
    warning: str | None = None
    #: La riga e' la liquidita' del conto, non uno strumento.
    is_cash: bool = False
    #: La riga e' un gruppo di strumenti equivalenti: una posizione, piu' strumenti.
    is_group: bool = False
    #: I nomi dei membri del gruppo, nell'ordine del gruppo.
    members: list[str] = Field(default_factory=list)


class TargetComparison(BaseModel):
    portfolio_id: str
    model_id: str | None = None
    model_name: str | None = None
    model_kind: Literal["categories", "instruments"] | None = None
    model_revision: int | None = None
    measure: TargetMeasure = "capital"
    #: Solo in esposizione: il finanziamento implicito degli strumenti a leva e
    #: l'esposizione totale, attuali e obiettivo, in percentuale del portafoglio.
    #: Esposizione 150 e finanziamento 50 sono la leva 1,5x.
    financing_pct: float | None = None
    target_financing_pct: float | None = None
    exposure_pct: float | None = None
    target_exposure_pct: float | None = None
    #: Strumenti piu' liquidita', se questa entra nei pesi.
    total_market_value: float
    #: Il saldo del conto collegato in euro, e se conta nei pesi.
    cash_value: float | None = None
    cash_included: bool = False
    complete: bool
    rows: list[ComparisonRow]
    warnings: list[str] = Field(default_factory=list)


class ProposalExclusion(BaseModel):
    label: str
    #: Perche' resta fuori: senza prezzo, da classificare.
    reason: Literal["unvalued", "unclassified"]


class TargetProposal(BaseModel):
    """Un obiettivo che parte dalle posizioni di oggi di un portafoglio reale.

    Non e' salvato: categorie e voci con i pesi di oggi, in decimi di punto e
    riportati a 100 a ogni livello; le bande le sceglie l'utente.
    """

    portfolio_id: str
    portfolio_name: str
    market_value: float
    categories: list[TargetCategory]
    #: I nomi delle voci di categorie e strumenti, per mostrarli prima di salvare.
    instrument_names: dict[str, str] = Field(default_factory=dict)
    excluded: list[ProposalExclusion] = Field(default_factory=list)
