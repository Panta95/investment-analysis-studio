from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import ConfigDict, Field, field_validator

from app.schemas.base import BaseModel
from app.schemas.portfolio_organization import CategoryId
from app.schemas.price_validation import PriceValidationDetails
from app.services.text import clean_text as _clean

CardIdentifierType = Literal["isin", "ticker", "name", "unknown"]
InstrumentType = Literal["etf", "fund", "stock", "bond", "index", "certificate"]
InstrumentCardStatus = Literal["draft", "active", "needs_review", "archived"]
# Campi specifici delle obbligazioni: governativi/sovranazionali hanno
# l'aliquota agevolata 12.5%, gli altri il 26%.
BondIssuerType = Literal["government", "supranational", "corporate"]
CouponFrequency = Literal["annual", "semiannual", "quarterly"]
InstrumentLinkType = Literal[
    "issuer_page",
    "issuer_holdings_download",
    "sec_search",
    "sec_nport",
    "factsheet",
    "kiid",
    "manual",
]
InstrumentLinkFormat = Literal["html", "csv", "xlsx", "json", "pdf", "unknown"]
HoldingSourceType = Literal[
    "morningstar",
    "manual_csv",
    "openbb",
    "issuer",
    "sec",
    "alpha_vantage",
]
HoldingSnapshotStatus = Literal["ok", "partial", "error", "needs_review"]


class InstrumentSearchResult(BaseModel):
    symbol: str | None = None
    isin: str | None = None
    item_range: int = Field(default=0, ge=0)
    morningstar_security_id: str | None = None
    morningstar_performance_id: str | None = None
    morningstar_fund_id: str | None = None
    morningstar_master_portfolio_id: str | None = None
    morningstar_universe: str | None = None
    name: str
    issuer: str | None = None
    exchange: str | None = None
    currency: str | None = None
    quote_type: str | None = None
    source: str
    confidence: float = Field(default=0.5, ge=0, le=1)
    warnings: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)

    @field_validator("symbol", "isin")
    @classmethod
    def normalize_upper_identifiers(cls, value: str | None) -> str | None:
        cleaned = _clean(value)
        return cleaned.upper() if cleaned else None

    @field_validator("name", "source")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        cleaned = _clean(value)
        if not cleaned:
            raise ValueError("Campo obbligatorio mancante.")
        return cleaned


class InstrumentSearchResponse(BaseModel):
    query: str
    query_type: CardIdentifierType
    results: list[InstrumentSearchResult]
    warnings: list[str] = Field(default_factory=list)


class InstrumentLinkInput(BaseModel):
    link_type: InstrumentLinkType = "manual"
    label: str
    url: str
    format: InstrumentLinkFormat = "unknown"
    issuer: str | None = None
    is_preferred: bool = False
    notes: str | None = None


class InstrumentLink(InstrumentLinkInput):
    id: str
    card_id: str
    last_checked_at: str | None = None
    last_status: str | None = None


HoldingsDownloadPolicy = Literal["enabled", "paused", "not_applicable"]


