import { API_BASE_URL, request } from "./http";
import type {
  AccountType, AddressInput, BalanceInput, CosmosSiblings, CryptoAddress, CryptoAsset, CryptoChecks, CryptoHistory, CryptoOverview, CryptoSearchResult,
  CryptoVenue, CsvPreview, Custody, EvmNetworkId, ExchangeId, ExchangeKey, Family, PriceRefreshReport, ProviderCheckReport,
  ImportBatch, ImportChoices, ImportPreview, OperationInput, OperationList, OperationOptions, CryptoOperation, PriceHint, ReadReport, Reconcile,
  TaxAssetCost, TaxAssetLots, TaxImpact, TaxOverview, TaxYearDetail
} from "../types/crypto";

const id = encodeURIComponent;

export function getCryptoOverview(signal?: AbortSignal): Promise<CryptoOverview> {
  return request("/api/crypto/overview", { signal });
}

export function getCryptoHistory(start?: string, signal?: AbortSignal, source: "snapshots" | "registry" = "snapshots"): Promise<CryptoHistory> {
  const params = new URLSearchParams();
  if (start) params.set("start", start);
  if (source !== "snapshots") params.set("source", source);
  const query = params.toString();
  return request(`/api/crypto/history${query ? `?${query}` : ""}`, { signal });
}

export function listCryptoAssets(): Promise<{ results: CryptoAsset[]; total: number }> {
  return request("/api/crypto/assets");
}

export function getCryptoAsset(assetId: string, signal?: AbortSignal): Promise<CryptoAsset> {
  return request(`/api/crypto/assets/${id(assetId)}`, { signal });
}

export function searchCryptoAssets(query: string, signal?: AbortSignal): Promise<{ results: CryptoSearchResult[] }> {
  return request(`/api/crypto/assets/search?q=${id(query)}`, { signal });
}

export function addCryptoAsset(payload: { coingecko_id?: string | null; fiat_currency?: string | null }):
  Promise<{ asset: CryptoAsset; created: boolean; prices: PriceRefreshReport | null }> {
  return request("/api/crypto/assets", { method: "POST", body: JSON.stringify(payload) });
}

export function updateCryptoAsset(assetId: string, payload: Partial<Pick<CryptoAsset,
  "name" | "kind" | "anchor" | "emt_euro" | "reference_coingecko_id" | "price_provider" | "price_symbol" | "swap_relevant_from" | "underlying_asset_id">>): Promise<CryptoAsset> {
  return request(`/api/crypto/assets/${id(assetId)}`, { method: "PATCH", body: JSON.stringify(payload) });
}

export function deleteCryptoAsset(assetId: string): Promise<void> {
  return request(`/api/crypto/assets/${id(assetId)}`, { method: "DELETE" });
}

export function reviewCryptoAsset(assetId: string): Promise<CryptoAsset> {
  return request(`/api/crypto/assets/${id(assetId)}/review`, { method: "POST" });
}

export function importCryptoPrices(assetId: string, content: string, apply: boolean): Promise<CsvPreview> {
  return request(`/api/crypto/assets/${id(assetId)}/prices/csv`, { method: "POST", body: JSON.stringify({ content, apply }) });
}

export function refreshCryptoPrices(payload: { asset_ids?: string[]; full?: boolean; force?: boolean } = {}): Promise<PriceRefreshReport> {
  return request("/api/crypto/prices/refresh", { method: "POST", body: JSON.stringify(payload) });
}

export function cryptoLogoUrl(assetId: string): string {
  return `${API_BASE_URL}/api/crypto/assets/${id(assetId)}/logo`;
}

export function listCryptoVenues(): Promise<{ results: CryptoVenue[]; total: number; custody: Record<Custody, number>; usd_rate: number | null }> {
  return request("/api/crypto/venues");
}

export function createCryptoVenue(payload: {
  name: string; custody: Custody; note?: string | null; balances?: BalanceInput[];
  kind?: "manual" | "wallet" | "exchange"; family?: Family; addresses?: AddressInput[];
  exchange?: ExchangeId; credentials?: ExchangeKey;
}): Promise<CryptoVenue> {
  return request("/api/crypto/venues", { method: "POST", body: JSON.stringify(payload) });
}

export function updateCryptoVenue(venueId: string, payload: { name?: string; custody?: Custody; note?: string | null; archived?: boolean; tax_container?: string | null; stamp_duty_paid?: boolean }): Promise<CryptoVenue> {
  return request(`/api/crypto/venues/${id(venueId)}`, { method: "PATCH", body: JSON.stringify(payload) });
}

/** Il contenitore della dichiarazione dal 1° gennaio di un anno (vuoto: la venue da sola). */
export function setCryptoContainerFrom(venueId: string, fromYear: number, container: string | null): Promise<CryptoVenue> {
  return request(`/api/crypto/venues/${id(venueId)}/containers`, { method: "PUT", body: JSON.stringify({ from_year: fromYear, container }) });
}

