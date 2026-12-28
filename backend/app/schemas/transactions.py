from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.accounts import AccountSummary
from app.schemas.base import BaseModel
from app.schemas.fiscal_display import FiscalDisplayEvent
from app.schemas.portfolio import PortfolioComposition

#: 'split' non muove denaro: moltiplica le quote. 'transfer_in' porta dentro un
#: titolo gia' posseduto altrove con il suo costo di carico storico.
#: 'redemption' e' il rimborso a scadenza (obbligazioni, ETF a scadenza): nei
#: conti e' una vendita al prezzo di rimborso, ma nel registro va detto con il
#: suo nome -- prima si registrava come "vendita di rimborso", e il registro
#: mentiva sul tipo.
TransactionType = Literal[
    "buy", "sell", "redemption", "dividend", "split", "transfer_in"
]


class TransactionCreateRequest(BaseModel):
    card_id: str = Field(min_length=1)
    type: TransactionType
    trade_date: dt.date
    # Acquisti, vendite e trasferimenti: quantita' e prezzo unitario (per le
    # obbligazioni il prezzo e' il corso, es. 98.75; per un trasferimento e' il
    # costo di carico storico). Dividendi/cedole: 'amount', il lordo incassato.
    # Split: 'split_ratio', il rapporto (4 per un 4:1, 0.1 per un raggruppamento
    # 1:10). Prezzo e importo sono nella valuta della scheda, mai in euro.
    quantity: float | None = Field(default=None, gt=0)
    price: float | None = Field(default=None, gt=0)
    amount: float | None = Field(default=None, gt=0)
    split_ratio: float | None = Field(default=None, gt=0)
    # Rateo di regolamento firmato, nella valuta del titolo. Le contabili possono
    # includere le rettifiche fiscali sul disaggio: il netto può essere negativo.
    # Muove la cassa e resta distinto da prezzo e commissioni.
    accrued_interest: float = Field(default=0, allow_inf_nan=False)
    # Commissioni e imposte hanno una valuta propria, perche' il broker non le
    # addebita per forza nella valuta del titolo: 'EUR' oppure la valuta della
    # scheda (il servizio rifiuta il resto).
    fees: float = Field(default=0, ge=0)
    fees_currency: str = Field(default="EUR", min_length=3, max_length=3)
    tax: float = Field(default=0, ge=0)
    tax_source: Literal["unknown", "document", "manual", "legacy"] = "unknown"
    tax_currency: str = Field(default="EUR", min_length=3, max_length=3)
    fx_rate: float = Field(default=1, gt=0)
    # In che valuta si muove la liquidità: 'EUR' (il broker converte e addebita
    # il conto in euro) o la valuta della scheda, sulla sezione in valuta del
    # conto collegato.
    settlement_currency: str = Field(default="EUR", min_length=3, max_length=3)
    # La fiscalità di un fondo come la scrive la contabile della banca, per le
    # vendite e i proventi: il LIE (quota imponibile del provento, in
    # percentuale) e la minus che il rimborso ha generato, in euro. Lo zainetto
    # li usa al posto del profilo della scheda; None quando non c'è documento.
    taxable_share: float | None = Field(default=None, ge=0, le=100)
    generated_loss: float | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=2000)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text or None

    @field_validator("fees_currency", "tax_currency", "settlement_currency")
    @classmethod
    def normalize_money_currency(cls, value: str) -> str:
        return value.strip().upper()


class TransactionUpdateRequest(BaseModel):
    card_id: str | None = Field(default=None, min_length=1)
    type: TransactionType | None = None
    trade_date: dt.date | None = None
    quantity: float | None = Field(default=None, gt=0)
    price: float | None = Field(default=None, gt=0)
    amount: float | None = Field(default=None, gt=0)
    split_ratio: float | None = Field(default=None, gt=0)
    accrued_interest: float | None = Field(default=None, allow_inf_nan=False)
    fees: float | None = Field(default=None, ge=0)
    fees_currency: str | None = Field(default=None, min_length=3, max_length=3)
    tax: float | None = Field(default=None, ge=0)
    tax_source: Literal["unknown", "document", "manual", "legacy"] | None = None
    tax_currency: str | None = Field(default=None, min_length=3, max_length=3)
    fx_rate: float | None = Field(default=None, gt=0)
    settlement_currency: str | None = Field(default=None, min_length=3, max_length=3)
    taxable_share: float | None = Field(default=None, ge=0, le=100)
    generated_loss: float | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=2000)

    @field_validator("fees_currency", "tax_currency", "settlement_currency")
    @classmethod
    def normalize_money_currency(cls, value: str | None) -> str | None:
        return value.strip().upper() if value is not None else None


