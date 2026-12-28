import type { BenchmarkOption } from "../components/ValueHistoryPanel";
import { buildBenchmarkOptions } from "../lib/benchmarks";
import type {
  BenchmarkKind,
  PortfolioGroup,
  PortfolioGroupListResponse,
  PortfolioGroupPayload,
  PortfolioHistory,
  WealthOverview
} from "../types/wealth";
import { historyQuery } from "./historyQuery";
import { request } from "./http";
import { listInstrumentCards } from "./instruments";
import { listPortfolios } from "./portfolios";

/** `includeCrypto` conta solo per chi ha le cripto, nella vista con la liquidità. */
export async function getWealthOverview(includeAccounts = true, includeCrypto = true, includeComposition = true): Promise<WealthOverview> {
  const composition = includeComposition ? "" : "&include_composition=false";
  return request(`/api/wealth/overview?include_accounts=${includeAccounts}&include_crypto=${includeCrypto}${composition}`);
}

export async function getWealthHistory(
  start?: string,
  benchmark?: { kind: BenchmarkKind; id: string } | null,
  includeAccounts = true,
  includeCrypto = true
): Promise<PortfolioHistory> {
  const query = historyQuery(start, benchmark, includeAccounts);
  return request(`/api/wealth/history${query}${query ? "&" : "?"}include_crypto=${includeCrypto}`);
}

/** Le opzioni del confronto per le viste aggregate, che non hanno altre
 *  ragioni di caricare schede e portafogli. Sta qui e non in lib/benchmarks
 *  perche' fa rete: la lib resta pura (e testabile senza un browser). */
export async function loadBenchmarkOptions(): Promise<BenchmarkOption[]> {
  const [cards, portfolios] = await Promise.all([
    listInstrumentCards({ status: "active", limit: 200 }),
    listPortfolios()
  ]);
  return buildBenchmarkOptions(cards.results, portfolios.results);
}

export async function listPortfolioGroups(): Promise<PortfolioGroupListResponse> {
  return request("/api/portfolio-groups");
}

export async function getPortfolioGroup(groupId: string): Promise<PortfolioGroup> {
  return request(`/api/portfolio-groups/${encodeURIComponent(groupId)}`);
}

export async function createPortfolioGroup(
  payload: PortfolioGroupPayload
): Promise<PortfolioGroup> {
  return request("/api/portfolio-groups", { method: "POST", body: JSON.stringify(payload) });
}

export async function updatePortfolioGroup(
  groupId: string,
  payload: Partial<PortfolioGroupPayload>
): Promise<PortfolioGroup> {
  return request(`/api/portfolio-groups/${encodeURIComponent(groupId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload)
  });
}

export async function deletePortfolioGroup(groupId: string): Promise<void> {
  return request<void>(`/api/portfolio-groups/${encodeURIComponent(groupId)}`, {
    method: "DELETE"
  });
}

export async function getGroupOverview(groupId: string, includeAccounts = true): Promise<WealthOverview> {
  return request(`/api/portfolio-groups/${encodeURIComponent(groupId)}/overview?include_accounts=${includeAccounts}`);
}

export async function getGroupHistory(
  groupId: string,
  start?: string,
  benchmark?: { kind: BenchmarkKind; id: string } | null,
  includeAccounts = true
): Promise<PortfolioHistory> {
  const query = historyQuery(start, benchmark, includeAccounts);
  return request(`/api/portfolio-groups/${encodeURIComponent(groupId)}/history${query}`);
}

/** Quanto hai presso un intermediario: la sua liquidita' piu' i portafogli che ci
 *  stanno appoggiati. E' un gruppo implicito, i cui membri li decide il conto. */
export async function getAccountOverview(accountId: string, includeAccounts = true): Promise<WealthOverview> {
  return request(`/api/accounts/${encodeURIComponent(accountId)}/overview?include_accounts=${includeAccounts}`);
}

export async function getAccountHistory(
  accountId: string,
  start?: string,
  benchmark?: { kind: BenchmarkKind; id: string } | null,
  includeAccounts = true
): Promise<PortfolioHistory> {
  const query = historyQuery(start, benchmark, includeAccounts);
  return request(`/api/accounts/${encodeURIComponent(accountId)}/history${query}`);
}
