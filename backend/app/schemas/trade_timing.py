"""Prezzo di uno strumento con sopra, marcate, le proprie operazioni.

Tutti i prezzi di questo modulo sono nella *valuta della scheda*, non in euro:
sono gli stessi numeri che l'utente ha digitato quando ha registrato l'acquisto,
e la serie storica in cache e' espressa nella stessa unita'. Il costo di carico
in euro (quello della tabella posizioni) vive altrove e non va mescolato qui:
lo muove anche il cambio, che con il prezzo dello strumento non c'entra.
"""

from __future__ import annotations

from pydantic import Field

from app.schemas.base import BaseModel


class PricePoint(BaseModel):
    date: str
    #: Quotazione di chiusura, in valuta della scheda. Per le obbligazioni e' il
    #: corso, cioe' la percentuale del nominale.
    price: float


class AvgCostPoint(BaseModel):
    date: str
    #: Prezzo medio di carico in vigore quel giorno, in valuta della scheda.
    #: None prima del primo acquisto: una media di niente non esiste.
    price: float | None = None


class TradeMarker(BaseModel):
    id: str
    portfolio_id: str
    portfolio_name: str | None = None
    date: str
    #: 'buy' | 'sell' | 'redemption' | 'transfer_in'
    type: str
    #: Quantita' e prezzo rettificati per gli split, cioe' in quote di oggi:
    #: e' l'unico modo perche' il pallino cada sulla serie storica, che dagli
    #: split e' gia' rettificata.
    quantity: float
    price: float
    #: Controvalore in valuta della scheda (per le obbligazioni il corso e' gia'
    #: riportato a nominale). E' cio' che decide l'area del pallino.
    amount: float
    #: Rendimento di questo singolo lotto alla quotazione di oggi. None se non
    #: c'e' un prezzo corrente.
    lot_return_pct: float | None = None


class DividendMarker(BaseModel):
    date: str
    #: Importo lordo nella valuta della scheda.
    amount: float | None = None
    amount_eur: float


class SplitMarker(BaseModel):
    date: str
    ratio: float


class TradeTimingSummary(BaseModel):
    quantity: float = 0.0
    #: Prezzo medio di carico finale, in valuta della scheda, commissioni escluse.
    avg_cost: float | None = None
    invested: float | None = None
    market_value: float | None = None
    unrealized_pct: float | None = None
    #: Media semplice delle quotazioni fra il primo e l'ultimo acquisto: e' quanto
    #: avrebbe pagato in media chi avesse comprato a caso, o a intervalli regolari,
    #: nella stessa finestra.
    period_avg_price: float | None = None
    #: Quanto il proprio prezzo medio sta sotto quella media, in percentuale.
    #: Positivo = hai comprato meglio di un versamento cieco. E' un indicatore,
    #: non un giudizio: con un solo acquisto non significa niente, e infatti in
    #: quel caso resta None.
    timing_edge_pct: float | None = None


class TradeTimingResponse(BaseModel):
    card_id: str
    card_name: str | None = None
    #: La valuta in cui sono espressi i numeri di *questa* risposta: quella della
    #: scheda, oppure EUR se e' stata chiesta la vista in euro.
    currency: str = "EUR"
    #: La valuta della scheda, sempre. Serve a sapere se la vista in euro ha senso:
    #: per una scheda gia' in euro le due curve coinciderebbero.
    native_currency: str = "EUR"
    instrument_type: str | None = None
    #: Presente solo se il grafico e' ristretto a un portafoglio.
    portfolio_id: str | None = None
    last_price: float | None = None
    last_date: str | None = None
    prices: list[PricePoint] = Field(default_factory=list)
    avg_cost: list[AvgCostPoint] = Field(default_factory=list)
    trades: list[TradeMarker] = Field(default_factory=list)
    dividends: list[DividendMarker] = Field(default_factory=list)
    splits: list[SplitMarker] = Field(default_factory=list)
    summary: TradeTimingSummary = Field(default_factory=TradeTimingSummary)
    #: La prima operazione con quantita' (acquisto, vendita...), anche fuori
    #: finestra. Il grafico la usa per offrire il periodo "Operazioni"; None se
    #: sullo strumento non se ne sono mai fatte.
    first_trade_date: str | None = None
    warnings: list[str] = Field(default_factory=list)