class Transaction(BaseModel):
    original_listing: dict | None = None
    id: str
    portfolio_id: str
    card_id: str
    card_name: str | None = None
    isin: str | None = None
    canonical_symbol: str | None = None
    instrument_type: str | None = None
    currency: str | None = None
    type: TransactionType
    trade_date: str
    quantity: float | None = None
    price: float | None = None
    amount: float | None = None
    split_ratio: float | None = None
    accrued_interest: float = 0
    fees: float = 0
    fees_currency: str = "EUR"
    tax: float = 0
    tax_source: str = "legacy"
    fiscal: FiscalDisplayEvent | None = None
    tax_currency: str = "EUR"
    fx_rate: float = 1
    #: Commissioni, imposte e rateo gia' portati in euro: il frontend li somma e
    #: li confronta con il flusso senza dover rifare la conversione.
    fees_eur: float = 0
    tax_eur: float = 0
    accrued_interest_eur: float = 0
    amount_eur: float
    #: La valuta in cui si è mossa la liquidità e il flusso in quella valuta
    #: (None quando è l'euro: allora il flusso è amount_eur).
    settlement_currency: str = "EUR"
    settlement_amount: float | None = None
    #: LIE e minus generata dalla contabile del fondo (vendite e proventi).
    taxable_share: float | None = None
    generated_loss: float | None = None
    note: str | None = None
    created_at: str
    updated_at: str


class TransactionListResponse(BaseModel):
    results: list[Transaction]
    total: int


class CouponSuggestion(BaseModel):
    """Cedola attesa di un'obbligazione in portafoglio, da approvare o ignorare."""

    card_id: str
    card_name: str | None = None
    isin: str | None = None
    coupon_date: str
    quantity: float  # nominale detenuto alla data cedola
    coupon_rate: float  # tasso annuo %
    coupon_frequency: str = "annual"
    gross_amount: float
    suggested_tax_rate: float = 26.0
    net_amount: float


class CouponSuggestionsResponse(BaseModel):
    results: list[CouponSuggestion]
    total: int


class AccruedInterestPreview(BaseModel):
    """Il rateo proposto per un'operazione, prima di registrarla.

    Il periodo cedolare e i giorni maturati viaggiano col numero: senza, chi lo
    legge non ha modo di dire se e' plausibile, e un campo precompilato che non
    si puo' controllare e' peggio di uno vuoto.
    """

    card_id: str
    quantity: float
    #: Nella valuta della scheda, come il prezzo.
    amount: float
    period_start: str
    period_end: str
    days_accrued: int
    #: La data di regolamento, a cui il rateo e' conteggiato: non quella
    #: dell'ordine, che e' il giorno prima.
    value_date: str
    day_count_convention: str
    warnings: list[str] = Field(default_factory=list)


class CouponDismissRequest(BaseModel):
    card_id: str = Field(min_length=1)
    coupon_date: dt.date


PriceKind = Literal["quote", "nav", "close", "manual"]


class PriceReplaced(BaseModel):
    provider: str
    trade_date: str


