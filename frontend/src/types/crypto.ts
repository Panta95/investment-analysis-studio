/** Sezione Cripto: risposte di /api/crypto (backend/app/services/crypto). */

export type CryptoKind = "coin" | "token" | "liquid_staking" | "stablecoin" | "fiat";
export type Compartment = "available" | "staked" | "unbonding" | "rewards" | "earn" | "locked";
export type Custody = "self" | "platform";
export type SeriesProvider = "yahoo" | "coingecko" | "manual";

export interface CryptoAssetSummary {
  id: string;
  symbol: string;
  name: string;
  kind: CryptoKind;
  coingecko_id: string | null;
  has_logo: boolean;
}

export interface SeriesRef {
  provider: SeriesProvider;
  symbol: string;
  label: string;
}

export type CheckStatus = "ok" | "diverge" | "reviewed" | "no_control" | "no_data" | "no_series" | "not_applicable";

export interface CheckPoint {
  date: string;
  in_use: number | null;
  control: number | null;
  gap: number | null;
  ratio: number | null;
  control_ratio: number | null;
}

export interface PriceCheck {
  status: CheckStatus;
  threshold: number;
  streak_days: number;
  gap: number | null;
  gap_date: string | null;
  streak: number;
  streak_since: string | null;
  flagged_days: number;
  episodes: number;
  compared_days: number;
  reviewed_through: string | null;
  ratio: {
    reference_symbol: string;
    value: number | null;
    date: string | null;
    /** Salti della serie in uso: quella che valorizza. */
    jump_days: number;
    last_jump: string | null;
    /** Salti della serie di controllo: a sbagliare è il controllo. */
    control_jump_days: number;
    status: "stable" | "jumps" | "no_data";
  } | null;
  /** Solo nel dettaglio di un asset. */
  points?: CheckPoint[];
  first_date?: string | null;
}

export interface CryptoAsset extends CryptoAssetSummary {
  fiat_currency: string | null;
  price_provider: SeriesProvider | null;
  price_symbol: string | null;
  anchor: "EUR" | "USD" | null;
  emt_euro: boolean;
  /** Da questo giorno (ora italiana) uno scambio verso l'asset è fiscalmente rilevante
   * (docs/technical/cripto.md §5.2); null: mai. «1970-01-01» vale da sempre. */
  swap_relevant_from: string | null;
  reference_coingecko_id: string | null;
  /** L'asset con cui si somma nella Panoramica (wstETH con ETH); null: da solo. */
  underlying_asset_id: string | null;
  check_reviewed_through: string | null;
  series: SeriesRef | null;
  control_series: SeriesRef | null;
  last_close: number | null;
  last_close_date: string | null;
  current_price: number | null;
  current_at: string | null;
  check: PriceCheck;
  /** I prezzi dell'Excel conservati e dove valgono: «series» sono la serie in uso,
   * «all» valgono sempre (nessuna serie), «before» prima di `until`, «unused» mai (Yahoo). */
  archive: { first_date: string; last_date: string; rows: number; use: "series" | "all" | "before" | "unused"; until: string | null } | null;
  /** Dove vive l'asset sulle reti EVM lette dall'app. */
  contracts: { network: string; contract: string; decimals: number; source: "coingecko" | "linked" }[];
}

export interface CryptoSearchResult {
  coingecko_id: string | null;
  fiat_currency?: string | null;
  symbol: string;
  name: string;
  market_cap_rank: number | null;
  /** L'asset già in anagrafica, se c'è. */
  asset_id: string | null;
}

export interface Holding {
  asset: CryptoAssetSummary;
  compartment: Compartment;
  /** Testo decimale esatto. */
  quantity: string;
  price_eur: number | null;
  value_eur: number | null;
  source: "chain" | "exchange" | "manual";
  observed_at: string;
  /** Solo per i saldi letti: indirizzo e rete della lettura. */
  address_id: string | null;
  network: string | null;
  /** Il contratto, il mint o la denominazione su quella rete; null per la moneta della rete. */
  contract?: string | null;
}

export type Family = "bitcoin" | "evm" | "solana" | "cosmos";
export type AccountType = "native" | "taproot" | "segwit" | "legacy";
export type EvmNetworkId = "ethereum" | "base" | "optimism" | "arbitrum" | "bsc" | "cronos";

