import { ledgerSuffix, type TransactionFilters } from "./ledgerFilters";
import type {
  AccruedInterestPreview,
  CouponSuggestionsResponse,
  Transaction,
  TransactionCreatePayload,
  TransactionListResponse,
  TransactionUpdatePayload
} from "../types/wealth";
import { API_BASE_URL, request } from "./http";

export function transactionsExportUrl(portfolioId: string, filters: TransactionFilters = {}): string {
  return `${API_BASE_URL}/api/portfolios/${encodeURIComponent(portfolioId)}/transactions/export${ledgerSuffix(filters)}`;
}

export async function listTransactions(portfolioId: string, filters: TransactionFilters = {}): Promise<TransactionListResponse> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/transactions${ledgerSuffix(filters)}`);
}

export async function createTransaction(
  portfolioId: string,
  payload: TransactionCreatePayload
): Promise<Transaction> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/transactions`, {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function updateTransaction(
  portfolioId: string,
  transactionId: string,
  payload: TransactionUpdatePayload
): Promise<Transaction> {
  return request(
    `/api/portfolios/${encodeURIComponent(portfolioId)}/transactions/${encodeURIComponent(
      transactionId
    )}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload)
    }
  );
}

export async function deleteTransaction(
  portfolioId: string,
  transactionId: string
): Promise<void> {
  return request<void>(
    `/api/portfolios/${encodeURIComponent(portfolioId)}/transactions/${encodeURIComponent(
      transactionId
    )}`,
    { method: "DELETE" }
  );
}

export async function getCouponSuggestions(
  portfolioId: string
): Promise<CouponSuggestionsResponse> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/coupon-suggestions`);
}

/** Il rateo proposto per un'operazione ancora da registrare. `null` quando la
 *  scheda non dice abbastanza per calcolarlo: allora il campo resta vuoto. */
export async function getAccruedInterestPreview(
  portfolioId: string,
  params: { card_id: string; trade_date: string; quantity: number }
): Promise<AccruedInterestPreview | null> {
  const query = new URLSearchParams({
    card_id: params.card_id,
    trade_date: params.trade_date,
    quantity: String(params.quantity)
  });
  return request(
    `/api/portfolios/${encodeURIComponent(portfolioId)}/accrued-interest?${query}`
  );
}

export async function dismissCouponSuggestion(
  portfolioId: string,
  payload: { card_id: string; coupon_date: string }
): Promise<void> {
  return request<void>(
    `/api/portfolios/${encodeURIComponent(portfolioId)}/coupon-suggestions/dismiss`,
    {
      method: "POST",
      body: JSON.stringify(payload)
    }
  );
}