class PositionPerformance(BaseModel):
    card_id: str
    card_name: str | None = None
    isin: str | None = None
    canonical_symbol: str | None = None
    instrument_type: str | None = None
    currency: str | None = None
    #: Taglio minimo negoziabile: le obbligazioni si comprano a multipli del loro lotto.
    #: None = non dichiarato sulla scheda, e allora non si arrotonda.
    min_lot: float | None = None
    quantity: float = 0
    avg_cost: float | None = None  # carico residuo per quota, in EUR
    #: Prezzo medio di carico nella valuta e nell'unita' di last_price (per cento
    #: del nominale sulle obbligazioni), commissioni comprese: i due si confrontano.
    avg_price: float | None = None
    cost_basis: float = 0  # carico residuo in EUR
    last_price: float | None = None
    price_date: str | None = None
    #: Il prezzo mostrato e' una quotazione della seduta di oggi, non ancora una
    #: chiusura, e chi legge deve poterlo dire. price_date resta il giorno di
    #: mercato: una quotazione di un titolo fermo porta la data dell'ultimo scambio.
    price_is_live: bool = False
    #: Per una quotazione: l'orario di mercato dello scambio (ISO, UTC), se il
    #: provider lo dice. Una chiusura ha solo la data, e qui resta vuoto.
    price_quoted_at: str | None = None
    #: Per una quotazione senza orario di mercato: quando e' stata letta.
    price_fetched_at: str | None = None
    #: Da dove viene il prezzo: morningstar, yahoo, borsaitaliana o manual.
    price_provider: str | None = None
    #: Che prezzo e': 'quote' (quotazione corrente: price_is_live dice se di
    #: oggi), 'nav' (NAV del fondo), 'close' (chiusura di borsa) o 'manual'.
    price_kind: PriceKind | None = None
    #: Quando l'app ha controllato la fonte l'ultima volta, andata a buon fine:
    #: dice se un prezzo vecchio e' il migliore che la fonte abbia o se nessuno
    #: l'ha chiesto. Per una quotazione e' l'ora della lettura.
    price_checked_at: str | None = None
    #: La fonte principale, quando e' ferma da oltre PEER_LAG_DAYS e il prezzo
    #: viene da un'altra.
    price_replaces: PriceReplaced | None = None
    #: Giorno del cambio usato per il controvalore in euro; None in euro.
    fx_rate_date: str | None = None
    #: Di quanti giorni il prezzo e' indietro rispetto agli altri titoli del portafoglio.
    #: Valorizzato solo quando il ritardo e' sospetto: gli altri quotano, questo no.
    price_lag_days: int | None = None
    #: Quanti giorni ha la composizione di questo fondo. Come sopra: valorizzato
    #: solo quando e' tanta da doverlo dire (soglia in snapshot_freshness), cosi'
    #: chi conta le cose da fare non deve ri-derivare il giudizio.
    holdings_age_days: int | None = None
    market_value: float | None = None
    unrealized_pnl: float | None = None
    unrealized_pnl_pct: float | None = None
    realized_pnl: float = 0
    #: Proventi incassati: cedole e dividendi insieme.
    dividends: float = 0
    #: La parte di 'dividends' che viene da obbligazioni e certificati: cedole.
    #: Il resto sono dividendi. Il rateo anticipato si sconta da qui.
    coupons: float = 0
    #: Rateo netto anticipato: pagato agli acquisti meno incassato alle vendite.
    #: E' interesse, non capitale, e si compensa con le cedole -- l'interesse del
    #: periodo e' 'dividends' meno questo. Resta una voce sua: netto sarebbe un
    #: numero solo, ma la prima cedola sembrerebbe rendere meno senza dire perche'.
    accrued_interest: float = 0
    taxes_paid: float = 0
    warnings: list[str] = Field(default_factory=list)


class PerformanceTotals(BaseModel):
    realized_pnl_gross: float = 0
    taxes_accrued: float = 0
    taxes_paid: float = 0
    taxes_pending: float = 0
    cost_basis: float = 0
    market_value: float | None = None
    unrealized_pnl: float | None = None
    unrealized_pnl_pct: float | None = None
    realized_pnl: float = 0
    dividends: float = 0  # cedole e dividendi insieme
    coupons: float = 0  # la parte di 'dividends' che sono cedole
    accrued_interest: float = 0  # rateo netto anticipato, da scontare alle cedole
    #: non realizzato + realizzato + cedole - rateo anticipato
    total_pnl: float | None = None
    invested: float = 0  # somma dei flussi negativi (acquisti, commissioni)


class PriceSourceCount(BaseModel):
    provider: str
    kind: PriceKind
    #: Per le quotazioni: se sono della seduta di oggi.
    is_live: bool = False
    count: int


class LaggingPrice(BaseModel):
    card_id: str
    name: str | None = None
    price_date: str
    provider: str | None = None


class PricesAsOf(BaseModel):
    """A che prezzi e' valorizzato un insieme di posizioni aperte.

    Un controvalore senza data non si sa leggere: alle 17:35 puo' essere fatto
    di quotazioni di adesso, di chiusure di ieri e di un NAV di tre giorni fa.
    """

    #: Il giorno di mercato del prezzo piu' recente e di quello piu' vecchio.
    latest_date: str
    oldest_date: str
    #: L'orario di mercato piu' recente fra le quotazioni del giorno piu'
    #: recente; in mancanza, quando sono state lette (latest_is_read_time).
    latest_time: str | None = None
    latest_is_read_time: bool = False
    #: Quante posizioni sono valorizzate con una quotazione della seduta di
    #: oggi e quante con una chiusura (o una quotazione di un giorno passato).
    live_count: int = 0
    close_count: int = 0
    #: Posizioni con il prezzo rimasto indietro rispetto alle altre.
    lagging_count: int = 0
    #: Fondi con una composizione (sottostanti) vecchia da doverlo dire.
    holdings_stale_count: int = 0
    #: Il giorno del cambio usato per ogni valuta diversa dall'euro.
    fx_dates: dict[str, str] = Field(default_factory=dict)
    #: Quante posizioni per fonte e tipo di prezzo, dalla piu' frequente.
    sources: list[PriceSourceCount] = Field(default_factory=list)
    #: L'ultimo controllo riuscito delle fonti di queste posizioni (vedi
    #: PositionPerformance.price_checked_at), e il piu' vecchio fra loro.
    checked_at: str | None = None
    oldest_checked_at: str | None = None
    #: Le posizioni con il prezzo rimasto indietro, per nome.
    lagging: list[LaggingPrice] = Field(default_factory=list)


