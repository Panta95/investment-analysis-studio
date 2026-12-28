import type { PortfolioComposition } from "./portfolio";

/** Ogni quanto la banca chiude il conto e accredita gli interessi. */
export type InterestFrequency = "monthly" | "quarterly" | "semiannual" | "annual";
/** Ogni quanto la banca addebita il bollo; "none" spegne la stima. */
export type StampDutyPeriod = "none" | "quarterly" | "semiannual" | "annual";

export interface AccountSummary {
  id: string;
  name: string;
  description?: string | null;
  currency: string;
  opening_balance: number;
  balance: number;
  /** Saldo convertito in euro. null se manca il tasso di cambio in cache. */
  balance_eur?: number | null;
  /** Tasso annuo lordo. null = il conto non rende, ed è il caso normale. */
  interest_rate?: number | null;
  interest_frequency?: InterestFrequency | null;
  interest_tax_rate: number;
  /** Da quando il conto matura interessi: evita una raffica di proposte retroattive. */
  interest_start_date?: string | null;
  /** Quanto costa un eseguito presso questo intermediario:
   *  min(max(fee_pct% × importo, fee_min), fee_max) + fee_fixed.
   *  Tutto a zero = non l'hai detto, e la app non inventa un costo che non conosce. */
  fee_fixed: number;
  fee_pct: number;
  fee_min: number;
  /** null = nessun tetto, che è diverso da un tetto a zero. */
  fee_max?: number | null;
  /** Il broker vende frazioni di quota? */
  fractional_shares: boolean;
  movement_count: number;
  /** Data dell'ultimo movimento, null senza movimenti. */
  last_movement_date?: string | null;
  linked_portfolio_count: number;
  /** Il conto principale di una sezione in valuta; null per un conto principale. */
  parent_account_id?: string | null;
  stamp_duty_period?: StampDutyPeriod;
  /** Quota fissa annua del bollo sul conto corrente. */
  stamp_duty_fixed?: number;
  created_at: string;
  updated_at: string;
}

/** Un addebito atteso sul conto: un'imposta calcolata o il bollo stimato. */
export interface UpcomingCharge {
  kind: "tax" | "stamp_duty";
  label: string;
  date: string;
  amount: number;
  estimated: boolean;
  detail?: string | null;
}

export interface StampDutyEstimate {
  period: Exclude<StampDutyPeriod, "none">;
  start: string;
  end: string;
  days: number;
  securities_value: number;
  securities_amount: number;
  fixed_amount: number;
  amount: number;
  expected_date: string;
}

export interface UpcomingChargesResponse {
  charges: UpcomingCharge[];
  total: number;
  balance: number;
  shortfall: { date: string; amount: number } | null;
  stamp_duty: StampDutyEstimate | null;
  previous_stamp_duty: StampDutyEstimate | null;
  automatic_tax: boolean;
}

export interface AccountListResponse {
  results: AccountSummary[];
  total: number;
  /** Somma dei saldi in euro: esclude i conti senza tasso di cambio. */
  total_balance: number;
  warnings?: string[];
}

export interface AccountCreatePayload {
  name: string;
  description?: string | null;
  currency?: string;
  opening_balance?: number;
  interest_rate?: number | null;
  interest_frequency?: InterestFrequency | null;
  interest_tax_rate?: number;
  interest_start_date?: string | null;
  fee_fixed?: number;
  fee_pct?: number;
  fee_min?: number;
  fee_max?: number | null;
  fractional_shares?: boolean;
  /** Per una sezione in valuta: il conto principale a cui appartiene. */
  parent_account_id?: string | null;
  stamp_duty_period?: StampDutyPeriod;
  stamp_duty_fixed?: number;
}

/** Da dove viene un movimento: un'operazione, un'imposta, un giroconto o a mano. */
export type MovementOrigin = "transaction" | "tax" | "transfer" | "manual";

export interface BalanceHistory {
  currency: string;
  /** Il saldo a fine giornata nei giorni con movimenti. */
  points: { date: string; balance: number }[];
}

export type AccountUpdatePayload = Partial<AccountCreatePayload>;

