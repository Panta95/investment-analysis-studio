import type {
  AnalysisCurrencyMode,
  AnalysisInstrumentInput,
  AnalysisPortfolioInput,
  AnalysisResponse,
  HoldingsComparison,
  MaxStartStrategy,
  ProviderLiteral,
  RollingWindowPosition,
  RollingWindowUnit
} from "../types/market";
import type { ServerWatchlist, WatchlistListResponse } from "../types/watchlist";
import { request } from "./http";

export async function compareAnalysis(payload: {
  instruments?: AnalysisInstrumentInput[];
  portfolios?: AnalysisPortfolioInput[];
  start_date: string;
  end_date: string;
  rolling_window_value: number;
  rolling_window_unit: RollingWindowUnit;
  rolling_window_position: RollingWindowPosition;
  currency_mode?: AnalysisCurrencyMode;
}): Promise<AnalysisResponse> {
  return request("/api/analysis/compare", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function compareHoldings(cardIds: string[]): Promise<HoldingsComparison> {
  return request("/api/instruments/holdings/compare", {
    method: "POST",
    body: JSON.stringify({ card_ids: cardIds })
  });
}

export async function getMaxStartDate(payload: {
  instruments?: AnalysisInstrumentInput[];
  portfolios?: AnalysisPortfolioInput[];
  end_date: string;
  strategy: MaxStartStrategy;
}): Promise<{
  provider: ProviderLiteral | "mixed";
  strategy: MaxStartStrategy;
  start_date: string;
  per_symbol: Array<Record<string, string>>;
}> {
  return request("/api/instruments/max-start", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function listWatchlists(): Promise<WatchlistListResponse> {
  return request("/api/watchlists");
}

export async function saveWatchlist(payload: {
  name: string;
  payload: Record<string, unknown>;
}): Promise<ServerWatchlist> {
  return request("/api/watchlists", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function deleteWatchlist(watchlistId: string): Promise<void> {
  return request<void>(`/api/watchlists/${encodeURIComponent(watchlistId)}`, {
    method: "DELETE"
  });
}
