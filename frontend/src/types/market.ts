import type { PriceValidationDetails } from "../types/priceValidation";
/** "borsaitaliana" e' la fonte delle obbligazioni quotate sul MOT: le uniche che
 *  ne' Morningstar ne' Yahoo quotano per ISIN. */
export type ProviderLiteral = "yahoo" | "morningstar" | "borsaitaliana";
export type SeriesProviderLiteral = ProviderLiteral | "composite";
export type AnalysisProviderLiteral = ProviderLiteral | "mixed" | "composite";
export type RollingWindowUnit = "day" | "month" | "year";
export type RollingWindowPosition = "start" | "end";
export type MaxStartStrategy = "oldest" | "newest";
/** In euro ai cambi in cache (include il rendimento di cambio) o nella valuta di quotazione. */
export type AnalysisCurrencyMode = "eur" | "native";

export interface AnalysisInstrumentInput {
  provider: ProviderLiteral;
  symbol: string;
  /** Leva ribilanciata ogni giorno (rendimento giornaliero × leva), senza costo
   *  del finanziamento. Assente vale 1. */
  leverage?: number;
  /** La scheda da cui viene la voce: la serie si cerca fra le sue fonti. */
  card_id?: string;
}

export interface AnalysisPortfolioInput {
  portfolio_id: string;
  /** Aggiunge al confronto anche le singole posizioni, ognuna come serie a sé. */
  include_components?: boolean;
}

export interface QuoteResult extends PriceValidationDetails {
  symbol: string;
  price?: number | null;
  currency?: string | null;
  previous_close?: number | null;
  change_pct?: number | null;
  exchange?: string | null;
  /** Istante di mercato dell'ultimo prezzo, non della lettura. */
  quoted_at?: string | null;
  fetched_at: string;
  error?: string | null;
  /** Perché manca il prezzo senza che sia un errore (mercato chiuso). */
  note?: string | null;
}

export interface MorningstarSessionInfo {
  path: string;
  max_age_hours: number;
  status: "ok" | "expired" | "missing" | "invalid" | "incomplete" | "refreshed" | string;
  created_at?: string | null;
  age_hours?: number | null;
  cookie_count: number;
}

export interface SearchResult {
  provider: ProviderLiteral;
  symbol: string;
  display_name: string;
  secondary_identifier?: string | null;
  exchange_name?: string | null;
  quote_type?: string | null;
  currency?: string | null;
  /** Indice del listing nei risultati Morningstar: identifica QUALE quotazione. */
  item_range?: number;
}

export interface SearchResponse {
  provider: ProviderLiteral;
  query: string;
  results: SearchResult[];
}

export interface PriceCoverage {
  last_attempt_at?: string | null;
  last_attempt_status?: string | null;
  last_success_at?: string | null;
  last_valid_date?: string | null;
  price_basis?: string | null;
  /** Con la scheda: la fonte che l'analisi userà, che può essere un'altra. */
  provider: PriceSeriesProvider;
  symbol: string;
  min_date?: string | null;
  max_date?: string | null;
  row_count: number;
  last_fetched_at?: string | null;
}

/** Provider sotto cui una scheda tiene i prezzi: include il binario "manual". */
export type PriceSeriesProvider = ProviderLiteral | "manual";

/** Un punto della serie grezza, con il flag di esclusione. */
export interface PricePoint {
  trade_date: string;
  price?: number | null;
  excluded: boolean;
  exclusion_reason?: string | null;
  /** Solo per i prezzi scritti a mano. */
  note?: string | null;
}

/** Uno spike proposto per la revisione (non ancora escluso). */
export interface PriceAnomalyCandidate {
  trade_date: string;
  price: number;
  prev_price?: number | null;
  next_price?: number | null;
  /** Variazione del giorno in percentuale. */
  pct_change: number;
  /** "spike-rientro" oppure "ultimo-punto" (da verificare, senza il domani). */
  reason: string;
}

