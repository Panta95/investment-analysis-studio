import { ledgerQuery, ledgerSuffix, type MovementFilters } from "./ledgerFilters";
import type {
  CurrencyHolding,
  AccountCreatePayload,
  AccountListResponse,
  AccountSummary,
  AccountUpdatePayload,
  BalanceHistory,
  CashflowOverview,
  InterestSuggestionsResponse,
  UpcomingChargesResponse,
  Movement,
  MovementCategoryListResponse,
  MovementCreatePayload,
  MovementListResponse,
  TransferPayload,
  TransferResponse
} from "../types/wealth";
import { API_BASE_URL, request } from "./http";

export function movementsExportUrl(accountId: string, filters: MovementFilters = {}): string {
  return `${API_BASE_URL}/api/accounts/${encodeURIComponent(accountId)}/movements/export${ledgerSuffix(filters)}`;
}

export async function listAccounts(): Promise<AccountListResponse> {
  return request("/api/accounts");
}

export async function createAccount(payload: AccountCreatePayload): Promise<AccountSummary> {
  return request("/api/accounts", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function getAccount(accountId: string): Promise<AccountSummary> {
  return request(`/api/accounts/${encodeURIComponent(accountId)}`);
}

export async function updateAccount(
  accountId: string,
  payload: AccountUpdatePayload
): Promise<AccountSummary> {
  return request(`/api/accounts/${encodeURIComponent(accountId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload)
  });
}

export async function deleteAccount(accountId: string): Promise<void> {
  return request<void>(`/api/accounts/${encodeURIComponent(accountId)}`, {
    method: "DELETE"
  });
}

/** La giacenza in valuta anno per anno, contro la soglia dell'art. 67 TUIR. */
export async function getCurrencyHolding(): Promise<CurrencyHolding> {
  return request("/api/accounts/currency-holding");
}

export async function listMovementCategories(): Promise<MovementCategoryListResponse> {
  return request("/api/movement-categories");
}

export async function getCashflow(params: {
  dateFrom: string;
  dateTo: string;
  accountId?: string;
}): Promise<CashflowOverview> {
  const query = new URLSearchParams({
    date_from: params.dateFrom,
    date_to: params.dateTo
  });
  if (params.accountId) query.set("account_id", params.accountId);
  return request(`/api/cashflow?${query.toString()}`);
}

/** I prossimi addebiti del conto: imposte dello zainetto e bollo stimato. */
export async function getUpcomingCharges(accountId: string): Promise<UpcomingChargesResponse> {
  return request(`/api/accounts/${encodeURIComponent(accountId)}/upcoming-charges`);
}

export async function getInterestSuggestions(
  accountId: string
): Promise<InterestSuggestionsResponse> {
  return request(
    `/api/accounts/${encodeURIComponent(accountId)}/interest-suggestions`
  );
}

export async function dismissInterestSuggestion(
  accountId: string,
  periodEnd: string
): Promise<void> {
  return request<void>(
    `/api/accounts/${encodeURIComponent(accountId)}/interest-dismissals`,
    {
      method: "POST",
      body: JSON.stringify({ period_end: periodEnd })
    }
  );
}

export async function listMovements(
  accountId: string,
  params: MovementFilters & { limit?: number; offset?: number } = {}
): Promise<MovementListResponse> {
  const query = ledgerQuery(params);
  query.set("limit", String(params.limit ?? 100));
  query.set("offset", String(params.offset ?? 0));
  return request(
    `/api/accounts/${encodeURIComponent(accountId)}/movements?${query.toString()}`
  );
}

export async function getBalanceHistory(accountId: string, dateFrom?: string): Promise<BalanceHistory> {
  const query = dateFrom ? `?date_from=${encodeURIComponent(dateFrom)}` : "";
  return request(`/api/accounts/${encodeURIComponent(accountId)}/balance-history${query}`);
}

export async function createMovement(
  accountId: string,
  payload: MovementCreatePayload
): Promise<Movement> {
  return request(`/api/accounts/${encodeURIComponent(accountId)}/movements`, {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function deleteMovement(accountId: string, movementId: string): Promise<void> {
  return request<void>(
    `/api/accounts/${encodeURIComponent(accountId)}/movements/${encodeURIComponent(movementId)}`,
    { method: "DELETE" }
  );
}

export async function createTransfer(payload: TransferPayload): Promise<TransferResponse> {
  return request("/api/accounts/transfers", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function deleteTransfer(transferGroup: string): Promise<void> {
  return request<void>(
    `/api/accounts/transfers/${encodeURIComponent(transferGroup)}`,
    { method: "DELETE" }
  );
}

export async function updateMovement(accountId: string, movementId: string, payload: Partial<MovementCreatePayload>): Promise<Movement> {
  return request(`/api/accounts/${encodeURIComponent(accountId)}/movements/${encodeURIComponent(movementId)}`, { method: "PATCH", body: JSON.stringify(payload) });
}
