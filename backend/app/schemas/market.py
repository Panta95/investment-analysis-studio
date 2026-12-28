from datetime import date
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.base import BaseModel
from app.schemas.price_validation import PriceValidationDetails

#: 'borsaitaliana' e' la fonte delle obbligazioni quotate sul MOT: le uniche che
#: ne' Morningstar ne' Yahoo quotano per ISIN.
ProviderLiteral = Literal["yahoo", "morningstar", "borsaitaliana"]
# Copertura prezzi: include anche i prezzi inseriti a mano (provider "manual").
CoverageProviderLiteral = Literal[
    "yahoo", "morningstar", "borsaitaliana", "manual", "computed"
]
#: L'esito di un aggiornamento: anche la serie calcolata da un rendimento fisso
#: ('computed') e la scheda senza fonte, che ha solo prezzi a mano ('manual').
RefreshProviderLiteral = Literal[
    "yahoo", "morningstar", "borsaitaliana", "manual", "computed"
]
SeriesProviderLiteral = Literal["yahoo", "morningstar", "borsaitaliana", "composite"]
AnalysisProviderLiteral = Literal[
    "yahoo", "morningstar", "borsaitaliana", "mixed", "composite"
]
#: Le sorgenti vere della composizione. 'fmp'/'tmx'/'sec' (via OpenBB) sono state
#: rimosse: erano in pausa, e il frontend non le ha mai chieste.
CompositionProviderLiteral = Literal["auto", "morningstar", "manual"]
RollingWindowUnit = Literal["day", "month", "year"]
RollingWindowPosition = Literal["start", "end"]
MaxStartStrategy = Literal["oldest", "newest"]
#: In che valuta si misurano le serie dell'analisi. 'eur' converte tutto in euro
#: ai cambi in cache (e include quindi il rendimento di cambio, che per chi
#: investe in euro e' rendimento vero); 'native' lascia ogni serie nella valuta di
#: quotazione, utile per giudicare lo strumento in se', al netto del cambio.
AnalysisCurrencyMode = Literal["eur", "native"]


def _validate_end_after_start(end_date: date, info: Any) -> date:
    """end_date non puo' precedere start_date (validatore condiviso)."""
    start_date = info.data.get("start_date")
    if start_date and end_date < start_date:
        raise ValueError("La data finale deve essere successiva a quella iniziale.")
    return end_date


def _unique(items: list, key) -> list:
    """Gli elementi nell'ordine dato, senza quelli con una chiave gia' vista."""
    seen = set()
    result = []
    for item in items:
        if key(item) not in seen:
            seen.add(key(item))
            result.append(item)
    return result


def _selected_instruments(
    instruments: list["AnalysisInstrumentInput"],
    portfolios: list["AnalysisPortfolioInput"],
    *,
    leverage: bool,
) -> list["AnalysisInstrumentInput"]:
    """Gli strumenti scelti senza ripetizioni; almeno una voce fra strumenti e portafogli."""
    if not instruments and not portfolios:
        raise ValueError("Scegli almeno uno strumento o un portafoglio.")
    return _unique(
        instruments,
        lambda i: (i.provider, i.symbol.upper(), i.leverage if leverage else None),
    )


class AnalysisInstrumentInput(BaseModel):
    provider: ProviderLiteral
    symbol: str = Field(min_length=1, max_length=80)
    #: Fattore di leva con ribilanciamento giornaliero: il rendimento di ogni
    #: giorno e' moltiplicato per questo valore, come in un ETF a leva, senza
    #: costo del finanziamento. 1 e' lo strumento com'e'.
    leverage: float = Field(default=1.0, gt=0, le=10)
    #: La scheda da cui viene la voce. Con la scheda la serie si cerca fra le sue
    #: fonti (return_series.total_return_route), non solo sotto provider:simbolo:
    #: un ETF con lo storico solo su Yahoo entra nel confronto lo stesso.
    #: provider e symbol restano quello che l'utente legge (chiave e legenda).
    card_id: str | None = Field(default=None, max_length=80)

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Inserisci un simbolo valido.")
        return cleaned.upper() if _looks_like_isin(cleaned) else cleaned