/** Un punto gia' marcato come anomalo. */
export interface PriceExclusionItem {
  trade_date: string;
  reason?: string | null;
  created_at?: string | null;
  created_by?: string | null;
}

export interface PriceSeriesResponse {
  card_id: string;
  provider: string;
  symbol: string;
  points: PricePoint[];
  candidates: PriceAnomalyCandidate[];
  exclusions: PriceExclusionItem[];
}

/** Una fonte dei prezzi di una scheda, nell'ordine in cui la app le legge. */
export interface PriceSource {
  provider: PriceSeriesProvider;
  label: string;
  symbol: string;
  row_count: number;
  min_date?: string | null;
  max_date?: string | null;
  last_attempt_at?: string | null;
  last_attempt_status?: string | null;
  last_success_at?: string | null;
  excluded_count: number;
  /** La serie che valorizza: quella dell'ultimo prezzo, se ha uno storico. */
  in_use: boolean;
  /** La serie total return di Confronto, benchmark, regressioni e fattori:
   *  la più lunga fra le aggiornate. */
  analysis?: boolean;
  /** La fonte da cui si scarica. */
  primary: boolean;
}

export interface PriceSourcesResponse {
  card_id: string;
  in_use: PriceSeriesProvider | null;
  sources: PriceSource[];
}

export interface PriceExclusionResponse {
  card_id: string;
  provider: string;
  trade_date: string;
  excluded: boolean;
}

/** La copertura della cache: quanto storico c'è, e fino a quando. */
export interface CoverageWindow {
  min_date?: string | null;
  max_date?: string | null;
  row_count: number;
  last_fetched_at?: string | null;
}

export interface PriceRefreshResult extends PriceValidationDetails {
  symbol: string;
  /** "unchanged" NON è un errore: il fornitore ha risposto, ma non c'era niente di
   *  nuovo. Fuori dai giorni di borsa è la norma; se però la serie è ferma da
   *  settimane, il titolo probabilmente non quota più — e il messaggio lo dice.
   *  "skipped" è un'altra cosa ancora: non si è chiesto niente, perché la serie
   *  arrivava già all'ultima seduta chiusa. */
  status: "updated" | "unchanged" | "skipped" | "error";
  /** Righe spedite dal fornitore. Non è quante ne sono entrate: i prezzi si scrivono
   *  in upsert, e ri-scaricare le stesse righe non ne aggiunge nessuna. */
  rows_received: number;
  /** Righe davvero entrate in cache: è questo che dice se qualcosa è cambiato. */
  new_rows: number;
  last_date?: string | null;
  stale_days?: number | null;
  /** La serie è ferma da tanto: forse il titolo non quota più. È un giudizio del
   *  backend, dove la soglia vive in un posto solo — qui non si ri-deriva. */
  dormant: boolean;
  before: CoverageWindow;
  after: CoverageWindow;
  message?: string | null;
}

export interface PriceRefreshResponse {
  provider: ProviderLiteral;
  start_date: string;
  end_date: string;
  results: PriceRefreshResult[];
}

export interface InstrumentSummary {
  symbol: string;
  provider: SeriesProviderLiteral;
  /** La fonte letta davvero, quando la voce viene da una scheda ed è un'altra. */
  source_provider?: PriceSeriesProvider | null;
  analysis_key?: string | null;
  display_name?: string | null;
  /** Etichetta breve per la legenda: ticker per ETF/azioni/indici, nome
   *  abbreviato altrimenti. La chiave dati resta analysis_key. */
  label?: string | null;
  currency?: string | null;
  quote_type?: string | null;
  exchange_name?: string | null;
  first_date: string;
  last_date: string;
  last_fetched_at?: string | null;
  observations: number;
  /** La leva applicata alla serie: 1 se non c'è. */
  leverage?: number;
  /** Valorizzati solo per le posizioni di un portafoglio espanso: la chiave del
   *  portafoglio che le contiene, il peso, e quanti punti percentuali del
   *  rendimento del portafoglio vengono da questa posizione. La somma dei
   *  contributi è il rendimento del portafoglio, ribilanciamento compreso. */
  parent_key?: string | null;
  weight_pct?: number | null;
  contribution_pct?: number | null;
  /** Solo per i portafogli del confronto. */
  portfolio_id?: string | null;
  portfolio_kind?: "model" | "benchmark" | "real" | null;
  /** Da dove viene il risultato: in punti percentuali per un modello, in euro
   *  per un portafoglio reale. */
  contributions?: PositionContribution[] | null;
}