export interface Movement {
  tax_settlement_id?: string | null;
  tax_wallet_id?: string | null;
  tax_wallet_name?: string | null;
  id: string;
  account_id: string;
  movement_date: string;
  /** Sempre il NETTO che tocca il conto: è quello che fa il saldo. */
  amount: number;
  /** Ritenuta già trattenuta alla fonte: sul conto non è mai entrata. */
  tax: number;
  /** Derivato (amount + tax): serve solo a farti vedere quanto ti hanno trattenuto. */
  gross: number;
  category?: string | null;
  description?: string | null;
  transaction_id?: string | null;
  portfolio_id?: string | null;
  portfolio_name?: string | null;
  transfer_group?: string | null;
  /** L'altro conto di un giroconto. */
  transfer_account_id?: string | null;
  transfer_account_name?: string | null;
  /** Saldo del conto dopo questo movimento, su tutti i movimenti: non cambia coi filtri. */
  balance_after?: number | null;
  created_at: string;
  updated_at: string;
}

/** Il primo momento in cui il saldo del conto va sotto zero. */
export interface NegativeBalance {
  movement_date: string;
  balance: number;
}

export interface MovementListResponse {
  results: Movement[];
  total: number;
  balance: number;
  first_negative?: NegativeBalance | null;
}

export interface MovementCreatePayload {
  movement_date: string;
  amount: number;
  tax?: number;
  category?: string | null;
  description?: string | null;
}

/** income = entrata, expense = uscita, neutral = non è né l'una né l'altra
 *  (un giroconto sposta denaro fra conti tuoi, un investimento lo cambia di forma).
 *  È questo campo a rendere onesti i totali. */
export type CategoryKind = "income" | "expense" | "neutral";

export interface MovementCategory {
  value: string;
  label: string;
  kind: CategoryKind;
}

export interface MovementCategoryListResponse {
  results: MovementCategory[];
  total: number;
}

export interface InterestSuggestion {
  account_id: string;
  account_name?: string | null;
  currency: string;
  period_start: string;
  period_end: string;
  days: number;
  /** Da dove esce il numero: con questa e il tasso, il conto lo rifai a mano. */
  average_balance: number;
  annual_rate: number;
  gross_amount: number;
  tax_rate: number;
  tax_amount: number;
  net_amount: number;
}

export interface InterestSuggestionsResponse {
  results: InterestSuggestion[];
  total: number;
}

export interface CategoryFlow {
  category?: string | null;
  label: string;
  kind: CategoryKind;
  /** Sempre positivo: è un valore, non un flusso. Il verso lo dice 'kind'. */
  total: number;
  movement_count: number;
  share_pct: number;
}

export interface MonthlyFlow {
  month: string;
  income: number;
  /** Positivo. */
  expense: number;
  /** Quanto è rimasto. È il numero che dice se stai mettendo da parte. */
  net: number;
}

export interface CashflowOverview {
  date_from: string;
  date_to: string;
  income: number;
  expense: number;
  net: number;
  expense_by_category: CategoryFlow[];
  income_by_category: CategoryFlow[];
  months: MonthlyFlow[];
  accounts_total_balance: number;
  warnings?: string[];
}

export interface TransferPayload {
  from_account_id: string;
  to_account_id: string;
  movement_date: string;
  amount: number;
  /** Fra conti in valute diverse: quanto entra nel conto di destinazione. */
  target_amount?: number | null;
  description?: string | null;
}

/** Un anno della verifica della giacenza in valuta (art. 67 c. 1-ter TUIR). */
export interface CurrencyHoldingYear {
  year: number;
  /** Cambio di inizio anno, euro per unità di valuta. */
  rates: Record<string, number>;
  missing_rates: string[];
  peak_eur: number;
  peak_date?: string | null;
  longest_run_days: number;
  exceeded: boolean;
  exceeded_from?: string | null;
  exceeded_on?: string | null;
}

export interface CurrencyHolding {
  threshold_eur: number;
  required_days: number;
  accounts: string[];
  years: CurrencyHoldingYear[];
}

export interface TransferResponse {
  transfer_group: string;
  movements: Movement[];
}

/** Da dove viene l'imposta di un'operazione: dal documento, scritta a mano, assente
 *  o storica (registrata prima che l'origine si annotasse). */
export type TaxSource = "unknown" | "manual" | "document" | "legacy";

export type TransactionType =
  | "buy"
  | "sell"
  | "redemption"
  | "dividend"
  | "split"
  | "transfer_in";

