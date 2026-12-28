from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from app.schemas.base import BaseModel

PortfolioAllocationMode = Literal["shares", "weight"]
# 'real': portafoglio reale alimentato dalle operazioni (portfolio_transactions);
# le posizioni sono derivate e non modificabili direttamente.
PortfolioKind = Literal["portfolio", "benchmark", "real"]
# Frequenza di ribilanciamento ai pesi target, usata solo dalle serie composite
# in modalita' 'weight': 'none' = buy-and-hold dai pesi iniziali.
PortfolioRebalancing = Literal["none", "daily", "monthly", "quarterly", "yearly"]


class ModelCategory(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=160)
    parent_id: str | None = None
    weight_pct: float = Field(default=0, ge=0, le=100)
    sort_order: int = Field(default=0, ge=0)
    #: Spenta, la categoria esce dal modello con i suoi strumenti e le altre si
    #: riportano a 100 nelle stesse proporzioni; il peso resta per riaccenderla.
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if not value.strip():
            raise ValueError("Inserisci il nome della categoria.")
        return value.strip()


class ModelConfiguration(BaseModel):
    construction_mode: Literal["instruments", "categories"] = "instruments"
    categories: list[ModelCategory] = Field(default_factory=list)
    category_sort: Literal["manual", "weight"] = "manual"
    position_sort: Literal["manual", "weight"] = "manual"


class PortfolioPositionInput(BaseModel):
    category_id: str | None = None
    relative_weight_pct: float | None = Field(default=None, ge=0, le=100)
    #: Nei modelli per categorie, l'alternativa al peso relativo: la quota sul
    #: portafoglio intero. Resta come scritta; il calcolo la rende relativa
    #: dividendo per il peso effettivo della categoria.
    absolute_weight_pct: float | None = Field(default=None, ge=0, le=100)
    sort_order: int = Field(default=0, ge=0)
    card_id: str = Field(min_length=1)
    shares: float | None = Field(default=None, ge=0)
    weight_pct: float | None = Field(default=None, ge=0, le=100)
    #: Una posizione spenta resta salvata ma non conta: e' fuori dai pesi, dalla
    #: composizione, dalla serie composita in analisi e dal riallineamento.
    #: Il default acceso vale anche per chi non manda il campo.
    enabled: bool = True


class PortfolioPosition(PortfolioPositionInput):
    id: str
    card_name: str | None = None
    isin: str | None = None
    canonical_symbol: str | None = None
    yahoo_symbol: str | None = None
    instrument_type: str | None = None
    currency: str | None = None
    card_status: str | None = None
    selected_snapshot_id: str | None = None


class PortfolioCreateRequest(ModelConfiguration):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    kind: PortfolioKind = "portfolio"
    allocation_mode: PortfolioAllocationMode = "shares"
    rebalancing: PortfolioRebalancing = "daily"
    account_id: str | None = None
    #: La cifra che il modello ripartisce, per leggere i pesi in euro.
    target_amount: float | None = Field(default=None, gt=0)
    positions: list[PortfolioPositionInput] = Field(default_factory=list)

    @field_validator("name", "description")
    @classmethod
    def normalize_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text or None


class PortfolioUpdateRequest(BaseModel):
    construction_mode: Literal["instruments", "categories"] | None = None
    categories: list[ModelCategory] | None = None
    category_sort: Literal["manual", "weight"] | None = None
    position_sort: Literal["manual", "weight"] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    kind: PortfolioKind | None = None
    allocation_mode: PortfolioAllocationMode | None = None
    rebalancing: PortfolioRebalancing | None = None
    account_id: str | None = None
    # Il termine di paragone scelto per questo portafoglio, ricordato fra una
    # visita e l'altra. Sono alternativi: una scheda oppure un portafoglio a pesi.
    # Si azzerano passando null (per questo conta 'fields_set', non il valore).
    benchmark_card_id: str | None = None
    benchmark_portfolio_id: str | None = None
    #: Il modello che il portafoglio insegue: cio' che *vorrebbe* essere, mentre il
    #: benchmark e' cio' con cui si *confronta*. Spesso coincidono, ma non per forza.
    model_portfolio_id: str | None = None
    target_model_id: str | None = None
    #: La rata fissa del PAC, ricordata come benchmark e modello. None la azzera.
    pac_amount: float | None = Field(default=None, gt=0)
    #: La cifra target di un modello. None la azzera.
    target_amount: float | None = Field(default=None, gt=0)
    positions: list[PortfolioPositionInput] | None = None


