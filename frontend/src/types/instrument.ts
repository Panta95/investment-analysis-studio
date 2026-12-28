import type { CategoryId } from "./organization";
export type HoldingsDownloadPolicy = "enabled" | "paused" | "not_applicable";
export type CardIdentifierType = "isin" | "ticker" | "name" | "unknown";
export type InstrumentType = "etf" | "fund" | "stock" | "bond" | "index" | "certificate";
export type InstrumentCardStatus = "draft" | "active" | "needs_review" | "archived";
type BondIssuerType = "government" | "supranational" | "corporate";
type CouponFrequency = "annual" | "semiannual" | "quarterly";

export interface InstrumentSearchResult {
  symbol?: string | null;
  isin?: string | null;
  item_range: number;
  morningstar_security_id?: string | null;
  morningstar_performance_id?: string | null;
  morningstar_fund_id?: string | null;
  morningstar_master_portfolio_id?: string | null;
  morningstar_universe?: string | null;
  name: string;
  issuer?: string | null;
  exchange?: string | null;
  currency?: string | null;
  quote_type?: string | null;
  source: string;
  confidence: number;
  warnings: string[];
  raw: Record<string, unknown>;
}

export interface InstrumentSearchResponse {
  query: string;
  query_type: CardIdentifierType;
  results: InstrumentSearchResult[];
  warnings: string[];
}

export interface InstrumentLinkInput {
  link_type:
    | "issuer_page"
    | "issuer_holdings_download"
    | "sec_search"
    | "sec_nport"
    | "factsheet"
    | "kiid"
    | "manual";
  label: string;
  url: string;
  format: "html" | "csv" | "xlsx" | "json" | "pdf" | "unknown";
  issuer?: string | null;
  is_preferred: boolean;
  notes?: string | null;
}

export interface InstrumentCardBase {
  holdings_download_policy?: HoldingsDownloadPolicy;
  price_provider?: "yahoo" | "morningstar" | "borsaitaliana" | null;
  primary_identifier: string;
  primary_identifier_type: CardIdentifierType;
  instrument_type: InstrumentType;
  canonical_symbol?: string | null;
  yahoo_symbol?: string | null;
  isin?: string | null;
  morningstar_security_id?: string | null;
  morningstar_performance_id?: string | null;
  morningstar_fund_id?: string | null;
  morningstar_master_portfolio_id?: string | null;
  morningstar_universe?: string | null;
  name?: string | null;
  issuer?: string | null;
  domicile?: string | null;
  currency?: string | null;
  exchange?: string | null;
  quote_type?: string | null;
  asset_class?: string | null;
  expense_ratio?: number | null;
  distribution_policy?: string | null;
  total_return?: boolean | null;
  description?: string | null;
  sector?: string | null;
  country?: string | null;
  maturity_date?: string | null;
  coupon_rate?: number | null;
  coupon_frequency?: CouponFrequency | null;
  issuer_type?: BondIssuerType | null;
  redemption_price?: number | null;
  /** Data e prezzo di emissione (percento del nominale): lo scarto di emissione
   *  fra prezzo di emissione e rimborso è reddito di capitale, non plusvalenza. */
  issue_date?: string | null;
  issue_price?: number | null;
  /** Rendimento fisso in % annuo, composto a ogni anniversario di issue_date (la
   *  decorrenza) da issue_price: i prezzi si calcolano invece di scaricarsi
   *  (una polizza a gestione separata). null = nessun rendimento fisso. */
  fixed_yield?: number | null;
  /** La categoria che lo strumento prende dove nessuno ne sceglie un'altra. */
  default_category?: CategoryId | null;
  /** Taglio minimo negoziabile (nominale): un BTP si compra a multipli di 1.000.
   *  null = non dichiarato, e allora le quantità consigliate restano frazionarie. */
  min_lot?: number | null;
  /** Come si contano i giorni del rateo ("ACT/ACT (PERIODIC BASIS)", "ACT/365"):
   *  lo dichiara Borsa Italiana titolo per titolo. null = non lo sappiamo. */
  day_count_convention?: string | null;
  /** "clean" = corso secco, il rateo va sommato al prezzo; "dirty" = tel quel,
   *  il rateo è già dentro. null = non lo sappiamo. */
  quotation_mode?: "clean" | "dirty" | null;
  /** Il titolo, il paniere o l'indice da cui dipende il rimborso del certificato. */
  underlying?: string | null;
  /** Tipologia ACEPI: "Express", "Equity Protection", "Cash Collect". */
  certificate_type?: string | null;
  /** Classe ACEPI: che promessa fa sul capitale. */
  certificate_class?: string | null;
  /** Sotto questa percentuale del valore iniziale la protezione salta. */
  capital_barrier_pct?: number | null;
  /** Il nominale su cui si misura il rimborso. Il prezzo resta in euro per pezzo. */
  nominal_value?: number | null;
  /** Il valore iniziale del sottostante da cui si contano barriere e payoff. */
  strike?: number | null;
  /** Se può essere richiamato prima della scadenza. */
  autocallable?: boolean | null;
  first_trading_date?: string | null;
  last_trading_date?: string | null;
  /** "SEDX" o "ETLX": su quale dei due mercati è quotato. */
  listing_market?: string | null;
  provider_source?: string | null;
  morningstar_item_range: number;
  status: InstrumentCardStatus;
  notes?: string | null;
}