class CashCurrency(BaseModel):
    """La liquidita' del conto in una valuta: saldo nella valuta e in euro."""

    currency: str
    balance: float
    value_eur: float | None = None


class PortfolioPerformance(BaseModel):
    portfolio_id: str
    name: str
    account_id: str | None = None
    account_name: str | None = None
    account_balance: float | None = None
    #: La liquidita' del conto in euro, se il conto e' di questo portafoglio soltanto.
    cash_value: float | None = None
    #: Il conto serve anche altri portafogli: la sua liquidita' non entra nel valore.
    cash_shared: bool = False
    #: La liquidita' del conto per valuta: il conto principale e le sue sezioni.
    cash_currencies: list[CashCurrency] = Field(default_factory=list)
    #: Controvalore degli strumenti piu' cash_value.
    total_value: float | None = None
    positions: list[PositionPerformance] = Field(default_factory=list)
    closed_positions: list[PositionPerformance] = Field(default_factory=list)
    totals: PerformanceTotals = Field(default_factory=PerformanceTotals)
    xirr_pct: float | None = None
    transaction_count: int = 0
    prices_as_of: PricesAsOf | None = None
    warnings: list[str] = Field(default_factory=list)


class WealthPortfolioItem(BaseModel):
    portfolio_id: str
    name: str
    #: La posizione del portafoglio fra tutti i reali dell'utente, in ordine di
    #: creazione: il suo colore, uguale in ogni pagina anche quando una vista ne
    #: mostra solo alcuni (un gruppo, un conto).
    color_index: int = 0
    account_id: str | None = None
    account_name: str | None = None
    cost_basis: float = 0
    market_value: float | None = None
    unrealized_pnl: float | None = None
    unrealized_pnl_pct: float | None = None
    realized_pnl: float = 0
    dividends: float = 0
    coupons: float = 0
    xirr_pct: float | None = None
    position_count: int = 0
    #: A che prezzi e' valorizzato questo portafoglio (vedi PricesAsOf): la riga
    #: lo dice quando non coincide con quelli della panoramica.
    prices_as_of: PricesAsOf | None = None
    warnings: list[str] = Field(default_factory=list)


class WealthCrypto(BaseModel):
    """Il blocco «Cripto» del Patrimonio: il valore della sezione e la sua eta'.

    Solo per chi ha le cripto abilitate e nella vista con la liquidita'. Con
    `included` falso il valore e' mostrato a parte e non entra nel totale.
    """

    included: bool = True
    total_eur: float = 0
    self_custody_eur: float = 0
    platform_eur: float = 0
    venues_total: int = 0
    assets_total: int = 0
    assets_priced: int = 0
    #: Il giorno della fotografia piu' recente e di quella piu' vecchia fra le
    #: venue attive: la seconda dice se c'e' un saldo rimasto indietro.
    balances_day: str | None = None
    oldest_balances_day: str | None = None
    prices_at: str | None = None
    #: Gli avvisi della sezione (letture fallite, prezzi mancanti...): si
    #: leggono nella sezione, qui si contano.
    alerts: int = 0


class WealthOverview(BaseModel):
    includes_accounts: bool = True
    accounts: list[AccountSummary] = Field(default_factory=list)
    accounts_total_balance: float = 0
    portfolios: list[WealthPortfolioItem] = Field(default_factory=list)
    portfolios_total_value: float = 0
    total_wealth: float = 0
    totals: PerformanceTotals = Field(default_factory=PerformanceTotals)
    xirr_pct: float | None = None
    composition: PortfolioComposition | None = None
    prices_as_of: PricesAsOf | None = None
    warnings: list[str] = Field(default_factory=list)
    #: None per chi non ha le cripto e nella vista dei soli investimenti.
    crypto: WealthCrypto | None = None