class _CardFields(BaseModel):
    """I campi descrittivi comuni alla scheda e alla sua modifica, tutti facoltativi."""

    holdings_download_policy: HoldingsDownloadPolicy = "enabled"
    canonical_symbol: str | None = None
    yahoo_symbol: str | None = None
    isin: str | None = None
    morningstar_security_id: str | None = None
    morningstar_performance_id: str | None = None
    morningstar_fund_id: str | None = None
    morningstar_master_portfolio_id: str | None = None
    morningstar_universe: str | None = None
    name: str | None = None
    issuer: str | None = None
    domicile: str | None = None
    currency: str | None = None
    exchange: str | None = None
    quote_type: str | None = None
    asset_class: str | None = None
    expense_ratio: float | None = Field(default=None, ge=0)
    distribution_policy: str | None = None
    total_return: bool | None = None
    description: str | None = Field(default=None, max_length=4000)
    # Classificazione manuale per azioni/obbligazioni (per ETF/fondi arriva
    # dagli snapshot holdings).
    sector: str | None = None
    country: str | None = None
    # Campi obbligazione.
    maturity_date: str | None = None
    coupon_rate: float | None = Field(default=None, ge=0)
    coupon_frequency: CouponFrequency | None = None
    issuer_type: BondIssuerType | None = None
    # Corso di rimborso a scadenza; None = alla pari (100).
    redemption_price: float | None = Field(default=None, gt=0)
    # Data e prezzo di emissione (percento del nominale), per lo scarto di emissione.
    issue_date: str | None = None
    issue_price: float | None = Field(default=None, gt=0)
    #: Rendimento fisso in % annuo, composto a ogni anniversario di issue_date
    #: (la decorrenza), partendo da issue_price (1 se manca). Con questo la serie
    #: dei prezzi si calcola invece di scaricarsi: una polizza a gestione separata,
    #: un fondo non quotato. None = nessun rendimento fisso.
    fixed_yield: float | None = Field(default=None, gt=-100, le=100)
    #: La categoria che lo strumento prende in un portafoglio che non ne sceglie
    #: un'altra. None = nessuna: resta da classificare.
    default_category: CategoryId | None = None
    #: Taglio minimo negoziabile (nominale): 1.000 per un BTP, spesso 100.000 per un
    #: corporate. None = non lo sappiamo, e allora le quantita' non si arrotondano.
    min_lot: float | None = Field(default=None, gt=0)
    #: Come si contano i giorni del rateo: 'ACT/ACT (PERIODIC BASIS)' su un BTP,
    #: 'ACT/365' su un eurobond. Lo dichiara la scheda di Borsa Italiana, titolo
    #: per titolo. None = non lo sappiamo, e il calcolo ripiega su ACT/ACT.
    day_count_convention: str | None = None
    #: 'clean' = corso secco, il prezzo quotato e' al netto del rateo e il rateo va
    #: sommato. 'dirty' = tel quel, il rateo e' gia' dentro il prezzo e sommarlo lo
    #: conterebbe due volte. None = non lo sappiamo.
    quotation_mode: Literal["clean", "dirty"] | None = None
    #: "Plain Vanilla", "Titoli Indicizzati All'inflazione". Su un indicizzato la
    #: cedola dichiarata e' quella reale e i flussi veri sono piu' alti: rateo e
    #: cedole attese restano stime per difetto, e la app lo dice.
    bond_structure: str | None = None
    # Campi certificato.
    #: Il titolo, il paniere o l'indice da cui dipende il rimborso.
    underlying: str | None = None
    #: La tipologia ACEPI: "Express", "Equity Protection", "Cash Collect".
    certificate_type: str | None = None
    #: La classe ACEPI, cioe' che promessa fa sul capitale: "Strumenti a capitale
    #: condizionatamente protetto", "...protetto/garantito".
    certificate_class: str | None = None
    #: Sotto questa percentuale del valore iniziale la protezione del capitale
    #: salta. None = non dichiarata, non "non c'e'".
    capital_barrier_pct: float | None = Field(default=None, ge=0)
    #: Il nominale su cui si misura il rimborso a scadenza. Il prezzo pero' resta
    #: in euro per pezzo: serve a leggere il titolo, non a moltiplicarlo.
    nominal_value: float | None = Field(default=None, gt=0)
    #: Il valore iniziale del sottostante da cui si contano barriere e payoff.
    strike: float | None = Field(default=None, gt=0)
    #: Se puo' essere richiamato prima della scadenza.
    autocallable: bool | None = None
    #: Prima e ultima giornata di negoziazione. Prima della prima non ci sono
    #: prezzi perche' il titolo non esisteva, non perche' manchino.
    first_trading_date: str | None = None
    last_trading_date: str | None = None
    #: 'SEDX' o 'ETLX': su quale dei due mercati e' quotato. Serve a rileggere
    #: l'anagrafica dalla pagina giusta, che non e' la stessa per entrambi.
    listing_market: str | None = None
    provider_source: str | None = None
    notes: str | None = None


