from datetime import date
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.base import BaseModel
from app.schemas.portfolio_organization import CategoryId
from app.schemas.target_models import TargetMeasure


class StateRowInput(BaseModel):
    card_id: str = Field(min_length=1)
    #: Quote possedute; per un'obbligazione il nominale.
    quantity: float = Field(gt=0)
    #: La categoria in questo stato; None = quella predefinita della scheda.
    category_id: CategoryId | None = None


class PortfolioStateValues(BaseModel):
    as_of: date
    note: str | None = Field(default=None, max_length=2000)
    #: Liquidita' disponibile, in euro.
    cash: float = Field(default=0, ge=0)
    rows: list[StateRowInput] = Field(default_factory=list, max_length=200)

    @field_validator("note")
    @classmethod
    def trim_note(cls, value):
        value = value.strip() if value is not None else None
        return value or None

    @model_validator(mode="after")
    def unique_cards(self):
        cards = [row.card_id for row in self.rows]
        if len(set(cards)) != len(cards):
            raise ValueError("Uno strumento può comparire una sola volta nello stato.")
        return self


class PortfolioStateUpdate(PortfolioStateValues):
    expected_revision: int = Field(ge=0)


class StateRow(BaseModel):
    card_id: str
    card_name: str
    isin: str | None = None
    instrument_type: str | None = None
    currency: str | None = None
    quantity: float
    #: Prezzo nella valuta dello strumento; per un'obbligazione il corso.
    price: float | None = None
    price_date: str | None = None
    price_is_live: bool = False
    #: Valore in euro di una quota (di un'unita' di nominale).
    unit_value: float | None = None
    market_value: float | None = None
    warning: str | None = None
    #: La categoria scelta per la riga e, se manca, quella predefinita della scheda.
    category_id: CategoryId | None = None
    default_category: CategoryId | None = None
    #: Lo stesso alla data dello stato: la chiusura e il cambio noti quel giorno.
    as_of_price: float | None = None
    as_of_price_date: str | None = None
    as_of_market_value: float | None = None
    as_of_warning: str | None = None


class PortfolioState(BaseModel):
    id: str
    as_of: str
    note: str | None = None
    cash: float
    revision: int
    created_at: str
    updated_at: str
    rows: list[StateRow]
    #: Strumenti piu' liquidita' ai prezzi di oggi; None se ne manca uno.
    total_value: float | None = None
    instruments_value: float | None = None
    complete: bool
    #: Strumenti piu' liquidita' ai prezzi della data dello stato; None se ne manca uno.
    as_of_total_value: float | None = None
    as_of_instruments_value: float | None = None
    as_of_complete: bool = False


Cadence = Literal["weekly", "biweekly", "monthly", "bimonthly", "quarterly"]
#: Un piano oltre dieci anni non e' un passaggio fra due portafogli.
MAX_PLAN_MONTHS = 120


class PlanSchedule(BaseModel):
    #: 0: tutto alla data di inizio.
    months: int = Field(ge=0, le=MAX_PLAN_MONTHS)
    cadence: Cadence = "monthly"


Side = Literal["buy", "sell", "hold"]


class PlanRow(BaseModel):
    card_id: str
    label: str
    isin: str | None = None
    #: La voce Titoli di stato: si compra in euro, il titolo lo sceglie il mercato.
    is_placeholder: bool = False
    in_target: bool
    current_quantity: float | None = None
    current_value: float
    current_pct: float
    target_pct: float
    target_value: float
    delta_value: float
    side: Side
    #: Quantita' da comprare o vendere in tutto; None se non si sa tradurre in quote.
    quantity: float | None = None
    unit_value: float | None = None
    #: Controvalore stimato di cio' che si esegue, positivo in entrambi i versi.
    trade_value: float
    #: Cio' che l'arrotondamento lascia fra target e operazioni, in euro.
    residual: float
    full_exit: bool = False
    final_quantity: float | None = None
    final_value: float
    final_pct: float
    #: Il gruppo di strumenti equivalenti di cui la riga fa parte.
    group_id: str | None = None
    #: La categoria in cui la riga pesa: quella del target, se no quella dello stato
    #: o la predefinita della scheda; None se non ne ha una.
    category_id: str | None = None


class PlanGroup(BaseModel):
    """Un gruppo di equivalenti nel piano: il target lo pesa come una posizione, e
    le operazioni vanno sui membri."""

    id: str
    name: str
    card_ids: list[str]
    #: I nomi dei membri, nello stesso ordine.
    card_names: list[str]
    #: Cosa fa il piano sul gruppo, nel complesso.
    side: Side
    #: Il membro su cui va l'acquisto: scelto, se no il piu' posseduto, se no il primo.
    buy_card_id: str | None = None
    #: Il membro scelto da cui vendere per primo; il resto si vende in proporzione.
    sell_card_id: str | None = None


class PlanOrder(BaseModel):
    card_id: str
    label: str
    side: Literal["buy", "sell"]
    quantity: float | None = None
    amount: float


class PlanStep(BaseModel):
    index: int
    date: str
    orders: list[PlanOrder]
    sells: float
    buys: float
    #: Liquidita' dopo le operazioni della data.
    cash_after: float


class TransitionPlan(BaseModel):
    state_id: str
    as_of: str
    model_id: str
    model_name: str
    #: Un target per categorie o un modello di Modelli (a pesi).
    model_kind: Literal["categories", "instruments"] = "categories"
    measure: TargetMeasure
    start_date: str
    contribution: float
    buys: PlanSchedule
    sells: PlanSchedule
    instruments_value: float
    cash_before: float
    #: Strumenti, liquidita' e versamento: cio' che il target si divide.
    total: float
    rows: list[PlanRow]
    steps: list[PlanStep]
    total_sell: float
    total_buy: float
    cash_after: float
    #: Il peso della liquidita' nel target, in % del totale.
    cash_target_pct: float = 0.0
    #: Il saldo piu' basso lungo il piano, e quando: negativo vuol dire che gli
    #: acquisti arrivano prima delle vendite che li pagano.
    min_cash: float
    min_cash_date: str | None = None
    groups: list[PlanGroup] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