export interface BitcoinReadDetail {
  used: number;
  scanned: number;
  pending: string | null;
  funded: { path: string; address: string; transactions: number; satoshi: number }[];
}

export interface EvmReadDetail {
  discovery: { status: "ok" | "error" | "unavailable"; provider?: string; message?: string };
  unrecognized: number;
  failed: string[];
}

export interface ChainReadDetail {
  unrecognized: number;
  /** Solana: i conti dei token letti. */
  tokens?: number;
  /** Cosmos: se il chain-registry ha risposto. */
  registry?: "ok" | "error";
}

export interface AddressRead {
  network: string;
  status: "ok" | "error";
  provider: string | null;
  block: string | null;
  attempted_at: string;
  ok_at: string | null;
  error_code: string | null;
  message: string | null;
  detail: BitcoinReadDetail | EvmReadDetail | ChainReadDetail | null;
}

export interface CryptoAddress {
  id: string;
  venue_id: string;
  family: Family;
  account_type: AccountType | null;
  /** Per un xpub: ["bitcoin"]; Solana: ["solana"]; Cosmos: la catena del prefisso. */
  networks: string[];
  label: string | null;
  /** L'indirizzo intero; un xpub accorciato. */
  display: string;
  fingerprint: string | null;
  created_at: string;
  reads?: AddressRead[];
}

export type ExchangeId = "bybit_eu" | "okx_eea";

interface ExchangeReadDetail {
  /** I conti letti: unified, funding, trading, earn… */
  accounts: string[];
  /** I ticker letti e non riconosciuti: fuori dal valore. */
  unrecognized: string[];
  /** Cosa non si è potuto leggere, o esce dallo spot. */
  notes: string[];
}

/** La chiave API di un exchange come la mostra l'app: mai la chiave, mai il segreto. */
export interface CryptoCredential {
  exchange: ExchangeId;
  exchange_label: string;
  /** Le prime e le ultime cifre della chiave, per riconoscerla. */
  key_hint: string;
  key_label: string | null;
  read_only: boolean;
  /** Gli ambiti che l'exchange dichiara per la chiave. */
  permissions: string[];
  ips: string[];
  expires_at: string | null;
  expires_in_days: number | null;
  checked_at: string;
  status: "ok" | "error" | "never";
  attempted_at: string | null;
  ok_at: string | null;
  error_code: string | null;
  message: string | null;
  detail: ExchangeReadDetail | null;
}

export interface ContainerChange {
  from_year: number;
  container: string | null;
}

export interface CryptoVenue {
  id: string;
  name: string;
  kind: "wallet" | "exchange" | "manual";
  custody: Custody;
  /** Solo per un exchange. */
  exchange: ExchangeId | null;
  note: string | null;
  archived: boolean;
  /** Il contenitore della dichiarazione (riga del quadro W); senza, la venue da sola. */
  tax_container: string | null;
  /** Cambi di contenitore dal 1° gennaio di un anno, dal più vecchio; null = da sola. */
  container_history: ContainerChange[];
  /** Il bollo lo trattiene l'intermediario. */
  stamp_duty_paid: boolean;
  value_eur: number;
  unpriced: number;
  balances_day: string | null;
  holdings: Holding[];
  addresses: CryptoAddress[];
  credential: CryptoCredential | null;
  created_at: string;
}

export interface ExchangeKey {
  api_key: string;
  api_secret: string;
  /** Solo OKX. */
  passphrase?: string | null;
}

export interface AddressInput {
  value: string;
  account_type?: AccountType | null;
  networks?: EvmNetworkId[];
  label?: string | null;
}

export interface ReadOutcome {
  venue_id: string;
  /** null per un exchange. */
  address_id: string | null;
  network: string | null;
  exchange?: ExchangeId | null;
  status: "ok" | "error";
  provider?: string;
  block?: string | null;
  message?: string | null;
  error_code?: string;
}

export interface ReadReport {
  reads: ReadOutcome[];
  ok: number;
  failed: number;
}