class PortfolioHistoryPoint(BaseModel):
    date: str
    #: Controvalore delle posizioni aperte a quella data, in euro.
    value_eur: float
    #: Cassa netta uscita finora: acquisti e commissioni meno gli incassi da vendita.
    net_invested_eur: float
    #: Dividendi e cedole incassati fino a quella data, cumulati.
    dividends_eur: float
    #: Indice time-weighted (base 100): rendimento ripulito dai versamenti.
    twr_index: float | None = None
    #: Drawdown percentuale sull'indice TWR (<= 0).
    drawdown_pct: float | None = None
    #: Volatilita' annualizzata della finestra che finisce a questa data, calcolata
    #: sui rendimenti dell'indice TWR (non del valore, che i versamenti muovono).
    #: None finche' la finestra non ha abbastanza osservazioni.
    rolling_volatility_pct: float | None = None
    #: Indice del benchmark, sulla stessa scala di twr_index: le due curve
    #: coincidono il primo giorno del confronto e da li' divergono. None prima
    #: che il benchmark abbia prezzi, e sempre se non ne e' stato chiesto uno.
    benchmark_index: float | None = None
    #: Solo nel Patrimonio con le cripto: il loro valore quel giorno, dalle
    #: fotografie. Non e' sommato a value_eur, ne' entra nel TWR: e' una fascia
    #: a parte, che comincia dalla prima fotografia (crypto_since).
    crypto_eur: float | None = None


class PositionAttribution(BaseModel):
    """Quanto ha contribuito una posizione al risultato del portafoglio."""

    card_id: str
    card_name: str | None = None
    isin: str | None = None
    instrument_type: str | None = None
    currency: str | None = None
    #: False per le posizioni gia' chiuse, che pero' hanno lasciato un risultato.
    is_open: bool = True
    market_value: float | None = None
    #: Peso sul controvalore attuale del portafoglio (le chiuse non pesano).
    weight_pct: float | None = None
    unrealized_pnl: float = 0
    realized_pnl: float = 0
    dividends: float = 0
    #: Risultato della posizione in euro: la somma esatta delle tre voci sopra.
    total_pnl: float = 0
    #: Quota del risultato complessivo. Le quote sommano a 100%, ma possono essere
    #: negative (chi ha perso) o superare 100% (chi ha fatto tutto il lavoro mentre
    #: qualcun altro perdeva). None se il risultato del portafoglio e' circa zero.
    share_pct: float | None = None
    warnings: list[str] = Field(default_factory=list)


class PortfolioAttribution(BaseModel):
    portfolio_id: str
    name: str
    positions: list[PositionAttribution] = Field(default_factory=list)
    #: Somma esatta dei 'total_pnl' delle posizioni.
    total_pnl: float = 0
    unrealized_pnl: float = 0
    realized_pnl: float = 0
    dividends: float = 0
    notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PeriodPositionContribution(BaseModel):
    card_id: str
    card_name: str | None = None
    #: Risultato della posizione nel periodo, in euro.
    pnl: float = 0
    #: Somma dei risultati dall'inizio: e' la curva che si disegna.
    cumulative_pnl: float = 0


class ContributionPeriod(BaseModel):
    """Un mese: quanto ha reso il portafoglio, e grazie a chi."""

    #: "2026-01": il mese, non le date esatte degli estremi.
    label: str
    start_date: str
    end_date: str
    #: Somma esatta dei 'pnl' delle posizioni del periodo.
    total_pnl: float = 0
    cumulative_pnl: float = 0
    positions: list[PeriodPositionContribution] = Field(default_factory=list)


class PortfolioContribution(BaseModel):
    """Come si e' formato il risultato, mese per mese.

    Il risultato di una posizione in un mese e' la variazione del suo
    controvalore, meno il denaro che ci si e' messo dentro, piu' i dividendi
    incassati: cosi' un acquisto non e' un guadagno, e una vendita non e' una
    perdita. Sommando i mesi si torna esattamente al risultato del portafoglio,
    ed e' questa proprieta' a rendere i numeri una misura e non una stima.
    """

    portfolio_id: str
    name: str
    periods: list[ContributionPeriod] = Field(default_factory=list)
    total_pnl: float = 0
    notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


RebalanceMode = Literal["full", "buy_only"]


class EquivalentOption(BaseModel):
    """Un membro di un gruppo di equivalenti, come scelta per comprare o vendere."""

    card_id: str
    card_name: str | None = None
    isin: str | None = None
    #: Controvalore posseduto in questo portafoglio; 0 se non posseduto.
    held_value: float = 0
    #: Data dell'ultimo acquisto in questo portafoglio, anche di una posizione chiusa.
    last_bought: str | None = None
    #: Plusvalenza latente in % del controvalore: quanto e' tassata ogni euro venduto.
    unrealized_gain_pct: float | None = None


class RebalanceLeg(BaseModel):
    """L'operazione su uno strumento concreto: una riga di gruppo puo' averne piu'."""

    card_id: str
    card_name: str | None = None
    isin: str | None = None
    currency: str | None = None
    delta_value: float = 0
    suggested_quantity: float | None = None
    last_price: float | None = None
    effective_value: float = 0
    residual: float = 0
    commission: float = 0
    fee_incidence_pct: float | None = None
    unrealized_gain_pct: float | None = None


