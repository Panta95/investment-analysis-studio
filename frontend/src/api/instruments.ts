import type {
  HoldingRefreshPayload,
  HoldingSnapshot,
  InstrumentCardConflictDetail,
  InstrumentCardCreatePayload,
  ExposureOverride,
  InstrumentCardDetail,
  CardMarket,
  CardPosition,
  InstrumentCardListResponse,
  InstrumentCardOverviewResponse,
  InstrumentCardSummary,
  InstrumentCardPreviewResponse,
  InstrumentCardUpdatePayload,
  InstrumentSearchResponse,
  InstrumentSearchResult
} from "../types/instrument";
import type {
  MorningstarSessionInfo,
  PriceRefreshResponse,
  ProviderLiteral,
  QuoteResult,
  SearchResponse
} from "../types/market";
import { announceDownload } from "./activity";
import { request } from "./http";

export async function searchInstrumentCards(
  query: string,
  limit = 10
): Promise<InstrumentSearchResponse> {
  const params = new URLSearchParams({
    q: query,
    limit: String(limit)
  });
  return request(`/api/cards/search?${params.toString()}`);
}

export async function searchInstruments(
  provider: ProviderLiteral,
  query: string,
  limit = 8
): Promise<SearchResponse> {
  const params = new URLSearchParams({
    provider,
    q: query,
    limit: String(limit)
  });
  return request(`/api/instruments/search?${params.toString()}`);
}

export async function lookupEquityIsin(
  ticker: string,
  name?: string
): Promise<{ ticker: string; isin: string | null }> {
  const params = new URLSearchParams({ ticker });
  if (name) params.set("name", name);
  return request(`/api/instruments/equity-isin?${params.toString()}`);
}

export async function previewInstrumentCard(input: {
  identifier: string;
  instrument_type?: "etf" | "fund" | "bond" | "certificate";
  selected_result?: InstrumentSearchResult | null;
  include_issuer_links?: boolean;
  manual_fields?: Record<string, unknown>;
}): Promise<InstrumentCardPreviewResponse> {
  return request("/api/cards/preview", {
    method: "POST",
    body: JSON.stringify(input)
  });
}

/** Il conflitto che la creazione solleverebbe (già in archivio, altro listing). */
export async function checkInstrumentCardConflict(input: {
  instrument_type: string;
  isin?: string | null;
  morningstar_security_id?: string | null;
  yahoo_symbol?: string | null;
  canonical_symbol?: string | null;
  exchange?: string | null;
  currency?: string | null;
}): Promise<{ conflict: Omit<InstrumentCardConflictDetail, "requested_listing"> | null }> {
  return request("/api/cards/conflict-check", {
    method: "POST",
    body: JSON.stringify(input)
  });
}

export async function createInstrumentCard(payload: InstrumentCardCreatePayload): Promise<InstrumentCardDetail> {
  return request("/api/cards", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

/** Tutte le schede con prezzo, un anno e cose da controllare, per l'elenco. */
export async function getInstrumentOverview(): Promise<InstrumentCardOverviewResponse> {
  return request("/api/cards/overview");
}

/** La tua posizione nello strumento, sommata sui tuoi portafogli reali. */
export async function getCardPosition(cardId: string): Promise<CardPosition> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/position`);
}

/** Quotazione, rendimenti, rischio e avvisi di una scheda, per la Panoramica. */
export async function getCardMarket(cardId: string): Promise<CardMarket> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/market`);
}

export async function listInstrumentCards(params: {
  query?: string;
  status?: string;
  instrumentType?: string;
  limit?: number;
  offset?: number;
} = {}): Promise<InstrumentCardListResponse> {
  const query = new URLSearchParams();
  if (params.query) query.set("query", params.query);
  if (params.status) query.set("status", params.status);
  if (params.instrumentType) query.set("instrument_type", params.instrumentType);
  query.set("limit", String(params.limit ?? 50));
  query.set("offset", String(params.offset ?? 0));
  return request(`/api/cards?${query.toString()}`);
}