class AnalysisPortfolioInput(BaseModel):
    portfolio_id: str = Field(min_length=1)
    #: Aggiunge al confronto anche le singole posizioni del portafoglio, ognuna
    #: come serie a se'. Falso per default: un modello da dieci schede acceso
    #: senza volerlo rende il grafico illeggibile, e i client che non conoscono
    #: questo campo devono continuare a ricevere quello che ricevevano prima.
    include_components: bool = False


class AnalysisRequest(BaseModel):
    instruments: list[AnalysisInstrumentInput] = Field(
        default_factory=list, max_length=12
    )
    portfolios: list[AnalysisPortfolioInput] = Field(default_factory=list, max_length=6)
    start_date: date
    end_date: date
    rolling_window_value: int = Field(default=6, ge=1, le=120)
    rolling_window_unit: RollingWindowUnit = "month"
    # Estremo della finestra al quale associare il rendimento nel grafico.
    # "end" conserva il comportamento storico dell'API.
    rolling_window_position: RollingWindowPosition = "end"
    # Tasso annuo privo di rischio in forma decimale (0.02 = 2%), sottratto al
    # rendimento nel calcolo dello Sharpe. Senza, si usa l'€STR della BCE nel
    # periodo di ogni voce (zero se la serie non è stata importata).
    risk_free_rate: float | None = Field(default=None, ge=-0.1, le=0.5)
    # In euro per default: e' la valuta in cui l'utente misura il patrimonio, ed
    # e' l'unica scelta che rende confrontabili strumenti e portafogli sullo
    # stesso grafico (le serie composite sono sempre in euro).
    currency_mode: AnalysisCurrencyMode = "eur"

    @model_validator(mode="after")
    def validate_selection(self) -> "AnalysisRequest":
        self.portfolios = _unique(self.portfolios, lambda p: p.portfolio_id)
        # Lo stesso strumento a leve diverse e' un confronto voluto.
        self.instruments = _selected_instruments(
            self.instruments, self.portfolios, leverage=True
        )
        return self

    _validate_date_order = field_validator("end_date")(_validate_end_after_start)