export function removeCryptoContainerFrom(venueId: string, fromYear: number): Promise<CryptoVenue> {
  return request(`/api/crypto/venues/${id(venueId)}/containers/${fromYear}`, { method: "DELETE" });
}

export function deleteCryptoVenue(venueId: string): Promise<void> {
  return request(`/api/crypto/venues/${id(venueId)}`, { method: "DELETE" });
}

/** Una chiave nuova per un exchange: l'app la controlla come la prima. */
export function replaceCryptoKey(venueId: string, key: ExchangeKey): Promise<CryptoVenue> {
  return request(`/api/crypto/venues/${id(venueId)}/credentials`, { method: "PUT", body: JSON.stringify(key) });
}

/** Il ticker di un exchange è questo asset dell'anagrafica. */
export function setCryptoAlias(source: ExchangeId, ticker: string, assetId: string): Promise<void> {
  return request("/api/crypto/aliases", { method: "POST", body: JSON.stringify({ source, ticker, asset_id: assetId }) });
}

export function saveCryptoBalances(venueId: string, balances: BalanceInput[]): Promise<CryptoVenue> {
  return request(`/api/crypto/venues/${id(venueId)}/balances`, { method: "PUT", body: JSON.stringify({ balances }) });
}

export function addCryptoAddress(venueId: string, payload: AddressInput & { family?: Family }): Promise<CryptoAddress> {
  return request(`/api/crypto/venues/${id(venueId)}/addresses`, { method: "POST", body: JSON.stringify(payload) });
}

/** Collega un indirizzo a una venue manuale: la venue diventa un wallet. */
export function linkCryptoAddress(venueId: string, payload: AddressInput & { family: Family }): Promise<CryptoAddress> {
  return request(`/api/crypto/venues/${id(venueId)}/link`, { method: "POST", body: JSON.stringify(payload) });
}

export function getCosmosSiblings(address: string, signal?: AbortSignal): Promise<CosmosSiblings> {
  return request(`/api/crypto/cosmos/siblings?${new URLSearchParams({ address })}`, { signal });
}

export function updateCryptoAddress(addressId: string, payload: { label?: string | null; networks?: EvmNetworkId[]; account_type?: AccountType }): Promise<CryptoAddress> {
  return request(`/api/crypto/addresses/${id(addressId)}`, { method: "PATCH", body: JSON.stringify(payload) });
}

export function deleteCryptoAddress(addressId: string): Promise<void> {
  return request(`/api/crypto/addresses/${id(addressId)}`, { method: "DELETE" });
}

/** Rilegge un wallet o un exchange, o tutti: un xpub può chiedere fino a un minuto. */
export function readCryptoBalances(venueId?: string | null): Promise<ReadReport> {
  return request("/api/crypto/balances/read", { method: "POST", body: JSON.stringify({ venue_id: venueId ?? null }) });
}

export function getCryptoChecks(signal?: AbortSignal): Promise<CryptoChecks> {
  return request("/api/crypto/checks", { signal });
}

export function ignoreCryptoToken(network: string, contract: string, ignored: boolean): Promise<void> {
  return request("/api/crypto/tokens/ignore", { method: "POST", body: JSON.stringify({ network, contract, ignored }) });
}

export function recognizeCryptoToken(network: string, contract: string):
  Promise<{ asset: CryptoAsset; created: boolean; prices: PriceRefreshReport | null }> {
  return request("/api/crypto/tokens/recognize", { method: "POST", body: JSON.stringify({ network, contract }) });
}

export function linkCryptoToken(network: string, contract: string, assetId: string): Promise<CryptoAsset> {
  return request("/api/crypto/tokens/link", { method: "POST", body: JSON.stringify({ network, contract, asset_id: assetId }) });
}

export function checkCryptoProviders(): Promise<ProviderCheckReport> {
  return request("/api/crypto/providers/check", { method: "POST", body: "{}" });
}

/* ------------------------------------------------------------ registro */

export interface OperationFilters {
  q?: string;
  kind?: string;
  asset_id?: string;
  venue_id?: string;
  year?: string;
  source?: string;
  attention?: boolean;
  offset?: number;
  limit?: number;
}

export function listCryptoOperations(filters: OperationFilters = {}, signal?: AbortSignal): Promise<OperationList> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value === undefined || value === "" || value === false) continue;
    params.set(key, String(value));
  }
  const query = params.toString();
  return request(`/api/crypto/operations${query ? `?${query}` : ""}`, { signal });
}

export function getCryptoOperationOptions(): Promise<OperationOptions> {
  return request("/api/crypto/operations/options");
}

export function createCryptoOperation(payload: OperationInput): Promise<CryptoOperation> {
  return request("/api/crypto/operations", { method: "POST", body: JSON.stringify(payload) });
}

export function updateCryptoOperation(operationId: string, payload: OperationInput): Promise<CryptoOperation> {
  return request(`/api/crypto/operations/${id(operationId)}`, { method: "PUT", body: JSON.stringify(payload) });
}

export function deleteCryptoOperation(operationId: string): Promise<void> {
  return request(`/api/crypto/operations/${id(operationId)}`, { method: "DELETE" });
}

