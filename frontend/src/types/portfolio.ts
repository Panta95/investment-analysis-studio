import type { PriceValidationDetails } from "./priceValidation";
import type { PricesAsOf } from "./wealth";
export type PortfolioAllocationMode = "shares" | "weight";
export type PortfolioKind = "portfolio" | "benchmark" | "real";
export type PortfolioRebalancing = "none" | "daily" | "monthly" | "quarterly" | "yearly";

export type ModelConstructionMode = "instruments" | "categories";
export type ModelSort = "manual" | "weight";
export interface ModelCategory {
  id: string;
  name: string;
  parent_id: string | null;
  weight_pct: number;
  sort_order: number;
  /** Spenta, esce dal modello e le altre si riportano a 100; assente = accesa. */
  enabled?: boolean;
}
interface ModelConfiguration {
  construction_mode?: ModelConstructionMode;
  categories?: ModelCategory[];
  category_sort?: ModelSort;
  position_sort?: ModelSort;
}

export interface PortfolioPositionInput {
  category_id?: string | null;
  relative_weight_pct?: number | null;
  /** Nei modelli per categorie, l'alternativa al relativo: la quota sul portafoglio intero. */
  absolute_weight_pct?: number | null;
  sort_order?: number;
  card_id: string;
  shares?: number | null;
  weight_pct?: number | null;
  /**
   * Una posizione spenta resta salvata ma non conta: e' fuori dai pesi, dalla
   * composizione, dalla serie in Analisi e dal riallineamento. Assente = accesa.
   */
  enabled?: boolean;
}

export interface PortfolioPosition extends PortfolioPositionInput {
  id: string;
  card_name?: string | null;
  isin?: string | null;
  canonical_symbol?: string | null;
  yahoo_symbol?: string | null;
  instrument_type?: string | null;
  currency?: string | null;
  card_status?: string | null;
  selected_snapshot_id?: string | null;
}

export interface PortfolioSummary extends ModelConfiguration {
  id: string;
  name: string;
  description?: string | null;
  kind: PortfolioKind;
  allocation_mode: PortfolioAllocationMode;
  rebalancing: PortfolioRebalancing;
  account_id?: string | null;
  /** Benchmark ricordato: alternativi, al piu' uno dei due e' valorizzato. */
  benchmark_card_id?: string | null;
  benchmark_portfolio_id?: string | null;
  /** Il modello inseguito: cio' che il portafoglio *vorrebbe* essere. */
  model_portfolio_id?: string | null;
  target_model_id?: string | null;
  /** La rata fissa del PAC, se il portafoglio ne segue uno. */
  pac_amount?: number | null;
  /** La cifra che un modello ripartisce, per leggerne i pesi in euro. */
  target_amount?: number | null;
  position_count: number;
  /** Quante posizioni sono accese: le altre restano scritte ma non contano. */
  enabled_position_count: number;
  created_at: string;
  updated_at: string;
}

export interface PortfolioDetail extends PortfolioSummary {
  allocation_complete?: boolean;
  allocation_issues?: string[];
  /** Le somme come inserite, prima di riportarle a 100. */
  allocation_input_total?: number | null;
  category_input_totals?: Record<string, number>;
  positions: PortfolioPosition[];
}

export interface PortfolioListResponse {
  results: PortfolioSummary[];
  total: number;
}

export interface PortfolioCreatePayload extends ModelConfiguration {
  name: string;
  description?: string | null;
  kind?: PortfolioKind;
  allocation_mode?: PortfolioAllocationMode;
  rebalancing?: PortfolioRebalancing;
  account_id?: string | null;
  target_amount?: number | null;
  positions?: PortfolioPositionInput[];
}

export interface PortfolioUpdatePayload extends ModelConfiguration {
  name?: string;
  description?: string | null;
  kind?: PortfolioKind;
  allocation_mode?: PortfolioAllocationMode;
  rebalancing?: PortfolioRebalancing;
  account_id?: string | null;
  /** null azzera il benchmark: vanno mandati entrambi, sono alternativi. */
  benchmark_card_id?: string | null;
  benchmark_portfolio_id?: string | null;
  /** null stacca il modello: il portafoglio non insegue piu' nessuna allocazione. */
  model_portfolio_id?: string | null;
  target_model_id?: string | null;
  /** null azzera la rata: il portafoglio non segue piu' un PAC. */
  pac_amount?: number | null;
  /** null azzera la cifra target. */
  target_amount?: number | null;
  positions?: PortfolioPositionInput[];
}

