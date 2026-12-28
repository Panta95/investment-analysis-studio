export interface AutomationPolicy {
  enabled: boolean;
  history_enabled: boolean;
  quotes_enabled: boolean;
  fx_enabled: boolean;
  holdings_enabled: boolean;
  history_time: string;
  history_retry_minutes: number;
  timezone: string;
  quote_interval_minutes: number;
  holdings_weekday: number;
  crypto_prices_enabled: boolean;
  crypto_balances_enabled: boolean;
  crypto_time: string;
  default_calendar: string;
  market_windows: Record<string, { start: string; end: string }>;
  card_calendars: Record<string, string>;
  retention: { weekly_months: number; monthly_months: number; quarterly_years: number };
}
export interface AutomationActivity {
  target: string;
  item_key: string;
  status: string;
  last_success_at: string | null;
  last_attempt_at: string | null;
  message: string | null;
}
export interface AutomationCard {
  holdings_download_policy: import("./instrument").HoldingsDownloadPolicy;
  card_id: string;
  name: string;
  instrument_type: string;
  history_calendar: string;
  quote_calendar: string;
  fallback: boolean;
  calendar_error: string | null;
  next_history_at: string | null;
  next_quote_at: string | null;
  next_holdings_at: string | null;
  activities: AutomationActivity[];
}
export interface DaySpan { start: string; end: string }
export interface AutomationDay {
  date: string;
  start: string;
  end: string;
  now: string;
  markets: { calendar: string; sessions: Array<DaySpan & { quotes_start: string; quotes_end: string }> }[];
  presence: DaySpan[];
  runs: Record<string, { at: string; status: string }[]>;
  history: { at: string | null; retries: string[] };
}
export interface AutomationSummary {
  target: string;
  at: string | null;
  counts: Record<string, number>;
  keys: string[];
}
export interface AutomationBackup {
  enabled: boolean;
  time: string;
  timezone: string;
  next_at: string | null;
  last_at: string | null;
  last_status: string | null;
  last_message: string | null;
}
export interface AutomationCrypto {
  /** Quanti utenti hanno la sezione Cripto accesa. */
  users: number;
  time: string;
  next_at: string | null;
  prices: AutomationActivity | null;
  balances: AutomationActivity[];
}
export interface AutomationOverview {
  policy: AutomationPolicy;
  users_present: boolean;
  day?: AutomationDay | null;
  summary?: AutomationSummary[];
  next_quote_at?: string | null;
  backup?: AutomationBackup | null;
  /** Il giro quotidiano delle cripto; null se nessuno ha la sezione accesa. */
  crypto?: AutomationCrypto | null;
  /** La seduta regolare delle borse in uso, nell'ora locale della borsa. */
  market_hours?: Record<string, { open: string; close: string; timezone: string }>;
  calendars: string[];
  cards: AutomationCard[];
  pending_count: number;
  running_count: number;
  fx: AutomationActivity[];
}
export interface AutomationRun {
  id: string;
  target: string;
  item_key: string;
  label: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  expected_date: string | null;
  calendar: string | null;
  result: { message?: string; price?: number; rows?: number; removed_snapshots?: number; as_of?: string; error_code?: string; filename?: string; size_bytes?: number };
}
