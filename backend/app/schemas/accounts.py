from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.base import BaseModel
from app.services.categories import is_valid_category

#: Ogni quanto la banca chiude il conto e accredita gli interessi.
InterestFrequency = Literal["monthly", "quarterly", "semiannual", "annual"]
#: Ogni quanto la banca addebita il bollo; 'none' spegne la stima.
StampDutyPeriod = Literal["none", "quarterly", "semiannual", "annual"]


def _normalize_optional_text(value: str | None) -> str | None:
    """Testo opzionale ripulito: spazi ai bordi via, stringa vuota = None."""
    if value is None:
        return None
    text = value.strip()
    return text or None


def _validate_category(value: str | None) -> str | None:
    """La categoria e' una scelta da un elenco, non testo libero.

    Era testo libero, e con gli anni un campo cosi' diventa 'Spesa', 'spesa' e
    'supermercato': tre categorie diverse per la stessa cosa, e un grafico illeggibile.
    Si valida in ingresso, dove il rimedio costa un messaggio d'errore, invece che in
    lettura, dove costerebbe un'archeologia.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if not is_valid_category(text):
        raise ValueError(f"Categoria non valida: {text}.")
    return text


class BrokerCosts(BaseModel):
    """Quanto costa un eseguito: min(max(fee_pct% x importo, fee_min), fee_max) + fee_fixed.

    Tutto a zero (il default) vuol dire "non l'hai detto": la commissione e' zero e la
    app si comporta come prima, invece di inventare un costo che non conosce.
    """

    fee_fixed: float = Field(default=0, ge=0)
    fee_pct: float = Field(default=0, ge=0, le=100)
    fee_min: float = Field(default=0, ge=0)
    #: None = nessun tetto, che e' diverso da un tetto a zero.
    fee_max: float | None = Field(default=None, ge=0)
    #: Il broker vende frazioni di quota?
    fractional_shares: bool = True

    @model_validator(mode="after")
    def check_ceiling_above_floor(self) -> BrokerCosts:
        if self.fee_max is not None and self.fee_max < self.fee_min:
            raise ValueError(
                "Il massimo della commissione non puo' stare sotto il minimo."
            )
        return self


class AccountCreateRequest(BrokerCosts):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    currency: str = Field(default="EUR", min_length=3, max_length=3)
    opening_balance: float = 0
    # Tasso annuo lordo. None = il conto non rende, ed e' il caso normale.
    interest_rate: float | None = Field(default=None, ge=0, le=100)
    interest_frequency: InterestFrequency | None = None
    interest_tax_rate: float = Field(default=26, ge=0, le=100)
    interest_start_date: dt.date | None = None
    #: Il conto principale, se questo è una sua sezione in un'altra valuta
    #: (il conto multivaluta di un intermediario).
    parent_account_id: str | None = Field(default=None, min_length=1)
    stamp_duty_period: StampDutyPeriod = "none"
    #: Quota fissa annua del conto corrente (34,20 € oltre 5.000 € di giacenza media).
    stamp_duty_fixed: float = Field(default=0, ge=0, le=100000)

    _normalize_text = field_validator("name", "description")(_normalize_optional_text)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.strip().upper()


class AccountUpdateRequest(BrokerCosts):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    opening_balance: float | None = None
    interest_rate: float | None = Field(default=None, ge=0, le=100)
    interest_frequency: InterestFrequency | None = None
    interest_tax_rate: float | None = Field(default=None, ge=0, le=100)
    interest_start_date: dt.date | None = None
    stamp_duty_period: StampDutyPeriod | None = None
    stamp_duty_fixed: float | None = Field(default=None, ge=0, le=100000)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        return value.strip().upper() if value else value


class AccountSummary(BrokerCosts):
    id: str
    name: str
    description: str | None = None
    currency: str = "EUR"
    opening_balance: float = 0
    balance: float = 0
    # Saldo convertito in euro, None se manca il tasso di cambio in cache.
    balance_eur: float | None = None
    interest_rate: float | None = None
    interest_frequency: str | None = None
    interest_tax_rate: float = 26
    interest_start_date: str | None = None
    movement_count: int = 0
    last_movement_date: str | None = None
    linked_portfolio_count: int = 0
    #: Il conto principale di una sezione in valuta; None per un conto principale.
    parent_account_id: str | None = None
    stamp_duty_period: str = "none"
    stamp_duty_fixed: float = 0
    created_at: str
    updated_at: str


class UpcomingCharge(BaseModel):
    """Un addebito atteso sul conto: un'imposta già calcolata o il bollo stimato."""

    kind: Literal["tax", "stamp_duty"]
    label: str
    #: Il giorno atteso dell'addebito (per il bollo una stima).
    date: str
    amount: float
    estimated: bool = False
    detail: str | None = None