class InstrumentCardBase(_CardFields):
    price_provider: Literal["yahoo", "morningstar", "borsaitaliana"] | None = None
    primary_identifier: str
    primary_identifier_type: CardIdentifierType = "unknown"
    instrument_type: InstrumentType = "etf"
    morningstar_item_range: int = Field(default=0, ge=0, le=50)
    status: InstrumentCardStatus = "active"
    raw_sources: dict[str, Any] = Field(default_factory=dict)

    @field_validator(
        "primary_identifier",
        "canonical_symbol",
        "yahoo_symbol",
        "isin",
        "morningstar_security_id",
        "morningstar_performance_id",
        "morningstar_fund_id",
        "morningstar_master_portfolio_id",
        "morningstar_universe",
    )
    @classmethod
    def normalize_identifiers(cls, value: str | None) -> str | None:
        cleaned = _clean(value)
        return cleaned.upper() if cleaned else None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        cleaned = _clean(value)
        return cleaned


class InstrumentCardDraft(InstrumentCardBase):
    # Homepage del gestore suggerita dal profilo provider: non e' una colonna
    # della scheda, al salvataggio il frontend la trasforma in un link
    # issuer_page.
    issuer_url: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    # Campo -> fonte (borsaitaliana, mef, simpletools) per obbligazioni e
    # certificati; vuoto per gli altri tipi, dove viene tutto da una fonte.
    field_sources: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class EquityIsinResponse(BaseModel):
    ticker: str
    # None quando Morningstar non trova il ticker o trova ISIN diversi fra
    # loro: in entrambi i casi l'ISIN va inserito a mano.
    isin: str | None = None


class InstrumentCardPreviewRequest(BaseModel):
    identifier: str = Field(min_length=1, max_length=160)
    instrument_type: Literal["etf", "fund", "bond", "certificate"] = "etf"
    selected_result: InstrumentSearchResult | None = None
    include_issuer_links: bool = False
    manual_fields: dict[str, Any] = Field(default_factory=dict)


class InstrumentCardPreviewResponse(BaseModel):
    draft: InstrumentCardDraft
    link_candidates: list[InstrumentLinkInput] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _validated_date(value: str | None) -> str | None:
    """La data dev'essere una data vera, e va detto a chi la scrive.

    Non e' pignoleria sul formato: la scadenza finisce dentro 'date.fromisoformat'
    quando si ricostruisce la curva di un portafoglio, e una stringa che data non
    e' fa cadere l'intero andamento con un 500 -- lontanissimo da chi l'ha
    scritta, e su una pagina che con le schede non c'entra. Le date di prima e
    ultima negoziazione di un certificato passano di qui per lo stesso motivo:
    sono date, e prima o poi qualcuno le legge come tali.

    Il controllo sta sulle *richieste* e non sulla scheda: 'InstrumentCardSummary'
    e 'InstrumentCardDetail' ereditano dalla stessa base, e un validatore li'
    farebbe fallire la *lettura* di una scheda gia' salvata storta. Si sbarra la
    porta d'ingresso senza rendere illeggibile cio' che e' gia' dentro -- che
    resta comunque valorizzabile, perche' anche la lettura ora tollera.
    """
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return dt.date.fromisoformat(cleaned).isoformat()
    except ValueError:
        raise ValueError(
            "La data dev'essere nel formato AAAA-MM-GG (es. 2031-04-01)."
        ) from None


#: Le date della scheda che devono essere date vere. Sono tutte facoltative: il
#: validatore le rifiuta se scritte male, non se assenti.
_DATE_FIELDS = (
    "maturity_date",
    "issue_date",
    "first_trading_date",
    "last_trading_date",
)


class InstrumentCardConflictCheckRequest(BaseModel):
    """Identificativi di un listing che si sta per creare.

    Serve al modulo "Nuovo strumento" per dire "già in archivio" appena si sceglie
    un risultato, invece che dopo "Crea scheda". Usa la stessa classificazione
    della creazione, che resta comunque il controllo che fa fede.
    """

    instrument_type: InstrumentType = "etf"
    isin: str | None = None
    morningstar_security_id: str | None = None
    yahoo_symbol: str | None = None
    canonical_symbol: str | None = None
    exchange: str | None = None
    currency: str | None = None


class InstrumentCardConflictInfo(BaseModel):
    code: Literal[
        "exact_listing_exists",
        "same_instrument_other_listing",
        "listing_identifier_conflict",
    ]
    message: str
    existing_cards: list[dict[str, Any]] = Field(default_factory=list)