class RebalanceRow(BaseModel):
    card_id: str
    card_name: str | None = None
    isin: str | None = None
    currency: str | None = None
    #: False per una posizione che il modello non prevede: il suo peso obiettivo
    #: e' zero, ma in sola-aggiunta non si vende, quindi resta li'.
    in_model: bool = True
    current_value: float = 0
    current_weight_pct: float = 0
    target_weight_pct: float = 0
    #: Peso attuale meno peso obiettivo: positivo = ne hai troppo.
    drift_pct: float = 0
    target_value: float = 0
    #: Quanto comprare (positivo) o vendere (negativo), in euro.
    delta_value: float = 0
    #: Quantita' indicativa all'ultimo prezzo. Se l'intermediario non vende frazioni,
    #: e' gia' arrotondata per difetto: e' la quantita' che si puo' davvero eseguire.
    suggested_quantity: float | None = None
    last_price: float | None = None
    #: Quanto si spende davvero eseguendo quella quantita'. Coincide con delta_value
    #: quando le frazioni sono ammesse; altrimenti e' un po' meno.
    effective_value: float = 0
    #: Il resto che l'arrotondamento lascia in cassa. Non sparisce: si dichiara.
    residual: float = 0
    #: La commissione dell'intermediario su questa operazione.
    commission: float = 0
    #: Quanto pesa quella commissione sull'operazione. None se il conto non ha costi.
    fee_incidence_pct: float | None = None
    #: La riga sta dentro la banda di tolleranza: non c'e' niente da fare.
    within_band: bool = False
    #: La riga e' la liquidita' del conto: non si negozia, e il suo delta_value e'
    #: quanto cambia per effetto delle altre operazioni, commissioni comprese.
    is_cash: bool = False
    #: La riga e' un gruppo di strumenti equivalenti: si negozia uno dei membri.
    is_group: bool = False
    members: list[EquivalentOption] = Field(default_factory=list)
    #: Il membro da comprare e perche': scelto, ultimo acquistato, il piu'
    #: posseduto o il primo del gruppo.
    buy_card_id: str | None = None
    buy_reason: Literal["chosen", "last_purchase", "largest", "first"] | None = None
    #: Il membro scelto da cui vendere per primo; None = prima il meno tassato.
    sell_card_id: str | None = None
    #: Le operazioni concrete. Per un gruppo, una per membro toccato; con una sola,
    #: quantita' e prezzo della riga sono i suoi.
    legs: list[RebalanceLeg] = Field(default_factory=list)


class PortfolioRebalance(BaseModel):
    """Quanto il portafoglio si e' allontanato dal modello, e cosa fare per tornarci.

    In modalita' 'full' si compra e si vende per riportare ogni peso all'obiettivo.
    In 'buy_only' non si vende nulla: si distribuisce solo il nuovo versamento fra
    cio' che e' sotto peso. E' la modalita' che serve davvero a un PAC, perche'
    vendere realizza plusvalenze e quindi imposte: riallineare comprando costa
    meno che riallineare vendendo, anche quando avvicina un po' meno all'obiettivo.
    """

    portfolio_id: str
    name: str
    #: Il modello associato al portafoglio: un target per categorie o un modello a
    #: strumenti, lo stesso che misura il confronto dei pesi.
    model_id: str
    model_name: str
    model_kind: Literal["categories", "instruments"]
    mode: RebalanceMode = "full"
    #: Quote intere per scelta (modalita' PAC), anche dove il broker vende frazioni.
    whole_quantities: bool = False
    #: Denaro nuovo da investire (0 = si riallinea solo con cio' che c'e' gia').
    contribution: float = 0
    #: Controvalore attuale delle posizioni, e quello dopo il versamento.
    total_value: float = 0
    future_total_value: float = 0
    rows: list[RebalanceRow] = Field(default_factory=list)
    total_buy: float = 0
    total_sell: float = 0
    #: Il peso piu' lontano dal suo obiettivo, in valore assoluto.
    max_drift_pct: float = 0
    #: Sotto questo scostamento non si tocca niente: ogni operazione costa, e inseguire
    #: l'obiettivo al decimale costa piu' di quanto renda. 0 = nessuna banda.
    tolerance_pct: float = 0
    #: Il portafoglio e' gia' dentro la banda: il consiglio e' non fare niente.
    within_band: bool = False
    #: Il modello ha bande proprie (target per categorie), e l'innesco usa quelle.
    model_has_bands: bool = False
    model_bands: bool = False
    #: Le righe fuori dalla loro banda, quando l'innesco usa le bande del modello.
    outside_band: list[str] = Field(default_factory=list)
    #: Quanto costano in commissioni le operazioni consigliate.
    total_commission: float = 0
    #: Del versamento, quanto finisce davvero in strumenti. Il resto se ne va in
    #: commissioni (e in cassa, se l'arrotondamento alle quote intere lascia un resto):
    #: invested + total_commission + residual_cash = contribution.
    invested: float = 0
    residual_cash: float = 0
    #: La liquidita' del conto conta nei pesi; quanta ce n'e' e quanta ne resta.
    cash_included: bool = False
    cash_value: float | None = None
    cash_after: float | None = None
    notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class EntryPlanBuy(BaseModel):
    card_id: str
    card_name: str | None = None
    #: In euro, non in quantita': la quantita' dipende dal prezzo del giorno, che non
    #: conosciamo. Si ricalcola al momento di eseguire la rata.
    amount: float = 0
    #: Per un gruppo di strumenti equivalenti (card_id e' il gruppo): il membro
    #: da comprare, lo stesso proposto dal riallineamento.
    buy_card_id: str | None = None
    buy_card_name: str | None = None