export interface CheckRead {
  venue_id: string;
  venue_name: string;
  archived: boolean;
  address: CryptoAddress;
  network: string;
  network_label: string;
  indexer: string | null;
  status: "ok" | "error" | "never";
  provider: string | null;
  block: string | null;
  attempted_at: string | null;
  ok_at: string | null;
  error_code: string | null;
  message: string | null;
  detail: BitcoinReadDetail | EvmReadDetail | null;
}

export interface UnknownToken {
  network: string;
  network_label: string;
  contract: string;
  symbol: string | null;
  name: string | null;
  decimals: number | null;
  /** Un token Cosmos fuori dal chain-registry: decimali ignoti, quantità grezza. */
  raw_quantity: boolean;
  spam: boolean;
  /** Cosa ha detto CoinGecko del contratto; null se non lo conosce o non è stato chiesto. */
  coingecko_id: string | null;
  looked_up: boolean;
  /** L'asset in anagrafica con quell'id CoinGecko, se c'è già. */
  asset_id: string | null;
  /** null per un token ignorato che non si legge più. */
  quantity: string | null;
  where: { venue_id: string; venue_name: string; address: string | null; observed_at: string }[];
  ignored: boolean;
}

/** L'esito dell'ultima lettura di un exchange, con la sua chiave. */
export interface ExchangeCheck extends Partial<CryptoCredential> {
  venue_id: string;
  venue_name: string;
  archived: boolean;
  status: "ok" | "error" | "never";
}

/** Un ticker letto da un exchange e non riconosciuto: fuori dal valore. */
export interface UnknownTicker {
  source: ExchangeId;
  source_label: string;
  ticker: string;
  quantity: string;
  where: { venue_id: string; venue_name: string; observed_at: string }[];
}

export interface CryptoChecks {
  reads: CheckRead[];
  exchanges: ExchangeCheck[];
  tickers: UnknownTicker[];
  tokens: UnknownToken[];
  ignored: UnknownToken[];
  networks: { id: string; label: string; rpc: string; indexer: string | null }[];
}

/** Lo stesso indirizzo Cosmos sulle altre catene, con la venue manuale da proporre. */
export interface CosmosSiblings {
  network: string;
  network_label: string;
  address: string;
  siblings: { network: string; network_label: string; address: string; exists: boolean | null; venue_id: string | null }[];
  venues: { id: string; name: string }[];
}

export interface ProviderCheckRow {
  provider: string | null;
  role: string;
  network: string | null;
  network_label: string | null;
  status: "ok" | "error" | "unavailable";
  ms?: number;
  detail?: string | null;
  message?: string;
  error_code?: string;
}

export interface ProviderCheckReport {
  checks: ProviderCheckRow[];
  ok: number;
  failed: number;
}

export interface AssetPosition {
  asset: CryptoAssetSummary;
  quantity: string;
  price_usd: number | null;
  price_eur: number | null;
  price_source: "yahoo" | "coingecko" | "coingecko_current" | "manual" | "fiat" | null;
  price_at: string | null;
  price_stale: boolean;
  change_pct: number | null;
  value_eur: number | null;
  weight: number | null;
  venues: {
    venue_id: string;
    venue_name: string;
    compartment: Compartment;
    quantity: string;
    value_eur: number | null;
    source: string;
    observed_at: string;
    network: string | null;
  }[];
}

/** Asset sommati alla loro moneta base: solo un modo di raggruppare. */
export interface AssetGroup {
  asset: CryptoAssetSummary;
  asset_ids: string[];
  /** Valore / prezzo della base: 1 wstETH non è 1 ETH. null senza prezzo. */
  quantity_equivalent: string | null;
  /** Il prezzo della moneta base, anche se non la si possiede. */
  price_eur: number | null;
  value_eur: number | null;
  weight: number | null;
  unpriced: number;
}

export interface CryptoAlert {
  code: string;
  level: "warning" | "info";
  message: string;
  asset_id?: string;
  venue_id?: string;
}

export interface CryptoOverview {
  total_eur: number;
  total_usd: number | null;
  usd_rate: number | null;
  usd_rate_date: string | null;
  change_eur: number | null;
  change_pct: number | null;
  custody: Record<Custody, number>;
  stable_eur: number;
  assets_total: number;
  assets_priced: number;
  venues_total: number;
  balances_day: string | null;
  prices_at: string | null;
  assets: AssetPosition[];
  groups: AssetGroup[];
  venues: CryptoVenue[];
  alerts: CryptoAlert[];
}

