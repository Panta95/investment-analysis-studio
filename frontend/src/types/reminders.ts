export type ReminderKind = "coupon" | "interest" | "stale_prices" | "stale_holdings" | "tax" | "backup" | "crypto";

export interface ReminderItem {
  card_id?: string | null;
  kind: ReminderKind;
  /** Quante cose da fare dietro questa voce (1 per i dati fermi: aggiornarli è
   *  un gesto solo). */
  count: number;
  message: string;
  portfolio_id?: string | null;
  portfolio_name?: string | null;
  account_id?: string | null;
  account_name?: string | null;
  /** crypto: l'exchange la cui chiave scade o è rifiutata. */
  venue_id?: string | null;
  venue_name?: string | null;
}

export interface ReminderListResponse {
  results: ReminderItem[];
  /** Somma dei count: è il numero sul pallino in testata. */
  total: number;
}