export interface Transaction {
  tax_source?: TaxSource;
  fiscal?: import("./tax").FiscalEvent | null;
  original_listing?: { name?: string; exchange?: string; yahoo_symbol?: string; currency?: string } | null;
  id: string;
  portfolio_id: string;
  card_id: string;
  card_name?: string | null;
  isin?: string | null;
  canonical_symbol?: string | null;
  instrument_type?: string | null;
  currency?: string | null;
  type: TransactionType;
  trade_date: string;
  /** Quote e prezzo unitario: acquisti, vendite e trasferimenti. */
  quantity?: number | null;
  price?: number | null;
  /** Lordo incassato: solo dividendi e cedole. */
  amount?: number | null;
  /** Rapporto dello split: 4 per un 4:1, 0,1 per un raggruppamento 1:10. */
  split_ratio?: number | null;
  /** Rateo d'interesse, nella valuta della scheda come il prezzo: e' roba del
   *  titolo, non dell'intermediario. */
  accrued_interest: number;
  /** Commissioni e imposta, nella valuta in cui il broker le ha addebitate. */
  fees: number;
  fees_currency: string;
  tax: number;
  tax_currency: string;
  fx_rate: number;
  /** Le stesse voci gia' portate in euro dal backend. */
  fees_eur: number;
  tax_eur: number;
  accrued_interest_eur: number;
  amount_eur: number;
  /** In che valuta si è mossa la liquidità: EUR, o la valuta del titolo sulla
   *  sezione in valuta del conto; allora settlement_amount è il flusso in valuta. */
  settlement_currency?: string;
  settlement_amount?: number | null;
  /** Dalla contabile di un fondo: il LIE (quota imponibile, in percentuale)
   *  e la minus generata dalla banca. */
  taxable_share?: number | null;
  generated_loss?: number | null;
  note?: string | null;
  created_at: string;
  updated_at: string;
}

export interface TransactionListResponse {
  results: Transaction[];
  total: number;
}

export interface TransactionCreatePayload {
  tax_source?: TaxSource;
  card_id: string;
  type: TransactionType;
  trade_date: string;
  quantity?: number | null;
  price?: number | null;
  amount?: number | null;
  split_ratio?: number | null;
  accrued_interest?: number;
  fees?: number;
  fees_currency?: string;
  tax?: number;
  tax_currency?: string;
  fx_rate?: number;
  settlement_currency?: string;
  note?: string | null;
}

export type TransactionUpdatePayload = Partial<TransactionCreatePayload>;

export interface CouponSuggestion {
  card_id: string;
  card_name?: string | null;
  isin?: string | null;
  coupon_date: string;
  quantity: number;
  coupon_rate: number;
  coupon_frequency: string;
  gross_amount: number;
  suggested_tax_rate: number;
  net_amount: number;
}

/** Il rateo proposto per un'operazione ancora da registrare. Periodo e giorni
 *  viaggiano col numero: un campo precompilato che non si puo' controllare e'
 *  peggio di uno vuoto. */
export interface AccruedInterestPreview {
  card_id: string;
  quantity: number;
  amount: number;
  period_start: string;
  period_end: string;
  days_accrued: number;
  /** La data di regolamento, a cui il rateo e' conteggiato: non quella dell'ordine. */
  value_date: string;
  day_count_convention: string;
  warnings: string[];
}

export interface CouponSuggestionsResponse {
  results: CouponSuggestion[];
  total: number;
}