/** L'andamento dalle fotografie giornaliere: comincia dalla prima, non prima. */
export interface CryptoHistory {
  /** Dalle fotografie dei saldi (dal primo giorno letto) o dal registro (tutta la storia). */
  source?: "snapshots" | "registry";
  points: { date: string; value_eur: number; complete: boolean }[];
  first_day: string | null;
  start_date: string | null;
  end_date: string | null;
  complete: boolean;
  warnings: string[];
}

export interface SeriesOutcome {
  provider: SeriesProvider;
  symbol: string;
  role: "in_use" | "control";
  status: "updated" | "unchanged" | "skipped" | "error";
  message?: string | null;
  last_date?: string | null;
}

export interface PriceRefreshReport {
  assets: { asset_id: string; symbol: string; series: SeriesOutcome[] }[];
  quotes: { status: string; count: number; message?: string | null };
  fx: { status: string; message?: string | null };
}

export interface CsvPreview {
  rows: number;
  first_date: string | null;
  last_date: string | null;
  last_price: number | null;
  errors: string[];
  error_count: number;
  skipped_header: boolean;
  applied: boolean;
}

export interface BalanceInput {
  asset_id: string;
  compartment: Compartment;
  quantity: string;
}

/* ------------------------------------------------------------ registro (C5) */

export type OperationKind = "buy" | "sell" | "swap" | "transfer" | "reward" | "spend" | "fee" | "adjustment" | "opening";
export type LegRole = "in" | "out" | "fee";
export type Valuation = "daily_close" | "month_average";

export interface OperationLegView {
  venue_id: string;
  venue_name: string;
  network: string | null;
  asset: CryptoAssetSummary;
  /** Testo decimale con segno: entra positivo, esce e commissione negativi. */
  quantity: string;
  role: LegRole;
  cost_eur: string | null;
}

export interface CryptoOperation {
  id: string;
  kind: OperationKind;
  kind_label: string;
  subtype: string | null;
  /** Istante UTC, «2026-11-10T08:14:00Z». */
  at: string;
  legs: OperationLegView[];
  eur_value: number | null;
  eur_value_source: "file" | "manual" | Valuation | null;
  valuation: Valuation | null;
  relevance: "auto" | "yes" | "no";
  relevance_note: string | null;
  relevance_effective: { relevant: boolean; forced: boolean; why: string } | null;
  declared: boolean | null;
  as_loss: boolean | null;
  adjustment_cost: "keep" | "exits" | null;
  tax_exclusion: TaxExclusion | null;
  reason: string | null;
  note: string | null;
  source: string;
  source_ref: string | null;
  source_local_time: string | null;
  confirmed_by: string[];
  imported: boolean;
  attention: string[];
  treatment: { tone: "neutral" | "estimate" | "info" | "measured" | "loss"; label: string }[];
  created_at: string;
  updated_at: string;
}

export interface OperationList {
  results: CryptoOperation[];
  total: number;
  offset: number;
  limit: number;
  month_counts: Record<string, number>;
  summary: {
    count: number;
    first_at: string | null;
    last_at: string | null;
    by_source: Record<string, number>;
    adjustments: number;
    attention: number;
    years: number[];
    assets: CryptoAssetSummary[];
    venues: { id: string; name: string; archived: boolean }[];
  };
}

export interface OperationLegInput {
  venue_id: string;
  network?: string | null;
  asset_id: string;
  quantity: string;
  role: LegRole;
  cost_eur?: string | null;
}

export interface OperationInput {
  kind: OperationKind;
  subtype?: string | null;
  at: string;
  legs: OperationLegInput[];
  eur_value?: string | null;
  valuation?: Valuation | null;
  relevance?: "auto" | "yes" | "no";
  relevance_note?: string | null;
  declared?: boolean | null;
  as_loss?: boolean | null;
  adjustment_cost?: "keep" | "exits" | null;
  tax_exclusion?: { reason: string } | null;
  reason?: string | null;
  note?: string | null;
}

export interface PriceHint {
  asset_id: string;
  date: string;
  price_eur: number | null;
  month_average_eur: number | null;
}

export type ReconcileStatus = "ok" | "mismatch" | "explained" | "not_read";