class InstrumentCardConflictCheckResponse(BaseModel):
    conflict: InstrumentCardConflictInfo | None = None


class InstrumentCardCreateRequest(InstrumentCardBase):
    links: list[InstrumentLinkInput] = Field(default_factory=list)
    # Conferma esplicita del client: consente soltanto un altro listing dello
    # stesso ETF/fondo/azione. Non supera duplicati esatti o conflitti dati.
    allow_additional_listing: bool = False

    @field_validator(*_DATE_FIELDS)
    @classmethod
    def normalize_dates(cls, value: str | None) -> str | None:
        return _validated_date(value)


class InstrumentCardUpdateRequest(_CardFields):
    primary_identifier: str | None = None
    primary_identifier_type: CardIdentifierType | None = None
    instrument_type: InstrumentType | None = None
    morningstar_item_range: int | None = Field(default=None, ge=0, le=50)
    status: InstrumentCardStatus | None = None
    raw_sources: dict[str, Any] | None = None
    links: list[InstrumentLinkInput] | None = None

    @field_validator(*_DATE_FIELDS)
    @classmethod
    def normalize_dates(cls, value: str | None) -> str | None:
        return _validated_date(value)


class ListingReplacementPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_id: str = Field(min_length=1, max_length=80)


class ListingReplacementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview_token: str = Field(min_length=1, max_length=128)


class InstrumentCardSummary(InstrumentCardBase):
    #: Le liste non leggono il JSON grezzo dei provider (centinaia di KB per
    #: scheda): resta solo nel dettaglio.
    raw_sources: dict[str, Any] = Field(default_factory=dict, exclude=True)
    usage: dict[str, Any] | None = None
    id: str
    created_at: str
    updated_at: str
    link_count: int = 0
    snapshot_count: int = 0
    selected_snapshot_id: str | None = None


class InstrumentCardDetail(InstrumentCardSummary):
    raw_sources: dict[str, Any] = Field(default_factory=dict)
    links: list[InstrumentLink] = Field(default_factory=list)
    holdings_sources: list[dict[str, Any]] = Field(default_factory=list)
    holding_snapshots: list[dict[str, Any]] = Field(default_factory=list)
    selected_snapshot: dict[str, Any] | None = None
    #: Ripartizione azionario/obbligazionario/liquidita' dichiarata dal fondo.
    asset_allocation: dict[str, Any] | None = None
    #: La ripartizione scritta a mano, che vince su quella del fondo.
    exposure_override: dict[str, Any] | None = None
    #: La ripartizione che vale (manuale o del fondo), con leva e finanziamento.
    exposure: dict[str, Any] | None = None


class ExposureOverrideRequest(BaseModel):
    """Ripartizione per classe in percentuale del controvalore.

    La liquidita' puo' essere negativa: e' il finanziamento di uno strumento a
    leva. Al netto, le quote sommano a 100.
    """

    model_config = ConfigDict(extra="forbid")
    equity: float = 0
    bond: float = 0
    cash: float = 0
    gold: float = 0
    commodity: float = 0
    other: float = 0
    notes: str | None = Field(default=None, max_length=500)


class InstrumentCardListResponse(BaseModel):
    results: list[InstrumentCardSummary]
    limit: int
    offset: int
    total: int


class InstrumentCardOverviewItem(InstrumentCardSummary):
    #: Prezzo, variazione del giorno, un anno, sparkline e cose da controllare
    #: (vedi services.card_market.list_market).
    market: dict[str, Any] = Field(default_factory=dict)


class InstrumentCardOverviewResponse(BaseModel):
    results: list[InstrumentCardOverviewItem]
    #: Il prezzo piu' recente fra le schede attive: "prezzi al" della testata.
    prices_date: str | None = None
    prices_time: str | None = None