class PortfolioSummary(ModelConfiguration):
    id: str
    name: str
    description: str | None = None
    kind: PortfolioKind = "portfolio"
    allocation_mode: PortfolioAllocationMode = "shares"
    rebalancing: PortfolioRebalancing = "daily"
    account_id: str | None = None
    benchmark_card_id: str | None = None
    benchmark_portfolio_id: str | None = None
    model_portfolio_id: str | None = None
    target_model_id: str | None = None
    #: La rata fissa del PAC, se il portafoglio ne segue uno.
    pac_amount: float | None = None
    #: La cifra che il modello ripartisce, se impostata.
    target_amount: float | None = None
    position_count: int = 0
    #: Quante posizioni sono accese: le altre restano scritte ma non contano.
    enabled_position_count: int = 0
    created_at: str
    updated_at: str


class PortfolioDetail(PortfolioSummary):
    allocation_complete: bool = True
    allocation_issues: list[str] = Field(default_factory=list)
    #: Le somme come inserite, prima di riportarle a 100: dei pesi delle
    #: categorie e, per categoria, dei pesi relativi dei suoi strumenti.
    allocation_input_total: float | None = None
    category_input_totals: dict[str, float] = Field(default_factory=dict)
    positions: list[PortfolioPosition] = Field(default_factory=list)


class PortfolioListResponse(BaseModel):
    results: list[PortfolioSummary]
    total: int


class PortfolioPriceRefreshItem(BaseModel):
    card_id: str
    card_name: str | None = None
    #: Come per una scheda singola, 'unchanged' non e' un errore: il fornitore ha
    #: risposto ma non c'era niente di nuovo. E' proprio qui che la distinzione conta,
    #: perche' si aggiornano dieci titoli in un colpo e uno fermo passerebbe inosservato.
    #: 'skipped' e' l'esito di chi era gia' all'ultima seduta: non si e' chiesto.
    status: Literal["updated", "unchanged", "skipped", "error"]
    rows_received: int = 0
    new_rows: int = 0
    last_date: str | None = None
    stale_days: int | None = None
    #: La serie e' ferma da tanto: forse il titolo non quota piu'.
    dormant: bool = False
    message: str | None = None


class PortfolioPricesRefreshResponse(BaseModel):
    portfolio_id: str
    results: list[PortfolioPriceRefreshItem]


class PortfolioCompositionPosition(BaseModel):
    holdings_download_policy: Literal["enabled", "paused", "not_applicable"] = "enabled"
    card_id: str
    card_name: str | None = None
    isin: str | None = None
    canonical_symbol: str | None = None
    instrument_type: str | None = None
    sector: str | None = None
    country: str | None = None
    currency: str | None = None
    shares: float | None = None
    input_weight_pct: float | None = None
    last_price: float | None = None
    price_date: str | None = None
    #: Il prezzo e' una quotazione della seduta di oggi, non ancora una chiusura.
    #: price_date e' sempre il giorno di mercato del prezzo.
    price_is_live: bool = False
    market_value: float | None = None
    weight_pct: float = 0
    holdings_available: bool = False
    holdings_coverage_pct: float | None = None
    warnings: list[str] = Field(default_factory=list)


class PortfolioExposureItem(BaseModel):
    label: str
    weight_pct: float
    count: int = 0