class StampDutyEstimate(BaseModel):
    period: str
    start: str
    end: str
    days: int
    securities_value: float
    securities_amount: float
    fixed_amount: float
    amount: float
    expected_date: str


class UpcomingShortfall(BaseModel):
    #: Il primo addebito che il saldo di oggi non copre, e quanto manca a quel giorno.
    date: str
    amount: float


class UpcomingChargesResponse(BaseModel):
    charges: list[UpcomingCharge] = Field(default_factory=list)
    total: float = 0
    balance: float = 0
    shortfall: UpcomingShortfall | None = None
    stamp_duty: StampDutyEstimate | None = None
    #: Il bollo del periodo appena chiuso, se non risulta ancora addebitato.
    previous_stamp_duty: StampDutyEstimate | None = None
    #: Il conto ha uno zainetto con gli addebiti automatici.
    automatic_tax: bool = False


class AccountListResponse(BaseModel):
    results: list[AccountSummary]
    total: int
    # Somma dei saldi convertiti in euro: esclude i conti senza tasso di cambio.
    total_balance: float = 0
    warnings: list[str] = Field(default_factory=list)


class MovementCreateRequest(BaseModel):
    movement_date: dt.date
    # Importo con segno: positivo = entrata, negativo = uscita. E' sempre il NETTO
    # che tocca il conto: e' quello che fa il saldo.
    amount: float
    # Ritenuta gia' trattenuta alla fonte (interessi, dividendi). Non esce dal conto:
    # non ci e' mai entrata. Serve a sapere quanto era il lordo.
    tax: float = Field(default=0, ge=0)
    category: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("amount")
    @classmethod
    def reject_zero(cls, value: float) -> float:
        if value == 0:
            raise ValueError("L'importo del movimento non può essere zero.")
        return value

    @field_validator("category")
    @classmethod
    def validate_category(cls, value: str | None) -> str | None:
        return _validate_category(value)

    _normalize_text = field_validator("description")(_normalize_optional_text)


class MovementUpdateRequest(BaseModel):
    movement_date: dt.date | None = None
    amount: float | None = None
    tax: float | None = Field(default=None, ge=0)
    category: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("amount")
    @classmethod
    def reject_zero(cls, value: float | None) -> float | None:
        if value == 0:
            raise ValueError("L'importo del movimento non può essere zero.")
        return value

    @field_validator("category")
    @classmethod
    def validate_category(cls, value: str | None) -> str | None:
        return _validate_category(value)


class Movement(BaseModel):
    id: str
    account_id: str
    movement_date: str
    amount: float
    tax: float = 0
    tax_settlement_id: str | None = None
    tax_wallet_id: str | None = None
    tax_wallet_name: str | None = None
    #: Lordo derivato (amount + tax): non e' una colonna, e non deve diventarlo.
    gross: float = 0
    category: str | None = None
    description: str | None = None
    # Valorizzati solo per i movimenti derivati dalle operazioni di portafoglio.
    transaction_id: str | None = None
    portfolio_id: str | None = None
    portfolio_name: str | None = None
    transfer_group: str | None = None
    #: L'altro conto di un giroconto.
    transfer_account_id: str | None = None
    transfer_account_name: str | None = None
    #: Saldo del conto dopo questo movimento, derivato: c'e' solo nell'elenco.
    balance_after: float | None = None
    created_at: str
    updated_at: str


class BalancePoint(BaseModel):
    date: str
    balance: float


class BalanceHistoryResponse(BaseModel):
    """Il saldo a fine giornata nei giorni con movimenti: una linea a gradini."""

    currency: str = "EUR"
    points: list[BalancePoint] = Field(default_factory=list)