class EntryPlanExcess(BaseModel):
    """Una posizione che a fine piano resta sopra peso: comprando non si scende."""

    card_id: str
    card_name: str | None = None
    #: Quanto bisognerebbe venderne, ai prezzi di oggi, per riportarla al target.
    excess_value: float = 0


class EntryPlanStep(BaseModel):
    #: 1 per la prima rata.
    index: int
    #: Data indicativa: le rate sono equidistanti nell'orizzonte, la prima oggi.
    date: dt.date
    amount: float = 0
    buys: list[EntryPlanBuy] = Field(default_factory=list)
    #: Quanto costa in commissioni eseguire questa rata: ogni acquisto paga la sua.
    commission: float = 0
    #: Lo scostamento massimo che resta *dopo* questa rata: e' la riga che mostra il
    #: portafoglio avvicinarsi all'obiettivo, rata dopo rata.
    max_drift_pct_after: float = 0


class PortfolioEntryPlan(BaseModel):
    """Come spalmare una somma nel tempo per arrivare al portafoglio obiettivo.

    Non e' il riallineamento (che risponde a "come investo *questo* versamento,
    adesso"), ma "come porto il portafoglio all'obiettivo in N acquisti e in T mesi".
    Ogni rata e' un riallineamento in sola aggiunta applicato allo stato lasciato dalla
    rata precedente: si compra solo cio' che e' sotto peso, quindi il portafoglio
    converge all'obiettivo anche con rate uguali.

    Il piano e' **in euro**. I prezzi futuri non li conosciamo, e per calcolare le rate
    si suppone che i prezzi restino quelli di oggi: e' un'ipotesi, non una previsione,
    e serve solo a ripartire gli importi. La divisione fra strumenti di ogni rata va
    quindi rifatta al momento di eseguirla (basta riaprire lo scostamento dal modello):
    gli importi restano, le proporzioni no.
    """

    portfolio_id: str
    name: str
    #: Il modello associato al portafoglio: un target per categorie o un modello a
    #: strumenti, lo stesso che misura il confronto dei pesi.
    model_id: str
    model_name: str
    model_kind: Literal["categories", "instruments"]
    #: La somma da investire, e come la si spezza.
    amount: float = 0
    instalments: int = 1
    months: int = 0
    total_value: float = 0
    future_total_value: float = 0
    steps: list[EntryPlanStep] = Field(default_factory=list)
    #: Scostamento massimo ora e alla fine del piano: dice se la somma basta ad arrivarci.
    max_drift_pct: float = 0
    final_drift_pct: float = 0
    #: Quanto costa in commissioni l'intero piano, e quanto costerebbe entrare in una
    #: volta sola. La differenza fra i due e' il prezzo dello spalmare, in euro: finora
    #: la app diceva a parole che spalmare non e' gratis, ora lo dice con un numero.
    total_commission: float = 0
    single_purchase_commission: float = 0
    #: Del totale, quanto finisce davvero in strumenti.
    invested: float = 0
    #: 'cash': la somma e' la liquidita' oltre la sua quota nel modello, ricavata
    #: dalla app; 'amount': l'ha indicata l'utente.
    source: Literal["amount", "cash"] = "amount"
    #: La liquidita' del conto ora, il suo obiettivo e quanta ne resta a fine piano.
    cash_before: float | None = None
    cash_target: float | None = None
    cash_after: float | None = None
    #: Le posizioni che solo vendendo tornerebbero al target.
    overweight: list[EntryPlanExcess] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


BenchmarkKind = Literal["card", "portfolio"]