export interface InstrumentCardDraft extends InstrumentCardBase {
  raw_sources: Record<string, unknown>;
  issuer_url?: string | null;
  missing_fields: string[];
  warnings: string[];
  /** Campo → fonte (borsaitaliana, mef, simpletools) per obbligazioni e certificati. */
  field_sources?: Record<string, string>;
}

export interface InstrumentCardPreviewResponse {
  draft: InstrumentCardDraft;
  link_candidates: InstrumentLinkInput[];
  warnings: string[];
}

export interface InstrumentCardSummary extends InstrumentCardBase {
  usage?: import("../components/CardLifecycle").CardUsageData | null;
  id: string;
  created_at: string;
  updated_at: string;
  link_count: number;
  snapshot_count: number;
  selected_snapshot_id?: string | null;
}

/** Una cosa da controllare in una scheda (services/card_market.py). */
export interface CardCheck {
  kind: "card_review" | "suspect_prices" | "stale_price" | "stale_holdings" | "no_prices";
  count?: number;
  date?: string;
}

/** Come sta sul mercato una scheda: l'elenco ne usa prezzo, giorno, anno e avvisi. */
export interface CardMarket {
  price: number | null;
  price_date: string | null;
  is_live: boolean;
  quoted_at?: string | null;
  source?: string | null;
  /** Che prezzo è: quotazione, NAV, chiusura o manuale. */
  kind?: "quote" | "nav" | "close" | "manual" | null;
  /** L'ultimo controllo riuscito della fonte; per una quotazione, la lettura. */
  checked_at?: string | null;
  /** Assente quando prezzo e chiusura precedente verrebbero da fonti diverse. */
  day_change_pct: number | null;
  one_year_pct?: number | null;
  spark?: number[];
  checks: CardCheck[];
  /** Solo nella Panoramica della scheda. */
  returns?: Partial<Record<"1m" | "ytd" | "1y" | "3y" | "5y", number | null>>;
  risk?: { volatility_pct: number | null; max_drawdown_pct: number | null; low: number | null; high: number | null };
  first_date?: string;
  /** Solo per le obbligazioni: rendimento comprando oggi, rateo e cedole per 100. */
  bond?: BondMarket | null;
}

export interface BondMarket {
  maturity_date: string | null;
  /** Aliquota del tuo profilo fiscale per la scheda, in percento. */
  tax_rate: number | null;
  /** Rendimenti annui a scadenza come frazione (0,042 = 4,2 %). */
  gross_yield: number | null;
  net_yield: number | null;
  /** Rateo lordo per 100 di nominale al regolamento di oggi. */
  accrued: number;
  redemption: number;
  coupon_per_100: number;
  coupons: string[];
}

/** La tua posizione nello strumento, sommata sui portafogli reali (card_position.py). */
export interface CardPosition {
  card_id: string;
  held: boolean;
  traded: boolean;
  total: {
    quantity: number; cost_basis: number; market_value: number | null; unrealized_pnl: number | null;
    unrealized_pnl_pct: number | null; realized_pnl: number; dividends: number; coupons: number;
    accrued_interest: number; taxes_paid: number; avg_price: number | null;
  };
  portfolios: { portfolio_id: string; portfolio_name: string; open: boolean; quantity: number; market_value: number | null }[];
}

export interface InstrumentCardOverviewItem extends InstrumentCardSummary {
  market: CardMarket;
}

export interface InstrumentCardOverviewResponse {
  results: InstrumentCardOverviewItem[];
  prices_date: string | null;
  prices_time: string | null;
}