export interface ReconcilePoint {
  day: string;
  observed_at: string | null;
  read: string;
  expected: string;
  difference: string;
  ok: boolean;
}

export interface ReconcileRow {
  venue_id: string;
  venue_name: string;
  venue_kind: "wallet" | "exchange" | "manual";
  source: string | null;
  network: string | null;
  asset: CryptoAssetSummary;
  read: string;
  expected: string;
  difference: string;
  difference_eur: number | null;
  observed_at: string | null;
  status: ReconcileStatus;
  explanation: { note: string; difference: string; created_at: string; stale: boolean } | null;
  since: string | null;
  previous_ok: string | null;
  first_mismatch_at: string | null;
  timeline: ReconcilePoint[];
  suggested_kind: OperationKind | null;
}

export interface Reconcile {
  rows: ReconcileRow[];
  summary: { compared: number; ok: number; mismatch: number; explained: number; not_read: number; registry_operations: number };
}

export interface ImportBatch {
  id: string;
  status: "draft" | "committed" | "undone";
  filename: string | null;
  generator: string | null;
  source: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
  committed_at: string | null;
  undone_at: string | null;
  summary: Record<string, number> | null;
  operations: number | null;
  undo_blocker?: string | null;
}

export interface ImportRowLeg { venue: string; network: string | null; asset: string; quantity: string; role: LegRole }

export interface ImportRow {
  index: number;
  ref: string | null;
  source: string | null;
  source_ref: string | null;
  status: "new" | "changed" | "same" | "kept" | "error";
  error: string | null;
  decision: "file" | "app" | null;
  value_state: "file" | "manual" | "valued" | "pending" | "unpriced" | null;
  kind: OperationKind;
  subtype: string | null;
  at: string;
  legs: ImportRowLeg[];
  eur_value: number | null;
  valuation: Valuation | null;
  changes: { field: string; app: unknown; file: unknown }[];
}

export interface ImportDraft {
  file: { filename: string | null; format: string; generator: string | null; source: Record<string, unknown> | null; operations: number; first_at: string | null };
  counts: { new: number; changed: number; same: number; kept: number; error: number; manual_in_app: number };
  venues: { name: string; kind: string | null; archived: boolean; operations: number; action: "match" | "create"; venue_id: string | null; app_name: string | null; similar: boolean; chosen: boolean }[];
  assets: { key: string; symbol: string; name: string; kind: string | null; coingecko_id: string | null; operations: number; action: "match" | "manual" | "fiat" | "add"; asset_id: string | null; app: CryptoAssetSummary | null; has_prices: boolean; chosen: boolean }[];
  years: Record<string, Record<string, number>>;
  /** Righe da scrivere che cadono in anni chiusi. */
  closed_years: { year: number; rows: number }[];
  rows: ImportRow[];
  rows_total: number;
  valuation: {
    daily_close: { count: number; value: number };
    month_average: { count: number; value: number };
    manual: { count: number; value: number };
    pending: number;
    unpriced: ImportRow[];
  };
  tax: {
    start: string | null;
    start_local: string | null;
    lots: number;
    lot_assets: number;
    years: number[];
    replaces_lots: boolean;
    replaces_years: number[];
    check: { assets: number; matching: number; differing: { asset: string; lots: string; registry: string }[]; uncovered: string[] } | null;
  };
  /** I prezzi dell'Excel del file (docs/technical/cripto.md §8.4); null se il file non ne porta. */
  prices: ImportPrices | null;
  blockers: string[];
  ready: boolean;
  writes: number;
  updates: number;
  creates: { venues: number; assets: number };
  first_import: boolean;
}

export type PriceEffect = "series" | "before" | "covered" | "unused" | "pending" | "fiat";

export interface ImportPrices {
  source: string;
  points: number;
  effects: Partial<Record<PriceEffect, number>>;
  assets: { asset: string; points: number; first_date: string | null; last_date: string | null; effect: PriceEffect; until: string | null }[];
}

export interface ImportPreview {
  batch: ImportBatch;
  draft: ImportDraft | null;
}

export interface ImportChoices {
  venues?: Record<string, { action: "match" | "create"; venue_id?: string | null } | null>;
  assets?: Record<string, { action: "match" | "manual"; asset_id?: string | null } | null>;
  changed?: Record<string, "file" | "app">;
  values?: Record<string, string | null>;
}