export interface PositionPerformance {
  card_id: string;
  card_name?: string | null;
  isin?: string | null;
  canonical_symbol?: string | null;
  instrument_type?: string | null;
  currency?: string | null;
  quantity: number;
  avg_cost?: number | null;
  /** Prezzo medio di carico nell'unità di last_price, commissioni comprese. */
  avg_price?: number | null;
  cost_basis: number;
  last_price?: number | null;
  price_date?: string | null;
  /** Il prezzo è una quotazione della seduta di oggi, non ancora una chiusura.
   *  `price_date` è sempre il giorno di mercato del prezzo. */
  price_is_live?: boolean;
  /** Quotazione: orario di mercato dello scambio, se il provider lo dice. */
  price_quoted_at?: string | null;
  /** Quotazione senza orario di mercato: quando e' stata letta. */
  price_fetched_at?: string | null;
  /** Da dove viene il prezzo: morningstar, yahoo, borsaitaliana o manual. */
  price_provider?: string | null;
  /** Che prezzo è: quotazione (`price_is_live` dice se di oggi), NAV, chiusura o manuale. */
  price_kind?: PriceKind | null;
  /** L'ultimo controllo riuscito della fonte; per una quotazione, la lettura. */
  price_checked_at?: string | null;
  /** La fonte principale, se ferma da oltre 10 giorni e il prezzo viene da un'altra. */
  price_replaces?: { provider: string; trade_date: string } | null;
  /** Giorno del cambio usato per il controvalore; null in euro. */
  fx_rate_date?: string | null;
  /** Giorni di ritardo del prezzo rispetto agli altri titoli: valorizzato solo se sospetto. */
  price_lag_days?: number | null;
  /** Quanti giorni ha la composizione del fondo: valorizzato solo quando è tanta
   *  da doverlo dire. Le distribuzioni della posizione sono quelle di allora. */
  holdings_age_days?: number | null;
  market_value?: number | null;
  unrealized_pnl?: number | null;
  unrealized_pnl_pct?: number | null;
  realized_pnl: number;
  /** Proventi incassati: cedole e dividendi insieme. */
  dividends: number;
  /** La parte di `dividends` che viene da obbligazioni e certificati: cedole. */
  coupons?: number;
  /** Rateo netto anticipato: pagato agli acquisti meno incassato alle vendite.
   *  E' interesse, non capitale, e si sconta dalle cedole. */
  accrued_interest: number;
  taxes_paid: number;
  warnings: string[];
}

export interface PerformanceTotals {
  realized_pnl_gross?: number;
  taxes_accrued?: number;
  taxes_paid?: number;
  taxes_pending?: number;
  cost_basis: number;
  market_value?: number | null;
  unrealized_pnl?: number | null;
  unrealized_pnl_pct?: number | null;
  realized_pnl: number;
  /** Proventi incassati: cedole e dividendi insieme. */
  dividends: number;
  /** La parte di `dividends` che viene da obbligazioni e certificati: cedole. */
  coupons?: number;
  accrued_interest: number;
  /** Non realizzato + realizzato + cedole - rateo anticipato. */
  total_pnl?: number | null;
  invested: number;
}

/** A che prezzi e' valorizzato un insieme di posizioni aperte. */
export interface PricesAsOf {
  latest_date: string;
  oldest_date: string;
  /** Orario di mercato piu' recente; con `latest_is_read_time` e' l'ora di lettura. */
  latest_time?: string | null;
  latest_is_read_time: boolean;
  live_count: number;
  close_count: number;
  /** Posizioni con il prezzo rimasto indietro rispetto alle altre. */
  lagging_count: number;
  /** Fondi con una composizione vecchia da doverlo dire. */
  holdings_stale_count: number;
  /** Giorno del cambio per ogni valuta diversa dall'euro. */
  fx_dates: Record<string, string>;
  /** Quante posizioni per fonte e tipo di prezzo, dalla più frequente. */
  sources?: PriceSourceCount[];
  /** L'ultimo controllo riuscito delle fonti, e il più vecchio fra loro. */
  checked_at?: string | null;
  oldest_checked_at?: string | null;
  /** Le posizioni con il prezzo rimasto indietro, per nome. */
  lagging?: LaggingPrice[];
}

export type PriceKind = "quote" | "nav" | "close" | "manual";

export interface PriceSourceCount {
  provider: string;
  kind: PriceKind;
  is_live: boolean;
  count: number;
}

export interface LaggingPrice {
  card_id: string;
  name?: string | null;
  price_date: string;
  provider?: string | null;
}

export interface PortfolioPerformance {
  portfolio_id: string;
  name: string;
  account_id?: string | null;
  account_name?: string | null;
  account_balance?: number | null;
  /** La liquidità del conto in euro, se il conto è di questo portafoglio soltanto. */
  cash_value?: number | null;
  /** Il conto serve anche altri portafogli: la sua liquidità non entra nel valore. */
  cash_shared?: boolean;
  /** La liquidità del conto per valuta: conto principale e sezioni in valuta. */
  cash_currencies?: { currency: string; balance: number; value_eur?: number | null }[];
  /** Controvalore degli strumenti più cash_value. */
  total_value?: number | null;
  positions: PositionPerformance[];
  closed_positions: PositionPerformance[];
  totals: PerformanceTotals;
  xirr_pct?: number | null;
  transaction_count: number;
  prices_as_of?: PricesAsOf | null;
  warnings: string[];
}

