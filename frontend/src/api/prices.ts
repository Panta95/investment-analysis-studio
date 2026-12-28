import type {
  PriceCoverage,
  PriceExclusionResponse,
  PriceSeriesResponse,
  PriceSourcesResponse,
  ProviderLiteral
} from "../types/market";
import type {
  FxRefreshResponse
} from "../types/portfolio";
import { announceDownload } from "./activity";
import { request } from "./http";

/** Con `cardId` la copertura è quella della fonte che l'analisi userà per la scheda. */
export async function getPriceCoverage(
  provider: ProviderLiteral | "manual",
  symbol: string,
  cardId?: string | null
): Promise<PriceCoverage> {
  const params = new URLSearchParams({ provider, symbol });
  if (cardId) params.set("card_id", cardId);
  return request(`/api/instruments/prices/coverage?${params.toString()}`);
}

export async function addManualPrice(
  cardId: string,
  payload: { trade_date: string; price: number; note?: string }
): Promise<{ card_id: string; trade_date: string; price: number; note?: string | null; warnings?: string[] }> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/prices/manual`, {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function deleteManualPrice(cardId: string, tradeDate: string): Promise<void> {
  await request(`/api/cards/${encodeURIComponent(cardId)}/prices/manual/${encodeURIComponent(tradeDate)}`, {
    method: "DELETE"
  });
}

export async function getPriceSources(cardId: string): Promise<PriceSourcesResponse> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/prices/sources`);
}

export async function getPriceSeries(
  cardId: string,
  provider?: string
): Promise<PriceSeriesResponse> {
  const query = provider ? `?provider=${encodeURIComponent(provider)}` : "";
  return request(`/api/cards/${encodeURIComponent(cardId)}/prices/series${query}`);
}

export async function addPriceExclusion(
  cardId: string,
  payload: { provider: string; trade_date: string; reason?: string | null }
): Promise<PriceExclusionResponse> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/prices/exclusions`, {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function removePriceExclusion(
  cardId: string,
  provider: string,
  tradeDate: string
): Promise<PriceExclusionResponse> {
  return request(
    `/api/cards/${encodeURIComponent(cardId)}/prices/exclusions/${encodeURIComponent(
      provider
    )}/${encodeURIComponent(tradeDate)}`,
    { method: "DELETE" }
  );
}

export async function refreshFxRates(currencies: string[] = [], signal?: AbortSignal): Promise<FxRefreshResponse> {
  const response = request<FxRefreshResponse>("/api/fx/rates/refresh", {
    method: "POST",
    body: JSON.stringify({ currencies }),
    signal,
  });
  announceDownload();
  return response;
}

/** Battito della pagina visibile: il server legge i prezzi correnti solo con qualcuno collegato. */
export async function sendPresence(): Promise<{ quotes_version: string | null; app_version?: string | null }> {
  return request("/api/presence", { method: "POST" });
}