/** Il prezzo del giorno di un asset: i controlli e le proposte del modulo. */
export function getCryptoPriceHint(assetId: string, at: string, signal?: AbortSignal): Promise<PriceHint> {
  return request(`/api/crypto/operations/price?asset_id=${id(assetId)}&at=${id(at)}`, { signal });
}

export function listCryptoImports(): Promise<{ results: ImportBatch[]; total: number }> {
  return request("/api/crypto/imports");
}

export function uploadCryptoImport(filename: string, content: string): Promise<ImportPreview> {
  return request("/api/crypto/imports", { method: "POST", body: JSON.stringify({ filename, content }) });
}

export function getCryptoImport(batchId: string): Promise<ImportPreview> {
  return request(`/api/crypto/imports/${id(batchId)}`);
}

export function chooseCryptoImport(batchId: string, choices: ImportChoices): Promise<ImportPreview> {
  return request(`/api/crypto/imports/${id(batchId)}`, { method: "PATCH", body: JSON.stringify(choices) });
}

export function addCryptoImportAsset(batchId: string, key: string, coingeckoId?: string | null): Promise<ImportPreview> {
  return request(`/api/crypto/imports/${id(batchId)}/assets`, { method: "POST", body: JSON.stringify({ key, coingecko_id: coingeckoId ?? null }) });
}

export function commitCryptoImport(batchId: string): Promise<{ summary: Record<string, number>; batch: ImportBatch }> {
  return request(`/api/crypto/imports/${id(batchId)}/commit`, { method: "POST", body: "{}" });
}

export function undoCryptoImport(batchId: string): Promise<{ batch: ImportBatch }> {
  return request(`/api/crypto/imports/${id(batchId)}/undo`, { method: "POST", body: "{}" });
}

export function discardCryptoImport(batchId: string): Promise<void> {
  return request(`/api/crypto/imports/${id(batchId)}`, { method: "DELETE" });
}

/** L'indirizzo del file da scaricare: registro nel formato di scambio o rapporto. */
export function cryptoExportUrl(kind: "registry" | "report", year: string, notes: boolean): string {
  const params = new URLSearchParams({ kind });
  if (kind === "registry" && year) params.set("year", year);
  if (kind === "registry" && !notes) params.set("notes", "false");
  return `${API_BASE_URL}/api/crypto/export?${params.toString()}`;
}

export function getCryptoReconcile(signal?: AbortSignal): Promise<Reconcile> {
  return request("/api/crypto/reconcile", { signal });
}

export function explainCryptoDifference(payload: { venue_id: string; network: string | null; asset_id: string; note: string }): Promise<Reconcile> {
  return request("/api/crypto/reconcile/explain", { method: "POST", body: JSON.stringify(payload) });
}

export function reopenCryptoDifference(payload: { venue_id: string; network: string | null; asset_id: string }): Promise<Reconcile> {
  return request("/api/crypto/reconcile/reopen", { method: "POST", body: JSON.stringify(payload) });
}

export function compoundCryptoAdjustment(payload: { venue_id: string; rows: { network: string | null; asset_id: string }[]; at: string; reason: string }): Promise<CryptoOperation> {
  return request("/api/crypto/reconcile/compound", { method: "POST", body: JSON.stringify(payload) });
}

export function getCryptoTax(signal?: AbortSignal): Promise<TaxOverview> {
  return request("/api/crypto/tax", { signal });
}

export function getCryptoTaxAsset(assetId: string, signal?: AbortSignal): Promise<TaxAssetLots> {
  return request(`/api/crypto/tax/assets/${id(assetId)}`, { signal });
}

export function getCryptoTaxYear(year: number, signal?: AbortSignal): Promise<TaxYearDetail> {
  return request(`/api/crypto/tax/years/${year}`, { signal });
}

export function closeCryptoTaxYear(year: number): Promise<TaxYearDetail> {
  return request(`/api/crypto/tax/years/${year}/close`, { method: "POST" });
}

export function reopenCryptoTaxYear(year: number): Promise<TaxYearDetail> {
  return request(`/api/crypto/tax/years/${year}/reopen`, { method: "POST" });
}

/** Il CSV dell'anno per il commercialista: cessioni, proventi, prospetto. */
export function cryptoTaxYearExportUrl(year: number): string {
  return `${API_BASE_URL}/api/crypto/tax/years/${year}/export`;
}

/** Cosa cambia negli anni chiusi se si salva (o si toglie) un'operazione. */
export function getCryptoTaxImpact(payload: { operation: OperationInput | null; operation_id?: string | null }, signal?: AbortSignal): Promise<TaxImpact> {
  return request("/api/crypto/tax/impact", { method: "POST", body: JSON.stringify(payload), signal });
}

export function getCryptoTaxCost(assetId: string, at: string, without?: string, signal?: AbortSignal): Promise<TaxAssetCost> {
  const params = new URLSearchParams({ asset_id: assetId, at });
  if (without) params.set("without", without);
  return request(`/api/crypto/tax/cost?${params.toString()}`, { signal });
}