export interface PortfolioCompositionPosition {
  card_id: string;
  card_name?: string | null;
  isin?: string | null;
  canonical_symbol?: string | null;
  instrument_type?: string | null;
  sector?: string | null;
  country?: string | null;
  currency?: string | null;
  shares?: number | null;
  input_weight_pct?: number | null;
  last_price?: number | null;
  price_date?: string | null;
  /** Il prezzo è una quotazione di adesso e non una chiusura. */
  price_is_live?: boolean;
  market_value?: number | null;
  weight_pct: number;
  holdings_available: boolean;
  holdings_coverage_pct?: number | null;
  warnings: string[];
}

export interface PortfolioExposureItem {
  label: string;
  weight_pct: number;
  count: number;
}

/** Geografia e settori di una sola classe di attivo, riportati a 100 su se stessa. */
export interface AssetClassExposure {
  asset_class: string;
  label: string;
  /** Quanto pesa la classe nel portafoglio. */
  weight_pct: number;
  /** Quanta parte della classe ha una ripartizione pubblicata dal fondo. */
  coverage_pct: number;
  countries: PortfolioExposureItem[];
  sectors: PortfolioExposureItem[];
  regions: PortfolioExposureItem[];
}

export interface PortfolioCompanyItem {
  name: string;
  isin?: string | null;
  symbol?: string | null;
  sector?: string | null;
  country?: string | null;
  weight_pct: number;
  instrument_count: number;
}

export interface OverlapContribution {
  card_id: string;
  card_name?: string | null;
  weight_pct: number;
}

export interface CompanyOverlapItem {
  name: string;
  isin?: string | null;
  weight_pct: number;
  contributions: OverlapContribution[];
}

export interface ConcentrationSummary {
  top10_weight_pct: number;
  hhi: number;
  distinct_holdings: number;
}

export interface PortfolioComposition {
  portfolio_id: string;
  name: string;
  allocation_mode: PortfolioAllocationMode;
  total_market_value?: number | null;
  currency?: string | null;
  positions: PortfolioCompositionPosition[];
  countries: PortfolioExposureItem[];
  sectors: PortfolioExposureItem[];
  /** Macroaree geografiche (Americhe, Europa, Asia...): dagli aggregati Morningstar,
   *  non ricavabili dalle holdings. Vuota se nessuna scheda le espone. */
  regions: PortfolioExposureItem[];
  /** Valuta dei titoli sottostanti, non della scheda che li contiene. */
  currencies: PortfolioExposureItem[];
  /** Azionario / obbligazionario / liquidità, dichiarati dal fondo. */
  asset_classes: PortfolioExposureItem[];
  /** Le stesse distribuzioni, ma di una classe per volta. Solo le classi che hanno
   *  qualcosa da mostrare: liquidità, oro e materie prime non hanno una geografia. */
  by_asset_class: AssetClassExposure[];
  companies: PortfolioCompanyItem[];
  /** Società presenti in più di una scheda. */
  overlaps: CompanyOverlapItem[];
  concentration: ConcentrationSummary;
  holdings_coverage_pct: number;
  asset_class_coverage_pct: number;
  /** Peso di liquidita', crediti e collaterale: righe senza ISIN ne' ticker, escluse
   *  dai conteggi "societa'" (elenco, sovrapposizione, concentrazione). */
  unidentified_weight_pct: number;
  /** Finanziamento implicito degli strumenti a leva, in positivo: 50 con 100% di NTSG. */
  financing_pct?: number;
  warnings: string[];
}

export interface FxRefreshResult extends PriceValidationDetails {
  currency: string;
  /** Le stesse quattro voci dei prezzi: "skipped" = non gli si è chiesto niente
   *  (era già all'ultima seduta, o lo si era appena chiesto), "unchanged" = si è
   *  chiesto e non c'era niente di nuovo. */
  status: "updated" | "unchanged" | "skipped" | "error";
  rate?: number | null;
  rate_date?: string | null;
  message?: string | null;
}

