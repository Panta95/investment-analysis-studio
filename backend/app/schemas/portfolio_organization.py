from typing import Literal

from pydantic import Field, field_validator

from app.schemas.base import BaseModel
from app.schemas.equivalents import EquivalentRef

CategoryId = Literal[
    "equity",
    "bonds",
    "balanced",
    "certificates",
    "diversifiers",
    "commodities",
    "tactical",
    "cash",
]
GROUP_ORDER = [
    "equity",
    "bonds",
    "balanced",
    "certificates",
    "diversifiers",
    "commodities",
    "tactical",
    "cash",
]


class PortfolioCategory(BaseModel):
    id: str
    label: str


CATEGORIES = [
    PortfolioCategory(id="equity", label="Azionario"),
    PortfolioCategory(id="bonds", label="Obbligazionario"),
    # Un fondo misto (azioni e obbligazioni insieme) sta qui intero: la sua
    # ripartizione per classe di attivo la mostra la Composizione.
    PortfolioCategory(id="balanced", label="Bilanciati"),
    # Un certificato paga come un'obbligazione finche' la barriera tiene e perde
    # come il sottostante quando cede: non sta nell'Obbligazionario.
    PortfolioCategory(id="certificates", label="Certificati"),
    PortfolioCategory(id="diversifiers", label="Diversificatori"),
    PortfolioCategory(id="commodities", label="Materie prime"),
    PortfolioCategory(id="tactical", label="Tattico"),
    PortfolioCategory(id="cash", label="Liquidità"),
]


class OrganizationValues(BaseModel):
    assignments: dict[str, CategoryId] = Field(default_factory=dict)
    #: La categoria scelta per un gruppo di strumenti equivalenti, in questo
    #: portafoglio. Vale per tutti i membri, sopra la loro.
    group_assignments: dict[str, CategoryId] = Field(default_factory=dict)
    group_order: list[str] = Field(default_factory=lambda: list(GROUP_ORDER))
    category_sort: Literal["manual", "weight"] = "manual"
    position_sort: Literal["desc", "asc", "name"] = "desc"

    @field_validator("group_order")
    @classmethod
    def validate_order(cls, value):
        # Un ordine salvato prima di una categoria nuova la riceve al suo posto
        # predefinito, dopo la categoria che la precede in GROUP_ORDER.
        if len(set(value)) == len(value) and set(value) < set(GROUP_ORDER):
            value = list(value)
            for category in GROUP_ORDER:
                if category not in value:
                    # Subito dopo la categoria che la precede nel catalogo.
                    before = [
                        c
                        for c in GROUP_ORDER[: GROUP_ORDER.index(category)]
                        if c in value
                    ]
                    anchor = value.index(before[-1]) if before else -1
                    value.insert(anchor + 1, category)
        if sorted(value) != sorted(GROUP_ORDER):
            raise ValueError("L'ordine deve contenere ogni categoria una sola volta.")
        return value


class PortfolioOrganization(OrganizationValues):
    portfolio_id: str
    revision: int = 0
    categories: list[PortfolioCategory] = Field(
        default_factory=lambda: list(CATEGORIES)
    )
    #: La categoria predefinita delle schede che il portafoglio non classifica.
    #: Solo in lettura: salvare l'organizzazione non la rende una scelta.
    default_assignments: dict[str, CategoryId] = Field(default_factory=dict)
    #: I gruppi di strumenti equivalenti dell'utente: per i calcoli ogni gruppo e'
    #: una posizione sola. Solo in lettura, come le tre voci che seguono.
    equivalents: list[EquivalentRef] = Field(default_factory=list)
    #: La categoria che vale per ogni gruppo: la scelta, se no quella su cui i
    #: membri concordano. None se non c'e' una scelta e i membri non concordano.
    group_categories: dict[str, CategoryId | None] = Field(default_factory=dict)
    #: Le categorie diverse dei membri, per i gruppi senza una scelta che le risolva.
    group_conflicts: dict[str, list[CategoryId]] = Field(default_factory=dict)

    def effective(self) -> "PortfolioOrganization":
        """Le categorie che valgono nei calcoli: la scelta, se no la predefinita.

        I membri di un gruppo prendono la categoria del gruppo; senza, restano da
        classificare, perche' la posizione unita non sa in quale categoria stare.
        """
        if not self.default_assignments and not self.equivalents:
            return self
        assignments = {**self.default_assignments, **self.assignments}
        for ref in self.equivalents:
            category = self.group_categories.get(ref.id)
            for card_id in [ref.id, *ref.card_ids]:
                if category:
                    assignments[card_id] = category
                else:
                    assignments.pop(card_id, None)
        return self.model_copy(
            update={"assignments": assignments, "default_assignments": {}}
        )


class OrganizationUpdate(OrganizationValues):
    # Una revisione propria: non modifica la cronologia delle posizioni contabili.
    expected_revision: int = Field(ge=0)