export interface OperationOptions {
  venues: { id: string; name: string; kind: "wallet" | "exchange" | "manual"; archived: boolean; networks: string[] }[];
  assets: (CryptoAssetSummary & { fiat_currency: string | null; swap_relevant_from: string | null; priced: boolean })[];
  networks: string[];
  /** Registro vuoto: il modulo offre anche l'apertura. */
  empty: boolean;
  /** Anni chiusi (dall'Excel o nell'app): una data che vi cade chiede conferma. */
  closed_years: { year: number; origin: string }[];
}

/* ---- Fisco (giro C7): strati LIFO, conti per anno, controllo del costo ---- */

/** Esclusione dalla tassazione: il fatto resta, cambia il trattamento (docs/technical/cripto.md §5.4). */
export interface TaxExclusion {
  reason: string;
  /** Un provento nasce a costo zero; una cessione non dà risultato e il costo esce. */
  effect?: "zero_cost" | "cost_exits";
}

/** Strati contro registro: tornano, cessione scoperta, saldo senza strato, registro sotto zero, strati in più. */
export type TaxMatch = "ok" | "short" | "unbacked" | "negative" | "differs";

export interface TaxAssetRow {
  asset: CryptoAssetSummary;
  lots: number;
  quantity: string;
  cost_eur: number;
  average_eur: number | null;
  oldest: string | null;
  newest: string | null;
  registry_quantity: string;
  difference: string;
  match: TaxMatch;
  /** Quota di una pool: porta il costo dal deposito al prelievo, non ha valore proprio. */
  pool_share: boolean;
  short: string;
  orphan_cost_eur: number | null;
  price_eur: number | null;
  price_source: string | null;
  price_at: string | null;
  price_stale: boolean;
  value_eur: number | null;
  latent_eur: number | null;
}

export interface TaxDeclared {
  status: "open" | "closed";
  origin: string;
  income_eur: string | number | null;
  /** Solo per gli anni chiusi nell'app. */
  net_eur?: number | null;
  tax_estimate_eur?: number | null;
  closed_at?: string | null;
}

export interface TaxYear {
  year: number;
  rate: number;
  reduced_rate: number | null;
  threshold: number | null;
  disposals: number;
  gains_eur: number;
  losses_eur: number;
  net_eur: number;
  income_eur: number;
  income_count: number;
  unvalued: number;
  threshold_passed: boolean;
  carried_used_eur: number;
  carried_left: { from_year: number; until_year: number; eur: number }[];
  taxable_gains_eur: number;
  taxable_income_eur: number;
  tax_estimate_eur: number;
  excluded: number;
  excluded_result_eur: number;
  cost_exited_eur: number;
  declared: TaxDeclared | null;
}

export interface TaxWarning {
  operation_id: string | null;
  at: string | null;
  year: number | null;
  code: string;
  message: string;
  kind: OperationKind | null;
  source: string | null;
  source_ref: string | null;
}

export interface TaxOverview {
  computed_at: string;
  start: string | null;
  start_local: string | null;
  opening_lots: number;
  operations: number;
  assets: TaxAssetRow[];
  totals: {
    lots: number;
    assets_with_lots: number;
    cost_eur: number;
    value_eur: number;
    latent_eur: number;
    unpriced: number;
    assets_matching: number;
    assets_compared: number;
  };
  years: TaxYear[];
  value_tax: ValueTaxYear[];
  check: {
    cost_entered_eur: number;
    open_cost_eur: number;
    realized_cost_eur: number;
    exited_cost_eur: number;
    orphan_cost_eur: number;
    difference_eur: number;
  };
  warnings: TaxWarning[];
  warning_count: number;
}

export interface TaxLot {
  id: string;
  acquired_at: string;
  quantity: string;
  cost_eur: number;
  price_eur: number | null;
  initial_quantity: string;
  initial_cost_eur: number;
  origin: { kind: string; operation_id: string | null; source: string | null; source_ref: string | null };
  consumed_by: { operation_id: string; kind: OperationKind | null; at: string | null; quantity: string; cost_eur: number; role: string | null }[];
  adjusted_by: { operation_id: string; at: string | null; cost_eur: number }[];
}