export interface FxRefreshResponse {
  base_currency: string;
  results: FxRefreshResult[];
}

/** Una categoria con il suo peso nella composizione di un modello. */
export interface ModelCategoryWeight { id: string; label: string; weight_pct: number }

export interface ModelUsage {
  analyses: string[];
  projects: { id: string; name: string }[];
  benchmark_of: { id: string; name: string; kind: PortfolioKind }[];
  target_of: { id: string; name: string; kind: PortfolioKind }[];
}

/** Una riga dei "Modelli per l'analisi" (GET /api/models/overview). */
export interface ModelOverviewItem {
  id: string;
  name: string;
  description: string | null;
  kind: Exclude<PortfolioKind, "real">;
  construction_mode: ModelConstructionMode;
  allocation_mode: PortfolioAllocationMode;
  rebalancing: PortfolioRebalancing;
  target_amount: number | null;
  position_count: number;
  enabled_position_count: number;
  complete: boolean;
  issues: string[];
  categories: ModelCategoryWeight[];
  usage: ModelUsage;
  one_year_pct: number | null;
  spark: number[];
  series_error: string | null;
}

/** Lo stato di un portafoglio reale rispetto al suo obiettivo. */
export interface TargetPortfolioStatus {
  portfolio_id: string;
  name: string;
  account_name: string | null;
  target_model_id: string | null;
  model_portfolio_id: string | null;
  status: "within" | "out" | "no_band" | "unavailable";
  out_of_band: { label: string; kind: "category" | "instrument"; direction: "sotto" | "sopra"; drift_pp: number | null }[];
  market_value: number | null;
}

export interface ModelsOverview {
  end_date: string;
  models: ModelOverviewItem[];
  target_status: TargetPortfolioStatus[];
  unassigned: { id: string; name: string }[];
}

/** Come sarebbe andato un modello (GET /api/portfolios/{id}/backtest). */
export interface ModelBacktest {
  start_date: string;
  end_date: string;
  years: number;
  requested_years: number;
  total_return_pct: number;
  annual_return_pct: number | null;
  volatility_pct: number | null;
  max_drawdown_pct: number;
  max_drawdown_date: string | null;
  max_drawdown_peak_date: string | null;
  series: { date: string; value: number }[];
}

/** Una cosa da fare di un portafoglio reale, nella sua card dell'elenco. */
export type PortfolioTodo =
  | { kind: "import_draft"; batch_id: string; created_at: string; rows_to_work: number; row_count: number; document_count: number }
  | { kind: "coupon"; count: number; coupons: { card_name: string | null; coupon_date: string; gross_amount: number }[] }
  | { kind: "stale_prices"; price_date: string; age_days: number }
  | { kind: "lagging_prices"; count: number; positions: { card_name: string | null; price_date: string | null }[] }
  | { kind: "stale_holdings"; count: number }
  | { kind: "no_target" }
  | {
    kind: "out_of_band"; label: string; row_kind: "category" | "instrument"; direction: "sotto" | "sopra";
    actual_pct: number | null; target_pct: number | null; band_pp: number | null; delta_value: number | null; denominator: string;
  }
  | { kind: "out_of_band_more"; count: number };

export interface RealPortfolioCard {
  id: string;
  name: string;
  color_index: number;
  description: string | null;
  account_id: string | null;
  account_name: string | null;
  cash_shared: boolean;
  target: { kind: "categories" | "instruments"; id: string; name: string | null } | null;
  start_date: string | null;
  transaction_count: number;
  last_transaction: { type: string; card_name: string | null; trade_date: string } | null;
  position_count: number;
  market_value: number | null;
  cost_basis: number;
  unrealized_pnl: number | null;
  unrealized_pnl_pct: number | null;
  xirr_pct: number | null;
  one_year: { return_pct: number | null; since: string | null; spark: number[]; error: string | null };
  todo: PortfolioTodo[];
}

export interface RealPortfoliosOverview {
  portfolios: RealPortfolioCard[];
  account_count: number;
  euro_account_count: number;
  market_value: number | null;
  unrealized_pnl: number | null;
  prices_as_of: PricesAsOf | null;
}