class MovementCategoryItem(BaseModel):
    value: str
    label: str
    #: income / expense / neutral. E' cio' che decide se il movimento entra nei totali.
    kind: str


class MovementCategoryListResponse(BaseModel):
    results: list[MovementCategoryItem]
    total: int


# ---------------------------------------------------------------- interessi


class InterestSuggestion(BaseModel):
    """Interesse maturato su un periodo gia' chiuso, da confermare o ignorare."""

    account_id: str
    account_name: str | None = None
    currency: str = "EUR"
    period_start: str
    period_end: str
    days: int
    #: Da dove esce il numero. Senza, l'importo proposto sarebbe un oracolo: con questa
    #: e il tasso, chiunque puo' rifare il conto a mano e verificarlo.
    average_balance: float
    annual_rate: float
    gross_amount: float
    tax_rate: float
    tax_amount: float
    net_amount: float


class InterestSuggestionsResponse(BaseModel):
    results: list[InterestSuggestion]
    total: int


class InterestDismissRequest(BaseModel):
    period_end: dt.date


# ---------------------------------------------------------------- flussi di cassa


class CategoryFlow(BaseModel):
    category: str | None = None
    label: str
    kind: str
    #: Sempre positivo: e' un valore, non un flusso. Il verso lo dice 'kind'.
    total: float = 0
    movement_count: int = 0
    #: Quota sul totale del proprio verso: e' cio' che la torta disegna.
    share_pct: float = 0


class MonthlyFlow(BaseModel):
    #: "2026-07"
    month: str
    income: float = 0
    #: Positivo.
    expense: float = 0
    #: Quanto e' rimasto: entrate meno uscite. E' il numero che dice se stai mettendo
    #: da parte, ed e' l'unica ragione per cui questo grafico esiste.
    net: float = 0


class CashflowOverview(BaseModel):
    date_from: str
    date_to: str
    income: float = 0
    expense: float = 0
    net: float = 0
    expense_by_category: list[CategoryFlow] = Field(default_factory=list)
    income_by_category: list[CategoryFlow] = Field(default_factory=list)
    months: list[MonthlyFlow] = Field(default_factory=list)
    #: Liquidita' complessiva dei conti, oggi.
    accounts_total_balance: float = 0
    warnings: list[str] = Field(default_factory=list)


class NegativeBalance(BaseModel):
    """Il primo momento in cui il saldo del conto va sotto zero."""

    movement_date: str
    balance: float


class MovementListResponse(BaseModel):
    results: list[Movement]
    total: int
    balance: float = 0
    #: Calcolato su tutti i movimenti, non solo su quelli filtrati.
    first_negative: NegativeBalance | None = None


class TransferRequest(BaseModel):
    from_account_id: str = Field(min_length=1)
    to_account_id: str = Field(min_length=1)
    movement_date: dt.date
    #: Quanto esce dal conto di origine, nella sua valuta.
    amount: float = Field(gt=0)
    #: Quanto entra nel conto di destinazione, nella sua valuta: serve (e vale)
    #: solo fra conti in valute diverse, dove è la conversione della banca.
    target_amount: float | None = Field(default=None, gt=0)
    description: str | None = Field(default=None, max_length=2000)


class TransferResponse(BaseModel):
    transfer_group: str
    movements: list[Movement]


class CurrencyHoldingYear(BaseModel):
    """Un anno della verifica sulla giacenza in valuta (art. 67 c. 1-ter TUIR)."""

    year: int
    #: Il cambio di inizio anno usato, euro per unità di valuta.
    rates: dict[str, float] = Field(default_factory=dict)
    #: Valute senza cambio di inizio anno: l'anno non si può verificare.
    missing_rates: list[str] = Field(default_factory=list)
    peak_eur: float = 0
    peak_date: str | None = None
    longest_run_days: int = 0
    exceeded: bool = False
    #: Il primo tratto di sette giorni lavorativi sopra soglia: inizio e settimo giorno.
    exceeded_from: str | None = None
    exceeded_on: str | None = None


class CurrencyHoldingResponse(BaseModel):
    threshold_eur: float
    required_days: int
    accounts: list[str] = Field(default_factory=list)
    years: list[CurrencyHoldingYear] = Field(default_factory=list)