class AssetClassExposure(BaseModel):
    """Geografia e settori di una sola classe di attivo, rinormalizzati a 100.

    Le distribuzioni del portafoglio intero mescolano azioni e obbligazioni:
    "United States 88%" non dice se sono azioni americane o Treasury. Qui la
    stessa domanda e' posta a una classe per volta.
    """

    asset_class: str
    label: str
    #: Quanto pesa la classe nel portafoglio, come nella ciambella 'asset_classes'.
    weight_pct: float = 0
    #: Quanta parte della classe ha una ripartizione pubblicata. Il resto viene da
    #: fondi che non la dichiarano: manca il dato, non l'esposizione.
    coverage_pct: float = 0
    countries: list[PortfolioExposureItem] = Field(default_factory=list)
    sectors: list[PortfolioExposureItem] = Field(default_factory=list)
    regions: list[PortfolioExposureItem] = Field(default_factory=list)


class PortfolioCompanyItem(BaseModel):
    name: str
    isin: str | None = None
    symbol: str | None = None
    sector: str | None = None
    country: str | None = None
    weight_pct: float
    instrument_count: int = 0


class OverlapContribution(BaseModel):
    card_id: str
    card_name: str | None = None
    weight_pct: float


class CompanyOverlapItem(BaseModel):
    """Una societa' presente in piu' schede, con la quota portata da ciascuna."""

    name: str
    isin: str | None = None
    weight_pct: float
    contributions: list[OverlapContribution] = Field(default_factory=list)


class ConcentrationSummary(BaseModel):
    """Quanto e' concentrato il sottostante reale, calcolato su tutti i titoli."""

    #: Peso complessivo delle prime dieci societa'.
    top10_weight_pct: float = 0
    #: Herfindahl-Hirschman su scala 0-10.000: piu' alto, piu' concentrato.
    hhi: float = 0
    #: Numero di societa' distinte nel sottostante.
    distinct_holdings: int = 0


class PortfolioComposition(BaseModel):
    portfolio_id: str
    name: str
    allocation_mode: PortfolioAllocationMode
    total_market_value: float | None = None
    currency: str | None = None
    positions: list[PortfolioCompositionPosition] = Field(default_factory=list)
    countries: list[PortfolioExposureItem] = Field(default_factory=list)
    sectors: list[PortfolioExposureItem] = Field(default_factory=list)
    # Macroaree geografiche (Americhe, Europa, Asia...): dagli aggregati Morningstar,
    # non ricavabili dalle righe holdings. Vuota se nessuna scheda le espone.
    regions: list[PortfolioExposureItem] = Field(default_factory=list)
    # Valuta dei titoli sottostanti, non della scheda che li contiene.
    currencies: list[PortfolioExposureItem] = Field(default_factory=list)
    # Azionario / obbligazionario / liquidita', dalla ripartizione dichiarata dal fondo.
    asset_classes: list[PortfolioExposureItem] = Field(default_factory=list)
    # Le stesse distribuzioni di sopra, ma di una classe per volta. Solo le classi
    # che hanno qualcosa da mostrare: liquidita', oro e materie prime non hanno
    # una geografia.
    by_asset_class: list[AssetClassExposure] = Field(default_factory=list)
    companies: list[PortfolioCompanyItem] = Field(default_factory=list)
    # Societa' presenti in piu' di una scheda (l'Apple che possiedi via piu' ETF).
    overlaps: list[CompanyOverlapItem] = Field(default_factory=list)
    concentration: ConcentrationSummary = Field(default_factory=ConcentrationSummary)
    holdings_coverage_pct: float = 0
    asset_class_coverage_pct: float = 0
    #: Peso del sottostante che non e' una societa' identificabile (liquidita', crediti,
    #: collaterale: righe senza ISIN ne' ticker). Non entra nei conteggi "societa'" --
    #: elenco, sovrapposizione, concentrazione -- e per questo va dichiarato.
    unidentified_weight_pct: float = 0
    #: Il finanziamento implicito degli strumenti a leva, in positivo e in
    #: percentuale del portafoglio: con 100% di NTSG le classi sommano 150 e
    #: questo vale 50. Zero senza leva.
    financing_pct: float = 0
    warnings: list[str] = Field(default_factory=list)
