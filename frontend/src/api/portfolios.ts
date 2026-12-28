import type {
  PortfolioComposition,
  PortfolioCreatePayload,
  PortfolioDetail,
  PortfolioKind,
  PortfolioListResponse,
  PortfolioUpdatePayload,
  ModelBacktest,
  ModelsOverview,
  ModelUsage,
  RealPortfoliosOverview
} from "../types/portfolio";
import type { BondAnalysis, BondSalePreview, BondSaleRequest } from "../types/bonds";
import type { PortfolioRegression, RegressionRequest } from "../types/regression";
import type { TradeTiming } from "../types/trade";
import type {
  BenchmarkKind,
  PortfolioAttribution,
  PortfolioContribution,
  PortfolioEntryPlan,
  PortfolioHistory,
  PortfolioPerformance,
  PortfolioRebalance,
  RebalanceMode
} from "../types/wealth";
import { historyQuery } from "./historyQuery";
import { API_BASE_URL, request } from "./http";
import { querySuffix } from "./query";

export async function getPortfolioRegression(
  portfolioId: string,
  payload: RegressionRequest,
  signal?: AbortSignal,
): Promise<PortfolioRegression> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/regression`, {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}

export async function listPortfolios(kind?: PortfolioKind): Promise<PortfolioListResponse> {
  const params = new URLSearchParams();
  if (kind) params.set("kind", kind);
  return request(`/api/portfolios${querySuffix(params)}`);
}

export async function getModelsOverview(): Promise<ModelsOverview> {
  return request("/api/models/overview");
}

export async function getRealPortfoliosOverview(signal?: AbortSignal): Promise<RealPortfoliosOverview> {
  return request("/api/real-portfolios/overview", { signal });
}

/** Le operazioni di tutti i portafogli reali in un CSV, con la colonna del portafoglio. */
export function allTransactionsExportUrl(): string {
  return `${API_BASE_URL}/api/real-portfolios/transactions/export`;
}

export async function getModelUsage(portfolioId: string): Promise<ModelUsage> {
  return request(`/api/models/${encodeURIComponent(portfolioId)}/usage`);
}

export async function getModelBacktest(portfolioId: string, years = 5, signal?: AbortSignal): Promise<ModelBacktest> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/backtest?years=${years}`, { signal });
}

export async function createPortfolio(payload: PortfolioCreatePayload): Promise<PortfolioDetail> {
  return request("/api/portfolios", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function getPortfolio(portfolioId: string): Promise<PortfolioDetail> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}`);
}

export async function updatePortfolio(
  portfolioId: string,
  payload: PortfolioUpdatePayload
): Promise<PortfolioDetail> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload)
  });
}

export async function deletePortfolio(portfolioId: string): Promise<void> {
  return request<void>(`/api/portfolios/${encodeURIComponent(portfolioId)}`, {
    method: "DELETE"
  });
}

export async function getPortfolioComposition(
  portfolioId: string,
  companiesLimit = 100
): Promise<PortfolioComposition> {
  const params = new URLSearchParams({ companies_limit: String(companiesLimit) });
  return request(
    `/api/portfolios/${encodeURIComponent(portfolioId)}/composition?${params.toString()}`
  );
}

export async function getPortfolioPerformance(
  portfolioId: string
): Promise<PortfolioPerformance> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/performance`);
}

export async function getPortfolioHistory(
  portfolioId: string,
  start?: string,
  benchmark?: { kind: BenchmarkKind; id: string } | null
): Promise<PortfolioHistory> {
  const query = historyQuery(start, benchmark);
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/history${query}`);
}

/**
 * Il tratto di storia chiesto a `trade-history`. Senza niente l'endpoint parte
 * dalla prima operazione (o dagli ultimi tre anni); `allHistory` vuole tutta la
 * serie in cache, ed è il "Max" dei grafici.
 */
export type TradeHistoryRange = { start?: string; allHistory?: boolean };

export async function getCardTradeHistory(
  cardId: string,
  // Senza portfolioId il grafico aggrega gli acquisti fatti sulla stessa scheda in
  // tutti i portafogli; con, si restringe a uno solo.
  portfolioId?: string,
  range: TradeHistoryRange = {},
  inEur?: boolean
): Promise<TradeTiming> {
  const params = new URLSearchParams();
  if (portfolioId) params.set("portfolio_id", portfolioId);
  if (range.start) params.set("start", range.start);
  if (range.allHistory) params.set("all_history", "true");
  if (inEur) params.set("in_eur", "true");
  return request(`/api/cards/${encodeURIComponent(cardId)}/trade-history${querySuffix(params)}`);
}

export async function getPortfolioAttribution(
  portfolioId: string
): Promise<PortfolioAttribution> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/attribution`);
}

export async function getPortfolioContribution(
  portfolioId: string
): Promise<PortfolioContribution> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/contribution`);
}

/** Per i gruppi di strumenti equivalenti: i membri scelti per comprare e per vendere. */
export interface EquivalentChoiceLists { buyWith: string[]; sellWith: string[] }

// Il modello e' quello associato al portafoglio, lo stesso del Modello obiettivo in Pianificazione.
export async function getPortfolioRebalance(
  portfolioId: string,
  contribution: number,
  mode: RebalanceMode,
  tolerancePct = 0,
  wholeQuantities = false,
  modelBands = false,
  choices: EquivalentChoiceLists = { buyWith: [], sellWith: [] }
): Promise<PortfolioRebalance> {
  const params = new URLSearchParams({
    contribution: String(contribution),
    mode,
    tolerance_pct: String(tolerancePct),
    whole_quantities: String(wholeQuantities),
    model_bands: String(modelBands)
  });
  choices.buyWith.forEach(id => params.append("buy_with", id));
  choices.sellWith.forEach(id => params.append("sell_with", id));
  return request(
    `/api/portfolios/${encodeURIComponent(portfolioId)}/rebalance?${params.toString()}`
  );
}

/** Senza importo (null) il piano investe la liquidita' del conto oltre la sua quota nel modello. */
export async function getPortfolioEntryPlan(
  portfolioId: string,
  amount: number | null,
  instalments: number,
  months: number,
  buyWith: string[] = []
): Promise<PortfolioEntryPlan> {
  const params = new URLSearchParams({
    instalments: String(instalments),
    months: String(months)
  });
  buyWith.forEach(id => params.append("buy_with", id));
  if (amount != null) params.set("amount", String(amount));
  return request(
    `/api/portfolios/${encodeURIComponent(portfolioId)}/entry-plan?${params.toString()}`
  );
}

export async function getBondAnalysis(portfolioId: string, cardId: string): Promise<BondAnalysis> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/bonds/${encodeURIComponent(cardId)}`);
}

export async function previewBondSale(portfolioId: string, cardId: string, payload: BondSaleRequest): Promise<BondSalePreview> {
  return request(`/api/portfolios/${encodeURIComponent(portfolioId)}/bonds/${encodeURIComponent(cardId)}/sale-preview`, {
    method: "POST",
    body: JSON.stringify(payload)
  });
}