export interface WealthPortfolioItem {
  portfolio_id: string;
  name: string;
  /** Il colore del portafoglio: la sua posizione fra tutti i reali, in ordine di creazione. */
  color_index?: number;
  account_id?: string | null;
  account_name?: string | null;
  cost_basis: number;
  market_value?: number | null;
  unrealized_pnl?: number | null;
  unrealized_pnl_pct?: number | null;
  realized_pnl: number;
  dividends: number;
  coupons?: number;
  xirr_pct?: number | null;
  position_count: number;
  /** A che prezzi è valorizzato questo portafoglio. */
  prices_as_of?: PricesAsOf | null;
  warnings: string[];
}

/** Il blocco «Cripto» del Patrimonio: solo per chi le ha abilitate, nella vista
 *  con la liquidità. Con `included` falso il valore sta a parte, fuori dal totale. */
export interface WealthCrypto {
  included: boolean;
  total_eur: number;
  self_custody_eur: number;
  platform_eur: number;
  venues_total: number;
  assets_total: number;
  assets_priced: number;
  balances_day: string | null;
  oldest_balances_day: string | null;
  prices_at: string | null;
  alerts: number;
}

export interface WealthOverview {
  includes_accounts: boolean;
  accounts: AccountSummary[];
  accounts_total_balance: number;
  portfolios: WealthPortfolioItem[];
  portfolios_total_value: number;
  total_wealth: number;
  totals: PerformanceTotals;
  xirr_pct?: number | null;
  composition?: PortfolioComposition | null;
  prices_as_of?: PricesAsOf | null;
  warnings: string[];
  crypto?: WealthCrypto | null;
}

export interface PortfolioHistoryPoint {
  date: string;
  /** Controvalore delle posizioni aperte a quella data, in euro. */
  value_eur: number;
  /** Cassa netta uscita: acquisti e commissioni meno gli incassi da vendita. */
  net_invested_eur: number;
  dividends_eur: number;
  /** Indice time-weighted (base 100): rendimento ripulito dai versamenti. */
  twr_index?: number | null;
  /** Drawdown percentuale sull'indice TWR (<= 0). */
  drawdown_pct?: number | null;
  /** Volatilita' annualizzata della finestra che finisce a questa data. */
  rolling_volatility_pct?: number | null;
  /** Indice del benchmark, sulla stessa scala di twr_index. */
  benchmark_index?: number | null;
  /** Solo nel Patrimonio con le cripto: il loro valore quel giorno, a parte. */
  crypto_eur?: number | null;
}

export type BenchmarkKind = "card" | "portfolio";

/** Il termine di paragone: quanto ha reso il mercato mentre rendevi quello che hai reso. */
export interface PortfolioBenchmark {
  kind: BenchmarkKind;
  id: string;
  name: string;
  /** Finestra comune alle due curve: tutte le misure qui sotto stanno su questa. */
  start_date?: string | null;
  end_date?: string | null;
  return_pct?: number | null;
  /** Rendimento del portafoglio sulla finestra del benchmark: puo' non essere twr_pct. */
  portfolio_return_pct?: number | null;
  excess_return_pct?: number | null;
  volatility_pct?: number | null;
  beta?: number | null;
  correlation?: number | null;
  tracking_error_pct?: number | null;
  /** Alfa di Jensen annualizzato: l'extra che il beta non spiega (a leva e' zero). */
  alpha_pct?: number | null;
  /** Extra-rendimento medio / suo scostamento: quanto e' costante, non quanto grande. */
  information_ratio?: number | null;
  warnings: string[];
}

/** Un'operazione che ha mosso il capitale investito: l'importo e' gia' in euro. */
export interface PortfolioHistoryEvent {
  date: string;
  type: string;
  amount_eur: number;
  card_name?: string | null;
}