class PriceRefreshRequest(BaseModel):
    provider: ProviderLiteral = "yahoo"
    symbol: str = Field(min_length=1, max_length=80)
    start_date: date
    end_date: date
    item_range: int | None = Field(default=None, ge=0, le=50)
    #: Il tipo di strumento, quando serve a scegliere la fonte. Sotto il nome
    #: 'borsaitaliana' ci sono due servizi diversi -- il MOT per le obbligazioni,
    #: SeDeX e Cert-X per i certificati -- e un ISIN da solo non dice quale dei
    #: due interrogare. Per tutti gli altri provider e' irrilevante.
    instrument_type: str | None = Field(default=None, max_length=40)
    #: Scarica anche cio' che risulta gia' all'ultima seduta. Di norma non serve
    #: -- e' la ragione per cui il default e' False -- ma serve eccome quando si
    #: sospetta che in cache ci sia un dato sbagliato, non solo vecchio.
    force: bool = False

    @field_validator("symbol")
    @classmethod
    def normalize_refresh_symbol(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Inserisci un simbolo valido.")
        return value.strip()

    _validate_date_order = field_validator("end_date")(_validate_end_after_start)


class PriceRefreshResult(PriceValidationDetails):
    """Com'e' andato l'aggiornamento di un simbolo.

    'updated' non basta a dire la verita', ed e' per questo che c'e' 'unchanged'. Un
    titolo che non quota piu' spesso continua a restituire il suo vecchio storico: il
    fornitore risponde, le righe arrivano, e la app diceva "aggiornato" mentre l'ultimo
    prezzo era di sei mesi prima. Ora la distinzione e' nel contratto.
    """

    symbol: str
    #: 'unchanged' NON e' un errore: la richiesta e' riuscita, semplicemente non c'era
    #: niente di nuovo da scaricare -- il che, fuori dai giorni di borsa, e' la norma.
    #: 'skipped' e' ancora un'altra cosa: la richiesta non e' partita, perche' la
    #: serie arrivava gia' all'ultima seduta e non poteva portare niente.
    status: Literal["updated", "unchanged", "skipped", "error"]
    #: Righe che il fornitore ha spedito. Non e' quante ne sono entrate: i prezzi si
    #: scrivono in upsert, quindi ri-scaricare tremila righe identiche ne aggiunge zero.
    rows_received: int = 0
    #: Righe davvero entrate in cache (after.row_count - before.row_count). E' questo il
    #: numero che dice se l'aggiornamento ha aggiornato qualcosa.
    new_rows: int = 0
    #: La quotazione piu' recente ora in cache, e quanti giorni ha.
    last_date: str | None = None
    stale_days: int | None = None
    #: La serie e' ferma da tanto da far sospettare che il titolo non quoti piu'. E' un
    #: giudizio, non un numero, ed e' il backend a darlo: la soglia sta in un posto solo
    #: (price_freshness), e chi legge non deve ri-derivarla per conto suo.
    dormant: bool = False
    before: dict[str, int | str | None]
    after: dict[str, int | str | None]
    error_code: str | None = None
    message: str | None = None


class PriceRefreshResponse(BaseModel):
    provider: RefreshProviderLiteral
    start_date: date
    end_date: date
    results: list[PriceRefreshResult]


class PriceCoverageResponse(BaseModel):
    last_attempt_at: str | None = None
    last_attempt_status: str | None = None
    last_success_at: str | None = None
    last_valid_date: str | None = None
    price_basis: str | None = None
    provider: CoverageProviderLiteral
    symbol: str
    min_date: str | None = None
    max_date: str | None = None
    row_count: int = 0
    last_fetched_at: str | None = None


class PositionContribution(BaseModel):
    name: str
    card_id: str | None = None
    #: Peso iniziale (modello) o nessuno (portafoglio reale, dove cambia).
    weight_pct: float | None = None
    #: Com'e' andato lo strumento nel periodo, in euro.
    return_pct: float | None = None
    contribution_pct: float | None = None
    contribution_eur: float | None = None


class InstrumentSummary(BaseModel):
    symbol: str
    provider: SeriesProviderLiteral
    #: La fonte da cui e' stata letta davvero la serie, quando la voce viene da
    #: una scheda e la fonte e' diversa da `provider`.
    source_provider: CoverageProviderLiteral | None = None
    analysis_key: str | None = None
    display_name: str | None = None
    # Etichetta breve per la legenda: ticker per ETF/azioni/indici, nome
    # abbreviato altrimenti. La chiave dati resta analysis_key.
    label: str | None = None
    currency: str | None = None
    quote_type: str | None = None
    exchange_name: str | None = None
    first_date: date
    last_date: date
    last_fetched_at: str | None = None
    observations: int
    #: La leva applicata alla serie (1 per i portafogli e le loro posizioni).
    leverage: float = 1.0
    #: Valorizzati solo per le posizioni di un portafoglio espanso: la chiave di
    #: analisi del portafoglio che le contiene, il peso e quanti punti percentuali
    #: del rendimento del portafoglio vengono da questa posizione. Il contributo e'
    #: additivo per costruzione: la somma dei contributi *e'* il rendimento del
    #: portafoglio sullo stesso periodo, ribilanciamento compreso.
    parent_key: str | None = None
    weight_pct: float | None = None
    contribution_pct: float | None = None
    #: Solo per i portafogli del confronto: l'id e il tipo ("model", "benchmark",
    #: "real"), per aprirli e per dire che cosa sono.
    portfolio_id: str | None = None
    portfolio_kind: str | None = None
    #: Da dove viene il risultato di un portafoglio, posizione per posizione. Per
    #: un modello in punti percentuali (la somma e' il rendimento del periodo,
    #: ribilanciamento compreso); per un portafoglio reale in euro (la somma e' il
    #: risultato del periodo, al netto di versamenti e prelievi).
    contributions: list[PositionContribution] | None = None


class AnalysisResponse(BaseModel):
    provider: AnalysisProviderLiteral
    requested_symbols: list[str]
    base_date: date | None
    analysis_period: dict[str, date]
    rolling_window: dict[str, str | int]
    normalized_series: list[dict[str, Any]]
    rolling_returns: list[dict[str, Any]]
    drawdown_series: list[dict[str, Any]]
    instruments: list[InstrumentSummary]
    metrics: list[dict[str, Any]]
    correlation_matrix: list[dict[str, Any]]
    notes: list[str]
    #: Da dove viene il tasso dello Sharpe: "estr" (BCE, dal giorno `since`),
    #: "zero" (serie non importata) o "fixed" (tasso della richiesta).
    risk_free: dict[str, Any] = Field(default_factory=lambda: {"source": "zero"})


class SearchResult(BaseModel):
    provider: ProviderLiteral
    symbol: str
    display_name: str
    secondary_identifier: str | None = None
    exchange_name: str | None = None
    quote_type: str | None = None
    currency: str | None = None
    #: Indice del listing nei risultati Morningstar (0 = il primo). Il provider
    #: lo fornisce da sempre, ma lo schema lo scartava: senza, chi sceglie il
    #: listing di Milano si vedeva comunque scaricare i prezzi del primo.
    item_range: int = 0


class SearchResponse(BaseModel):
    provider: ProviderLiteral
    query: str
    results: list[SearchResult]


class MaxStartRequest(BaseModel):
    instruments: list[AnalysisInstrumentInput] = Field(
        default_factory=list, max_length=12
    )
    portfolios: list[AnalysisPortfolioInput] = Field(default_factory=list, max_length=6)
    end_date: date
    strategy: MaxStartStrategy = "newest"

    @model_validator(mode="after")
    def validate_selection(self) -> "MaxStartRequest":
        # La data massima dipende dalla serie, non dalla leva.
        self.instruments = _selected_instruments(
            self.instruments, self.portfolios, leverage=False
        )
        return self


class MaxStartResponse(BaseModel):
    provider: AnalysisProviderLiteral
    strategy: MaxStartStrategy
    start_date: date
    per_symbol: list[dict[str, date | str]]


class CompositionHolding(BaseModel):
    symbol: str | None = None
    name: str | None = None
    isin: str | None = None
    cusip: str | None = None
    country: str | None = None
    sector: str | None = None
    currency: str | None = None
    security_type: str | None = None
    weight_pct: float | None = None
    shares: float | str | None = None
    market_value: float | str | None = None
    updated: str | None = None


class CompositionExposure(BaseModel):
    label: str
    weight_pct: float


class CompositionResponse(BaseModel):
    symbol: str
    requested_provider: CompositionProviderLiteral
    provider: str
    as_of: str | None = None
    holdings: list[CompositionHolding]
    sector_exposure: list[CompositionExposure]
    country_exposure: list[CompositionExposure]
    notes: list[str]
    warnings: list[str]
    cache: dict[str, bool | int | str | None]


class QuoteResult(PriceValidationDetails):
    error_code: str | None = None
    symbol: str
    price: float | None = None
    currency: str | None = None
    previous_close: float | None = None
    change_pct: float | None = None
    exchange: str | None = None
    #: Istante di mercato del prezzo (ultimo scambio), non della lettura: di un
    #: titolo sospeso letto oggi e' una data di mesi fa. None se la fonte non lo dice.
    quoted_at: str | None = None
    fetched_at: str
    error: str | None = None
    #: Perche' manca il prezzo senza che sia un errore: «Mercato chiuso: vale
    #: l'ultima chiusura.»
    note: str | None = None


class QuotesResponse(BaseModel):
    provider: ProviderLiteral = "yahoo"
    results: list[QuoteResult]


class RunningDownloadItem(BaseModel):
    # history | quotes | holdings | fx
    activity: str
    card_id: str | None = None
    # Il nome della scheda, o il simbolo/la coppia di valute senza scheda.
    label: str
    source: Literal["manual", "automation"]
    started_at: str


class DownloadActivityResponse(BaseModel):
    """I download in corso, per la fascia "Scarico …" dell'app."""

    # Vero anche fra una voce e l'altra di un refresh di più voci.
    busy: bool = False
    running: list[RunningDownloadItem] = Field(default_factory=list)
    # Voci previste e finite dei refresh manuali in corso: il "2 di 5".
    total: int = 0
    done: int = 0
    # Voci ancora in coda nelle automazioni, dopo quella in corso.
    pending: int = 0


class PresenceResponse(BaseModel):
    # Cambia quando l'automazione porta quotazioni nuove: la pagina si ricarica.
    quotes_version: str | None = None
    # La versione del server: se cambia, la pagina aperta propone di ricaricare.
    app_version: str | None = None


def _looks_like_isin(value: str) -> bool:
    cleaned = value.strip().replace(" ", "").upper()
    return (
        len(cleaned) == 12
        and cleaned[:2].isalpha()
        and cleaned[2:11].isalnum()
        and cleaned[-1].isdigit()
    )