export interface InstrumentCardDetail extends InstrumentCardSummary {
  raw_sources: Record<string, unknown>;
  links: Array<InstrumentLinkInput & { id: string; card_id: string }>;
  holdings_sources: Array<Record<string, unknown>>;
  holding_snapshots: HoldingSnapshot[];
  selected_snapshot?: HoldingSnapshot | null;
  /** Ripartizione azionario/obbligazionario/liquidità dichiarata dal fondo. */
  asset_allocation?: Record<string, unknown> | null;
  /** La ripartizione scritta a mano, che vince su quella del fondo. */
  exposure_override?: ExposureOverride | null;
  /** La ripartizione che vale, con leva e finanziamento. */
  exposure?: InstrumentExposure | null;
}

/** Classi della ripartizione manuale, in percentuale del controvalore. */
export const EXPOSURE_FIELDS = ["equity", "bond", "cash", "gold", "commodity", "other"] as const;
export type ExposureField = (typeof EXPOSURE_FIELDS)[number];

export type ExposureOverride = Record<ExposureField, number> & {
  notes?: string | null;
  updated_at?: string;
};

export interface InstrumentExposure {
  /** Liquidità negativa = finanziamento di uno strumento a leva. */
  shares: Record<string, number>;
  source: string;
  as_of?: string | null;
  financing_pct: number;
  gross_pct: number;
  leverage: number;
  leveraged: boolean;
}

export type InstrumentCardConflictCode =
  | "exact_listing_exists"
  | "same_instrument_other_listing"
  | "listing_identifier_conflict";

export interface InstrumentCardConflictSummary {
  id?: string | null;
  name?: string | null;
  instrument_type?: InstrumentType | null;
  isin?: string | null;
  canonical_symbol?: string | null;
  yahoo_symbol?: string | null;
  morningstar_security_id?: string | null;
  exchange?: string | null;
  currency?: string | null;
}

export interface InstrumentCardConflictDetail {
  code: InstrumentCardConflictCode;
  message: string;
  existing_cards: InstrumentCardConflictSummary[];
  requested_listing: InstrumentCardConflictSummary;
}

export interface InstrumentCardListResponse {
  results: InstrumentCardSummary[];
  limit: number;
  offset: number;
  total: number;
}

export type InstrumentCardCreatePayload = Omit<InstrumentCardBase, "status" | "instrument_type"> & {
  status?: InstrumentCardStatus;
  instrument_type?: InstrumentType;
  allow_additional_listing?: boolean;
  links: InstrumentLinkInput[];
  raw_sources: Record<string, unknown>;
};

export type InstrumentCardUpdatePayload = Partial<InstrumentCardCreatePayload>;

export type HoldingSourceType =
  | "morningstar"
  | "manual_csv"
  | "openbb"
  | "issuer"
  | "sec"
  | "alpha_vantage";

export interface HoldingRefreshPayload {
  source_type: HoldingSourceType;
  provider?: string | null;
  symbol?: string | null;
  item_range?: number | null;
  download_url?: string | null;
  csv_text?: string | null;
  file_name?: string | null;
  limit?: number;
  set_as_selected?: boolean;
}

export interface HoldingSnapshotRow {
  id?: string | null;
  snapshot_id?: string | null;
  position?: number | null;
  symbol?: string | null;
  name?: string | null;
  isin?: string | null;
  cusip?: string | null;
  sedol?: string | null;
  country?: string | null;
  sector?: string | null;
  currency?: string | null;
  security_type?: string | null;
  asset_class?: string | null;
  weight_pct?: number | null;
  shares?: number | string | null;
  market_value?: number | string | null;
  raw: Record<string, unknown>;
}

interface HoldingSnapshotExposureItem {
  label: string;
  weight_pct: number;
}

export interface HoldingSnapshotExposures {
  source: string;
  basis?: string | null;
  sector_as_of?: string | null;
  geography_as_of?: string | null;
  sectors: HoldingSnapshotExposureItem[];
  countries: HoldingSnapshotExposureItem[];
  regions: HoldingSnapshotExposureItem[];
}

export interface HoldingSnapshot {
  id: string;
  card_id: string;
  content_hash?: string | null;
  /** Vero se l'aggiornamento ha ritrovato una composizione identica: nessun doppione salvato. */
  unchanged?: boolean;
  source_type: HoldingSourceType;
  provider?: string | null;
  source_url?: string | null;
  source_label?: string | null;
  as_of?: string | null;
  fetched_at: string;
  rows_count: number;
  weight_sum?: number | null;
  currency?: string | null;
  status: "ok" | "partial" | "error" | "needs_review";
  is_selected: boolean;
  diagnostics: Record<string, unknown>;
  raw_metadata: Record<string, unknown>;
  exposures?: HoldingSnapshotExposures | null;
  notes?: string | null;
  rows: HoldingSnapshotRow[];
}