export interface PortfolioHistory {
  portfolio_id?: string | null;
  name?: string | null;
  currency: string;
  points: PortfolioHistoryPoint[];
  /** Solo per il singolo portafoglio: sul patrimonio i pallini sarebbero troppi. */
  events?: PortfolioHistoryEvent[];
  start_date?: string | null;
  end_date?: string | null;
  twr_pct?: number | null;
  /** Lo stesso TWR in ragione d'anno; null sotto l'anno. */
  twr_annualized_pct?: number | null;
  max_drawdown_pct?: number | null;
  /** Volatilita' annualizzata sull'intero periodo, sull'indice TWR. */
  volatility_pct?: number | null;
  volatility_window_days?: number | null;
  /** Presente solo se il confronto e' stato chiesto e il benchmark ha prezzi. */
  benchmark?: PortfolioBenchmark | null;
  includes_accounts: boolean;
  /** False se una posizione e' esclusa (niente prezzo o cambio): value_eur e'
   * parziale e il guadagno derivato non va mostrato. */
  value_complete?: boolean;
  warnings: string[];
  /** Solo nel Patrimonio con le cripto: giorno della prima fotografia dei saldi. */
  crypto_since?: string | null;
}

export interface PositionAttribution {
  card_id: string;
  card_name?: string | null;
  isin?: string | null;
  instrument_type?: string | null;
  currency?: string | null;
  is_open: boolean;
  market_value?: number | null;
  weight_pct?: number | null;
  unrealized_pnl: number;
  realized_pnl: number;
  dividends: number;
  /** Risultato della posizione in euro: la somma esatta delle tre voci sopra. */
  total_pnl: number;
  /** Quota del risultato: le quote sommano a 100%, ma possono essere negative. */
  share_pct?: number | null;
  warnings: string[];
}

export interface PortfolioAttribution {
  portfolio_id: string;
  name: string;
  positions: PositionAttribution[];
  total_pnl: number;
  unrealized_pnl: number;
  realized_pnl: number;
  dividends: number;
  notes: string[];
  warnings: string[];
}

export interface PeriodPositionContribution {
  card_id: string;
  card_name?: string | null;
  /** Risultato della posizione nel mese, in euro. */
  pnl: number;
  /** Somma dei risultati dall'inizio: e' la curva che si disegna. */
  cumulative_pnl: number;
}

export interface ContributionPeriod {
  /** "2026-01". */
  label: string;
  start_date: string;
  end_date: string;
  total_pnl: number;
  cumulative_pnl: number;
  positions: PeriodPositionContribution[];
}

export interface PortfolioContribution {
  portfolio_id: string;
  name: string;
  periods: ContributionPeriod[];
  total_pnl: number;
  notes: string[];
  warnings: string[];
}

export type RebalanceMode = "full" | "buy_only";

export interface RebalanceRow {
  card_id: string;
  card_name?: string | null;
  isin?: string | null;
  currency?: string | null;
  /** false = il modello non la prevede: in sola aggiunta non si vende, resta li'. */
  in_model: boolean;
  current_value: number;
  current_weight_pct: number;
  target_weight_pct: number;
  /** Peso attuale meno peso obiettivo: positivo = ne hai troppo. */
  drift_pct: number;
  target_value: number;
  /** Quanto comprare (positivo) o vendere (negativo), in euro. */
  delta_value: number;
  /** Gia' arrotondata per difetto se l'intermediario non vende frazioni. */
  suggested_quantity?: number | null;
  last_price?: number | null;
  /** Quanto si spende davvero eseguendo quella quantita'. */
  effective_value: number;
  /** Il resto che l'arrotondamento lascia in cassa. */
  residual: number;
  commission: number;
  /** Quanto pesa la commissione sull'operazione. null = il conto non ha costi. */
  fee_incidence_pct?: number | null;
  within_band: boolean;
  /** La liquidita' del conto: non si negozia, delta_value e' quanto cambia. */
  is_cash?: boolean;
  /** Un gruppo di strumenti equivalenti: si negozia uno dei membri. */
  is_group?: boolean;
  members?: EquivalentOption[];
  /** Il membro da comprare, e perche' e' quello proposto. */
  buy_card_id?: string | null;
  buy_reason?: "chosen" | "last_purchase" | "largest" | "first" | null;
  /** Il membro scelto da cui vendere per primo; null = prima il meno tassato. */
  sell_card_id?: string | null;
  /** Le operazioni concrete: per un gruppo, una per membro toccato. */
  legs?: RebalanceLeg[];
}