export interface PositionContribution {
  name: string;
  card_id?: string | null;
  weight_pct?: number | null;
  return_pct?: number | null;
  contribution_pct?: number | null;
  contribution_eur?: number | null;
}

export interface AnalysisResponse {
  provider: AnalysisProviderLiteral;
  requested_symbols: string[];
  base_date?: string | null;
  analysis_period: {
    start_date: string;
    end_date: string;
    effective_start_date?: string;
  };
  rolling_window: {
    value: number;
    unit: RollingWindowUnit;
    label: string;
    position: RollingWindowPosition;
  };
  normalized_series: Array<Record<string, number | string | null>>;
  rolling_returns: Array<Record<string, number | string | null>>;
  drawdown_series: Array<Record<string, number | string | null>>;
  instruments: InstrumentSummary[];
  metrics: Array<Record<string, number | string | null>>;
  correlation_matrix: Array<Record<string, number | string | null>>;
  /** Il tasso dello Sharpe: l'€STR della BCE dal giorno `since`, zero o quello della richiesta. */
  risk_free?: { source: "estr" | "zero" | "fixed"; since?: string; until?: string; rate_pct?: number };
  notes: string[];
}

export interface ComparedEtf {
  card_id: string;
  name: string;
  has_holdings: boolean;
  holdings_count: number;
  /** Somma dei pesi dello snapshot: copertura del sottostante. */
  weight_sum?: number | null;
  /** Peso delle righe che non sono societa' (liquidita', crediti, collaterale). */
  unidentified_weight_pct: number;
  /** Data a cui si riferisce lo snapshot usato, come dichiarata dalla fonte. */
  snapshot_as_of?: string | null;
  /** Quando lo snapshot e' stato scaricato o importato. */
  snapshot_fetched_at?: string | null;
}

export interface EtfWeight {
  card_id: string;
  card_name?: string | null;
  /** Peso grezzo dentro quell'ETF, non un contributo di portafoglio. */
  weight_pct: number;
}

/** Una società vista in uno o più degli ETF confrontati, col peso in ciascuno. */
export interface ComparedHolding {
  name: string;
  isin?: string | null;
  sector?: string | null;
  etf_count: number;
  per_etf: EtfWeight[];
}

export interface SectorComparisonRow {
  label: string;
  shared: boolean;
  per_etf: EtfWeight[];
}

export interface EtfOverlapPair {
  card_a_id: string;
  card_a_name: string;
  card_b_id: string;
  card_b_name: string;
  /** Somma dei min(peso_a, peso_b): quanto patrimonio e' investito negli stessi titoli. */
  overlap_pct: number;
  /** Stessa misura sui settori, esclusi i non classificati. null se non misurabile. */
  sector_overlap_pct?: number | null;
  shared_count: number;
  /** Quanto pesano dentro A le società che sono anche in B (e viceversa): la lettura per verso. */
  shared_weight_a_pct: number;
  shared_weight_b_pct: number;
  coverage_a_pct: number;
  coverage_b_pct: number;
  /** Falso se gli snapshot sono troncati: allora la sovrapposizione e' un "almeno". */
  exact: boolean;
}

export interface HoldingsComparison {
  etfs: ComparedEtf[];
  /** Tutte le società identificate, anche quelle in un solo ETF. */
  companies: ComparedHolding[];
  sectors: SectorComparisonRow[];
  overlaps: EtfOverlapPair[];
  notes: string[];
}