class HoldingRefreshRequest(BaseModel):
    source_type: HoldingSourceType = "morningstar"
    provider: str | None = None
    symbol: str | None = Field(default=None, max_length=80)
    item_range: int | None = Field(default=None, ge=0, le=50)
    download_url: str | None = Field(default=None, max_length=2000)
    csv_text: str | None = Field(default=None, max_length=2_000_000)
    file_name: str | None = Field(default=None, max_length=260)
    # 10.000 e' anche il tetto che Morningstar restituisce: di default si salva
    # tutto il sottostante disponibile. Il limite tronca dopo il download, non
    # riduce la chiamata di rete.
    limit: int = Field(default=10000, ge=1, le=10000)
    set_as_selected: bool = True


class HoldingSnapshotRow(BaseModel):
    id: str | None = None
    snapshot_id: str | None = None
    position: int | None = None
    symbol: str | None = None
    name: str | None = None
    isin: str | None = None
    cusip: str | None = None
    sedol: str | None = None
    country: str | None = None
    sector: str | None = None
    currency: str | None = None
    security_type: str | None = None
    asset_class: str | None = None
    weight_pct: float | None = None
    shares: float | str | None = None
    market_value: float | str | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class HoldingSnapshotExposureItem(BaseModel):
    label: str
    weight_pct: float


class HoldingSnapshotExposures(BaseModel):
    source: str
    basis: str | None = None
    sector_as_of: str | None = None
    geography_as_of: str | None = None
    sectors: list[HoldingSnapshotExposureItem] = Field(default_factory=list)
    countries: list[HoldingSnapshotExposureItem] = Field(default_factory=list)
    regions: list[HoldingSnapshotExposureItem] = Field(default_factory=list)


class HoldingSnapshot(BaseModel):
    id: str
    card_id: str
    content_hash: str | None = None
    source_type: HoldingSourceType
    provider: str | None = None
    source_url: str | None = None
    source_label: str | None = None
    as_of: str | None = None
    fetched_at: str
    rows_count: int = 0
    weight_sum: float | None = None
    currency: str | None = None
    status: HoldingSnapshotStatus = "needs_review"
    is_selected: bool = False
    diagnostics: dict[str, Any] = Field(default_factory=dict)
    raw_metadata: dict[str, Any] = Field(default_factory=dict)
    exposures: HoldingSnapshotExposures | None = None
    notes: str | None = None
    rows: list[HoldingSnapshotRow] = Field(default_factory=list)
    #: Vero quando l'aggiornamento ha ritrovato una composizione identica a una gia'
    #: salvata: non e' stato creato niente di nuovo, e questo e' lo snapshot di prima.
    #: Non sta nel database, si sa solo al momento dell'aggiornamento.
    unchanged: bool = False


class HoldingSnapshotListResponse(BaseModel):
    results: list[HoldingSnapshot]


class ManualPriceRequest(BaseModel):
    trade_date: dt.date
    price: float = Field(ge=0, strict=True)
    #: Da dove viene il prezzo ("dalla contabile del 12/03"): facoltativa.
    note: str | None = Field(default=None, max_length=200)


class ManualPriceResponse(PriceValidationDetails):
    card_id: str
    trade_date: str
    price: float
    note: str | None = None


class PricePoint(BaseModel):
    trade_date: str
    price: float | None = None
    excluded: bool = False
    exclusion_reason: str | None = None
    #: Solo per i prezzi scritti a mano.
    note: str | None = None


class PriceAnomalyCandidate(BaseModel):
    trade_date: str
    price: float
    prev_price: float | None = None
    next_price: float | None = None
    #: Variazione del giorno in percentuale.
    pct_change: float
    #: 'spike-rientro' oppure 'ultimo-punto' (da verificare, senza il domani).
    reason: str


class PriceExclusionItem(BaseModel):
    trade_date: str
    reason: str | None = None
    created_at: str | None = None
    created_by: str | None = None


class PriceSeriesResponse(BaseModel):
    card_id: str
    provider: str
    symbol: str
    points: list[PricePoint]
    #: Spike proposti per la revisione (non ancora esclusi).
    candidates: list[PriceAnomalyCandidate]
    #: Punti gia' marcati anomali, con motivo.
    exclusions: list[PriceExclusionItem]


class PriceExclusionRequest(BaseModel):
    provider: str
    trade_date: dt.date
    reason: str | None = None


class PriceExclusionResponse(BaseModel):
    card_id: str
    provider: str
    trade_date: str
    excluded: bool