/** Tutte le schede, a pagine: il limite di 200 per richiesta lascerebbe fuori le altre. */
export async function listAllInstrumentCards(params: { status?: string } = {}): Promise<InstrumentCardSummary[]> {
  const cards: InstrumentCardSummary[] = [];
  for (let offset = 0; ; offset += 200) {
    const batch = await listInstrumentCards({ ...params, limit: 200, offset });
    cards.push(...batch.results);
    if (offset + batch.results.length >= batch.total || !batch.results.length) return cards;
  }
}

export async function getInstrumentCardQuote(cardId: string): Promise<QuoteResult> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/quote`);
}

export async function getInstrumentUsage(cardId: string): Promise<import("../components/CardLifecycle").CardUsageData> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/usage`);
}

export async function getMorningstarSession(): Promise<MorningstarSessionInfo> {
  return request("/api/morningstar/session");
}

export async function refreshMorningstarSession(): Promise<MorningstarSessionInfo> {
  return request("/api/morningstar/session/refresh", { method: "POST" });
}

export async function getInstrumentCard(cardId: string): Promise<InstrumentCardDetail> {
  return request(`/api/cards/${encodeURIComponent(cardId)}`);
}

export async function getPrivateCardNote(cardId: string): Promise<{ note: string }> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/private-note`);
}

export async function savePrivateCardNote(cardId: string, note: string): Promise<{ note: string }> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/private-note`, {
    method: "PUT",
    body: JSON.stringify({ note })
  });
}

export async function refreshInstrumentCardMetadata(cardId: string): Promise<InstrumentCardDetail> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/metadata/refresh`, {
    method: "POST"
  });
}

/** `force` riscarica anche una serie già all'ultima seduta: serve quando si
 *  sospetta che in cache ci sia un dato sbagliato, non solo vecchio. */
export async function refreshInstrumentCardPrices(
  cardId: string,
  options: { force?: boolean } = {}
): Promise<PriceRefreshResponse> {
  const query = options.force ? "?force=true" : "";
  const response = request<PriceRefreshResponse>(`/api/cards/${encodeURIComponent(cardId)}/prices/refresh${query}`, {
    method: "POST"
  });
  announceDownload();
  return response;
}

export async function updateInstrumentCard(
  cardId: string,
  payload: InstrumentCardUpdatePayload
): Promise<InstrumentCardDetail> {
  return request(`/api/cards/${encodeURIComponent(cardId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload)
  });
}

export async function deleteInstrumentCard(cardId: string, previewToken: string): Promise<void> {
  return request<void>(`/api/cards/${encodeURIComponent(cardId)}`, {
    method: "DELETE", headers: { "X-Card-Preview-Token": previewToken }
  });
}

export async function refreshInstrumentHoldings(
  cardId: string,
  payload: HoldingRefreshPayload
): Promise<HoldingSnapshot> {
  const response = request<HoldingSnapshot>(`/api/cards/${encodeURIComponent(cardId)}/holdings/refresh`, {
    method: "POST",
    body: JSON.stringify(payload)
  });
  announceDownload();
  return response;
}

export async function getHoldingSnapshot(
  cardId: string,
  snapshotId: string
): Promise<HoldingSnapshot> {
  return request(
    `/api/cards/${encodeURIComponent(cardId)}/holdings/snapshots/${encodeURIComponent(
      snapshotId
    )}`
  );
}

export async function selectHoldingSnapshot(
  cardId: string,
  snapshotId: string
): Promise<HoldingSnapshot> {
  return request(
    `/api/cards/${encodeURIComponent(cardId)}/holdings/snapshots/${encodeURIComponent(
      snapshotId
    )}/select`,
    { method: "POST" }
  );
}

export async function saveCardExposure(
  cardId: string,
  payload: Partial<ExposureOverride>
): Promise<InstrumentCardDetail> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/exposure`, {
    method: "PUT",
    body: JSON.stringify(payload)
  });
}

export async function clearCardExposure(cardId: string): Promise<InstrumentCardDetail> {
  return request(`/api/cards/${encodeURIComponent(cardId)}/exposure`, { method: "DELETE" });
}