export interface TaxAssetLots {
  asset: CryptoAssetSummary;
  lots: TaxLot[];
  short: string;
  orphan_cost_eur: number | null;
}

export interface TaxEffect {
  operation_id: string;
  at: string;
  kind: OperationKind;
  subtype: string | null;
  source: string | null;
  source_ref: string | null;
  relevant: boolean | null;
  excluded: boolean;
  exclusion: TaxExclusion | null;
  proceeds_eur: number | null;
  cost_basis_eur: number | null;
  result_eur: number | null;
  income_eur: number | null;
  cost_exited_eur: number | null;
  cost_shift: { asset: string; cost_eur: number }[];
  consumed: { asset: string; lot_id: string; acquired_at: string; quantity: string; cost_eur: number; role: string }[];
  created: { asset: string; lot_id: string; quantity: string; cost_eur: number }[];
  warnings: string[];
}

/** Il costo degli strati di un asset a un istante: il modulo della rettifica di costo. */
export interface TaxAssetCost {
  asset: CryptoAssetSummary;
  at: string;
  lots: number;
  quantity: string;
  cost_eur: number;
  cost_exact: string;
}

/** Un prelievo dell'intermediario per il bollo, trovato nel registro. */
export interface ValueTaxPayment {
  operation_id: string;
  at: string;
  kind: string;
  eur: number | null;
}

/** La riga dichiarata (dall'Excel o dalla chiusura) di un contenitore. */
export interface ValueTaxDeclaredRow {
  initial_eur: number | null;
  invested_eur: number | null;
  final_eur: number | null;
  tax_eur: number | null;
  withheld: boolean;
}

/** Una riga del prospetto: un contenitore (riga del quadro W) in un anno. Giro C8. */
export interface ValueTaxRow {
  container: string;
  venue_ids: string[];
  venues: string[];
  held_from_start: boolean;
  start_day: string;
  end_day: string;
  days: number;
  year_days: number;
  emptied: boolean;
  previous_final_eur: number;
  /** regrouped: le venue del contenitore sono cambiate, si valuta con cosa apre al 31/12. */
  previous_source: "declared" | "computed" | "regrouped";
  invested_eur: number;
  initial_eur: number;
  final_exact_eur: number;
  final_eur: number;
  unpriced: string[];
  tax_eur: number;
  withheld: boolean;
  withheld_eur: number;
  due_eur: number;
  payments: ValueTaxPayment[];
  declared: ValueTaxDeclaredRow | null;
}

export interface ValueTaxTotals {
  initial_eur: number;
  final_eur: number;
  tax_eur: number;
  withheld_eur: number;
  due_eur: number;
}

export interface ValueTaxDeclaredTotals {
  final_eur: number;
  tax_eur: number | null;
  due_eur: number | null;
}

export interface ValueTaxProspectus {
  year: number;
  /** L'anno in corso: valori ai prezzi di oggi. */
  estimate: boolean;
  rows: ValueTaxRow[];
  totals: ValueTaxTotals;
  declared_totals: ValueTaxDeclaredTotals | null;
  warnings: string[];
}

/** Aperto o chiuso, e cosa si può fare: chiudere dal 1° gennaio dopo, riaprire se chiuso nell'app. */
export interface TaxYearState {
  status: "open" | "closed";
  origin: string | null;
  closed_at: string | null;
  closable: boolean;
  reopenable: boolean;
}

export interface ValueTaxYear extends TaxYearState {
  year: number;
  estimate: boolean;
  containers: number;
  totals: ValueTaxTotals;
  declared_totals: ValueTaxDeclaredTotals | null;
  warnings: number;
}

/** Cosa cambia negli anni chiusi se si salva un'operazione. */
export interface TaxImpact {
  years: {
    year: number;
    origin: string;
    changes: { label: string; before: number | null; after: number | null }[];
    income_count: { before: number; after: number };
  }[];
}

export interface TaxYearDetail {
  year: number;
  years: number[];
  state: TaxYearState;
  summary: TaxYear | null;
  prospectus: ValueTaxProspectus | null;
  disposals: TaxEffect[];
  income: TaxEffect[];
  exits: TaxEffect[];
  cost_adjustments: TaxEffect[];
  warnings: TaxWarning[];
}
