import type { MovementOrigin, TransactionType } from "../types/wealth";
import { querySuffix } from "./query";

export interface MovementFilters {
  query?: string;
  category?: string;
  origin?: MovementOrigin | "";
  dateFrom?: string;
  dateTo?: string;
}
export interface TransactionFilters {
  query?: string;
  cardId?: string;
  transactionType?: TransactionType | "";
  dateFrom?: string;
  dateTo?: string;
}

export function ledgerQuery(filters: MovementFilters | TransactionFilters = {}): URLSearchParams {
  const params = new URLSearchParams();
  const names: Record<string, string> = { query: "query", category: "category", origin: "origin", cardId: "card_id", transactionType: "transaction_type", dateFrom: "date_from", dateTo: "date_to" };
  Object.entries(filters).forEach(([key, value]) => {
    const text = typeof value === "string" ? value.trim() : "";
    if (text && names[key]) params.set(names[key], text);
  });
  return params;
}

export function invalidPeriod(filters: MovementFilters | TransactionFilters): boolean {
  return Boolean(filters.dateFrom && filters.dateTo && filters.dateFrom > filters.dateTo);
}

export function ledgerSuffix(filters: MovementFilters | TransactionFilters = {}): string {
  return querySuffix(ledgerQuery(filters));
}
