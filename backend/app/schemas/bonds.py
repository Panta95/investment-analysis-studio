"""Rendimento di un'obbligazione in portafoglio e vendita simulata."""

from datetime import date

from pydantic import Field

from app.schemas.base import BaseModel


class BondYields(BaseModel):
    settlement_date: str
    #: Annui composti, in frazione.
    gross: float
    net: float | None = None
    net_without_gain_tax: float | None = None
    modified_duration: float


class BondPurchaseYield(BaseModel):
    transaction_id: str
    trade_date: str
    quantity: float
    price: float
    yields: BondYields | None = None


class BondAnalysis(BaseModel):
    card_id: str
    quantity: float
    tax_rate: float
    purchases: list[BondPurchaseYield]
    #: Il netto a scadenza degli acquisti ancora in carico, insieme.
    position_net_yield: float | None = None
    current_price: float | None = None
    current_price_date: str | None = None
    #: Comprando oggi all'ultimo prezzo.
    current: BondYields | None = None
    warnings: list[str] = Field(default_factory=list)


class BondSaleRequest(BaseModel):
    quantity: float = Field(gt=0)
    price: float = Field(gt=0)
    trade_date: date
    fees: float = Field(default=0, ge=0)


class BondHold(BaseModel):
    maturity_date: str
    coupons: int
    coupons_net: float
    redemption: float
    fiscal_result: float
    net_cash: float
    #: Il netto annuo di chi comprasse al prezzo di vendita: è quanto si
    #: rinuncia vendendo.
    net_yield_given_up: BondYields | None = None


class BondWalletOutcome(BaseModel):
    wallet_id: str
    error: str | None = None
    totals: dict[str, float] | None = None
    incomplete: bool = False


class BondSalePreview(BaseModel):
    card_id: str
    trade_date: str
    settlement_date: str
    quantity: float
    price: float
    proceeds: float
    fees: float
    cost_basis: float
    accrued: float
    accrued_tax: float
    #: Scarto di emissione maturato nel possesso; None se non si sa.
    issue_discount: float | None = None
    issue_discount_tax: float
    #: Positivo plusvalenza, negativo minusvalenza.
    fiscal_result: float
    gain_tax: float
    loss_carried: float
    loss_weight: float
    tax_rate: float
    net_cash: float
    break_even_price: float
    hold: BondHold | None = None
    wallet: BondWalletOutcome | None = None
    warnings: list[str] = Field(default_factory=list)
