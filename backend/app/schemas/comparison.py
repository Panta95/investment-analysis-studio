from __future__ import annotations

from pydantic import Field

from app.schemas.base import BaseModel


class HoldingsCompareRequest(BaseModel):
    # Almeno due ETF per avere un'intersezione; il tetto tiene la tabella leggibile.
    card_ids: list[str] = Field(min_length=2, max_length=8)


class ComparedEtf(BaseModel):
    card_id: str
    name: str
    has_holdings: bool
    holdings_count: int = 0
    #: Somma dei pesi dello snapshot: quanto del sottostante e' effettivamente coperto.
    weight_sum: float | None = None
    #: Peso delle righe che non sono societa' identificabili (liquidita', crediti,
    #: collaterale: niente ISIN, niente ticker). Escluse dal confronto fra societa'.
    unidentified_weight_pct: float = 0
    #: Data a cui si riferisce lo snapshot usato, come dichiarata dalla fonte.
    snapshot_as_of: str | None = None
    #: Quando lo snapshot e' stato scaricato o importato.
    snapshot_fetched_at: str | None = None


class EtfWeight(BaseModel):
    card_id: str
    card_name: str | None = None
    #: Peso grezzo dentro quell'ETF, non un contributo di portafoglio.
    weight_pct: float


class ComparedHolding(BaseModel):
    """Una societa' vista in uno o piu' degli ETF confrontati, col peso in ciascuno."""

    name: str
    isin: str | None = None
    sector: str | None = None
    #: Numero di ETF confrontati che contengono la societa'.
    etf_count: int
    per_etf: list[EtfWeight] = Field(default_factory=list)


class SectorComparisonRow(BaseModel):
    label: str
    #: Vero se il settore e' presente in almeno due degli ETF confrontati.
    shared: bool
    per_etf: list[EtfWeight] = Field(default_factory=list)


class EtfOverlapPair(BaseModel):
    """Quanto due ETF si somigliano nella composizione, non nei prezzi."""

    card_a_id: str
    card_a_name: str
    card_b_id: str
    card_b_name: str
    #: somma dei min(peso_a, peso_b) sulle societa' in comune: la quota di patrimonio
    #: investita negli stessi titoli con lo stesso peso. E' un *minimo* se la copertura
    #: non e' piena (vedi `exact`).
    overlap_pct: float
    #: Stessa misura sui settori, esclusi i non classificati. None quando uno dei due
    #: ETF non ha nessuna riga classificata: li' la sovrapposizione non e' zero, e'
    #: non misurabile.
    sector_overlap_pct: float | None = None
    #: Quante societa' contribuiscono alla sovrapposizione.
    shared_count: int = 0
    #: Quanto pesano, *dentro A*, le societa' che sono anche in B; e viceversa. Sono
    #: le due letture per verso ("il 25% del Momentum e' anche nel Semiconduttori,
    #: che ne e' fatto per l'80%"): overlap <= min(shared_a, shared_b) e
    #: shared_a <= copertura_a. Anch'esse minimi se `exact` e' falso.
    shared_weight_a_pct: float = 0
    shared_weight_b_pct: float = 0
    #: Le due coperture: senza di loro il numero sopra e' fuorviante, perche'
    #: overlap <= min(copertura_a, copertura_b).
    coverage_a_pct: float
    coverage_b_pct: float
    #: Vero solo se entrambi gli snapshot coprono quasi tutto il fondo: altrimenti la
    #: sovrapposizione va letta come "almeno".
    exact: bool


class HoldingsComparison(BaseModel):
    etfs: list[ComparedEtf] = Field(default_factory=list)
    #: Tutte le societa' identificate negli ETF, anche quelle in uno solo, col peso
    #: grezzo in ciascuno: il pannello ne ritaglia le zone (A, A e B, A senza B...).
    companies: list[ComparedHolding] = Field(default_factory=list)
    #: Settori a confronto: peso in ogni ETF, quelli condivisi evidenziati.
    sectors: list[SectorComparisonRow] = Field(default_factory=list)
    #: Quanto si sovrappongono, coppia per coppia. La misura che le tabelle qui sopra
    #: spiegano riga per riga.
    overlaps: list[EtfOverlapPair] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