class PortfolioBenchmark(BaseModel):
    """Il termine di paragone del portafoglio: quanto ha reso *il mercato* mentre
    il portafoglio rendeva quello che ha reso.

    Tutte le misure stanno sulla finestra comune alle due curve (dal primo giorno
    in cui anche il benchmark ha un prezzo), non sull'intero periodo: confrontare
    rendimenti su periodi diversi darebbe un extra-rendimento senza significato.
    Per questo il rendimento del portafoglio e' ripetuto qui, e puo' non
    coincidere con 'twr_pct' quando il benchmark parte piu' tardi.
    """

    kind: BenchmarkKind
    id: str
    name: str
    #: Estremi della finestra su cui il confronto e' calcolato.
    start_date: str | None = None
    end_date: str | None = None
    #: Rendimento del benchmark e del portafoglio sulla stessa finestra.
    return_pct: float | None = None
    portfolio_return_pct: float | None = None
    #: Differenza fra i due: positivo = il portafoglio ha fatto meglio.
    excess_return_pct: float | None = None
    #: Volatilita' annualizzata del benchmark, confrontabile con 'volatility_pct'.
    volatility_pct: float | None = None
    #: Quanto il portafoglio amplifica i movimenti del benchmark: 1 = si muove
    #: come lui, 0.5 = meta', 2 = il doppio.
    beta: float | None = None
    correlation: float | None = None
    #: Volatilita' annualizzata dello scarto fra le due curve: quanto il
    #: portafoglio si discosta dal benchmark, in su o in giu'.
    tracking_error_pct: float | None = None
    #: Alfa di Jensen annualizzato: il rendimento oltre quello che il beta
    #: spiega. Diverso dall'extra-rendimento: il benchmark comprato a leva ha
    #: extra positivo ma alfa zero (e' solo rischio di mercato in dose doppia).
    #: Senza tasso privo di rischio: e' un confronto, non un giudizio assoluto.
    alpha_pct: float | None = None
    #: Extra-rendimento medio diviso per il suo scostamento, annualizzato:
    #: quanto il battere il benchmark e' stato costante, non quanto grande.
    #: None se le due curve coincidono (nessuno scostamento da rapportare).
    information_ratio: float | None = None
    warnings: list[str] = Field(default_factory=list)


class PortfolioHistoryEvent(BaseModel):
    """Un'operazione che ha mosso il capitale investito, da marcare sulla curva.

    Qui l'importo e' gia' in euro (amount_eur), e non c'e' nessuno split da
    rettificare: a differenza del grafico di un singolo strumento, questa curva non
    parla di prezzi ma di soldi entrati e usciti.
    """

    date: str
    #: 'buy' | 'sell' | 'redemption' | 'transfer_in'
    type: str
    amount_eur: float
    card_name: str | None = None


class PortfolioHistory(BaseModel):
    portfolio_id: str | None = None
    name: str | None = None
    currency: str = "EUR"
    points: list[PortfolioHistoryPoint] = Field(default_factory=list)
    #: Gli ingressi e le uscite di capitale, per marcare la curva dell'investito.
    #: Solo per il singolo portafoglio: sul patrimonio sarebbero troppi.
    events: list[PortfolioHistoryEvent] = Field(default_factory=list)
    start_date: str | None = None
    end_date: str | None = None
    #: Rendimento time-weighted complessivo del periodo (indice finale - 100).
    #: Sul patrimonio e sui gruppi e' il TWR della sola componente investita:
    #: la liquidita' dei conti non rende e non pesa, e un bonifico non lo muove.
    twr_pct: float | None = None
    #: Lo stesso TWR in ragione d'anno, per confrontarlo con il TIR. None sotto
    #: l'anno: annualizzare tre mesi buoni promette un anno che non c'e' stato.
    twr_annualized_pct: float | None = None
    #: Massimo drawdown sull'indice TWR nel periodo.
    max_drawdown_pct: float | None = None
    #: Volatilita' annualizzata sull'intero periodo, sui rendimenti dell'indice TWR.
    volatility_pct: float | None = None
    #: Ampiezza della finestra della volatilita' rolling, in giorni di calendario.
    volatility_window_days: int | None = None
    #: Presente solo se il confronto e' stato chiesto e il benchmark ha prezzi.
    benchmark: PortfolioBenchmark | None = None
    #: Solo per il patrimonio: saldo dei conti ricostruito dai movimenti.
    includes_accounts: bool = False
    #: False se una posizione e' esclusa dalla curva (niente prezzo o cambio):
    #: value_eur e' parziale e il guadagno derivato non va mostrato.
    value_complete: bool = True
    warnings: list[str] = Field(default_factory=list)
    #: Solo nel Patrimonio con le cripto: il giorno della prima fotografia dei
    #: saldi, da cui comincia crypto_eur. Prima l'app non le conosceva.
    crypto_since: str | None = None