/** Un membro di un gruppo di equivalenti, come scelta per comprare o vendere. */
export interface EquivalentOption {
  card_id: string;
  card_name?: string | null;
  isin?: string | null;
  held_value: number;
  last_bought?: string | null;
  /** Plusvalenza latente in % del controvalore. */
  unrealized_gain_pct?: number | null;
}

/** L'operazione su uno strumento concreto. */
export interface RebalanceLeg {
  card_id: string;
  card_name?: string | null;
  isin?: string | null;
  currency?: string | null;
  delta_value: number;
  suggested_quantity?: number | null;
  last_price?: number | null;
  effective_value: number;
  residual: number;
  commission: number;
  fee_incidence_pct?: number | null;
  unrealized_gain_pct?: number | null;
}

/** Cio' che serve per precompilare un'operazione: una riga o una sua gamba. */
export type PlannedTrade = Pick<RebalanceLeg, "card_id" | "delta_value" | "suggested_quantity" | "last_price" | "commission">;

export interface PortfolioRebalance {
  portfolio_id: string;
  name: string;
  model_id: string;
  model_name: string;
  model_kind: "categories" | "instruments";
  mode: RebalanceMode;
  /** Quote intere per scelta (modalita' PAC), anche dove il broker vende frazioni. */
  whole_quantities?: boolean;
  contribution: number;
  total_value: number;
  future_total_value: number;
  rows: RebalanceRow[];
  total_buy: number;
  total_sell: number;
  max_drift_pct: number;
  /** Sotto questo scostamento non si tocca niente. 0 = nessuna banda. */
  tolerance_pct: number;
  /** Il portafoglio e' dentro la banda: il consiglio e' non fare niente. */
  within_band: boolean;
  /** Il target ha bande proprie, e l'innesco le sta usando. */
  model_has_bands: boolean;
  model_bands: boolean;
  /** Le righe fuori dalla loro banda, con l'innesco del modello. */
  outside_band: string[];
  total_commission: number;
  /** invested + total_commission + residual_cash = contribution. */
  invested: number;
  residual_cash: number;
  /** La liquidita' del conto conta nei pesi: quanta ce n'e' e quanta ne resta. */
  cash_included?: boolean;
  cash_value?: number | null;
  cash_after?: number | null;
  notes: string[];
  warnings: string[];
}

interface EntryPlanBuy {
  card_id: string;
  card_name?: string | null;
  /** In euro, non in quantita': il prezzo del giorno dell'acquisto non lo conosciamo. */
  amount: number;
  /** Per un gruppo di equivalenti: il membro da comprare. */
  buy_card_id?: string | null;
  buy_card_name?: string | null;
}

export interface EntryPlanStep {
  index: number;
  date: string;
  amount: number;
  buys: EntryPlanBuy[];
  /** Quanto costa eseguire questa rata: ogni acquisto paga la sua commissione. */
  commission: number;
  /** Lo scostamento che resta dopo questa rata: il portafoglio che si avvicina. */
  max_drift_pct_after: number;
}

export interface PortfolioEntryPlan {
  portfolio_id: string;
  name: string;
  model_id: string;
  model_name: string;
  model_kind: "categories" | "instruments";
  amount: number;
  instalments: number;
  months: number;
  total_value: number;
  future_total_value: number;
  steps: EntryPlanStep[];
  max_drift_pct: number;
  /** Se resta sopra zero, la somma non basta ad arrivare al modello senza vendere. */
  final_drift_pct: number;
  /** Il costo del piano e quello di un versamento unico: la differenza fra i due e'
   *  il prezzo dello spalmare, in euro. */
  total_commission: number;
  single_purchase_commission: number;
  invested: number;
  /** "cash": la somma e' la liquidita' oltre la sua quota nel modello, ricavata dall'app. */
  source?: "amount" | "cash";
  cash_before?: number | null;
  cash_target?: number | null;
  cash_after?: number | null;
  /** Posizioni che a fine piano restano sopra peso, e quanto ne andrebbe venduto. */
  overweight?: { card_id: string; card_name: string | null; excess_value: number }[];
  notes: string[];
  warnings: string[];
}

export interface PortfolioGroup {
  id: string;
  name: string;
  description?: string | null;
  member_ids: string[];
  member_count: number;
}

export interface PortfolioGroupListResponse {
  results: PortfolioGroup[];
  total: number;
}

export interface PortfolioGroupPayload {
  name: string;
  description?: string | null;
  portfolio_ids: string[];
}
