import { API_BASE_URL, request } from "./http";
import { newUuid } from "../lib/uuid";
import type { Transaction, TransactionCreatePayload } from "../types/wealth";

export type ImportStatus = "ready" | "incomplete" | "duplicate" | "imported" | "excluded" | "ignored" | "merged" | "missing_transaction" | "integration" | "already_recorded";
/** Le scelte d'importazione del portafoglio. */
export interface ImportSettings { ignore_internal_transfers: boolean }
export interface ImportSource {
  name?: string; isin?: string; type?: string; trade_date?: string; value_date?: string | null;
  execution_time?: string; currency?: string; quantity?: number; total?: number;
  broker_order?: string; broker_id?: string | null; source_kind: "xlsx" | "pdf";
  /** Zurich: il broker non riporta l'ISIN, lo strumento è la sua denominazione. */
  broker?: string; instrument_key?: string; alias_card_id?: string;
  /** Riepilogo di un ordine in più tranche: escluso, i suoi eseguiti si registrano. */
  order_summary?: boolean;
  order_executions?: ImportSource[];
  execution_part_id?: string;
  occurrence_origin?: { document_id: string; filename: string; locator: string };
  order_error?: string;
  excluded?: string | null; details: Record<string, unknown>; payload: Partial<TransactionCreatePayload>;
}
export interface ImportRow {
  aggregation: { parts: number; quantity: number; price: number; total: number } | null;
  review: {
    aggregations: {
      documents: { document_id: string; locator: string }[];
      comparison_row_id: string | null; target_id: string | null;
      preview: Partial<TransactionCreatePayload> & { total: number; parts: number };
    }[];
    reasons: string[]; can_distinct: boolean; order_members: number;
    documents: (ImportRow["origins"][number] & { can_use: boolean; accepted: boolean; needs_review: boolean; comparison_row_id: string | null })[];
    transactions: (Transaction & { can_keep: boolean; broker_order: string | null; broker_id: string | null })[];
    comparisons: { row_id: string; version: number; payload: Partial<TransactionCreatePayload>; overrides: string[] }[];
  };
  diagnostic_reference?: string | null;
  reconciliation: { kind?: string; resolved?: boolean; source_row_id?: string; source_version?: number; differences: { field: string; current: unknown; incoming: unknown }[] };
  id: string; version: number; source: ImportSource; payload: Partial<TransactionCreatePayload>;
  status: ImportStatus; errors: string[]; missing: string[]; overrides: string[];
  /** Il tipo della scheda scelta: sul certificato il dividendo è un premio. */
  instrument_type?: string | null;
  origins: { document_id: string; filename: string; locator: string; extracted?: ImportSource }[];
  cards: { id: string; name: string; exchange?: string; isin?: string | null; currency?: string }[]; candidates: Transaction[];
  draft_matches: { id: string; name: string; source_kind: string; batch_id: string }[];
  target_id: string | null; transaction_id: string | null; merged_into: string | null;
  /** Il movimento sul conto, nella valuta della sezione che lo riceve. */
  cash_amount: number | null; cash_change: number | null; cash_currency?: string | null;
}
export interface ImportDecision {
  action: "use_document" | "keep_existing" | "distinct" | "manual" | "aggregate_parts";
  document_id?: string; locator?: string; comparison_row_id?: string;
  documents?: { document_id: string; locator: string }[];
}
export const resolveImportRow = (preview: ImportPreview, row: ImportRow, decision: ImportDecision, fields: Partial<TransactionCreatePayload> = {}, target?: string | null) =>
  request<{ batch_id: string; message: string }>(`/api/import-rows/${row.id}`, { method: "PATCH", body: JSON.stringify({ version: row.version, preview_token: preview.preview_token, decision, fields, ...(target !== undefined ? { target_id: target } : {}) }) });
/** Un ordine con più contabili da sommare: la somma è già calcolata, o l'errore che la impedisce. */
export interface ImportOrderGroup {
  broker_order: string; row_ids: string[];
  summary: { parts: number; quantity: number | null; price: number | null; fees: number | null; total: number; target_id: string | null } | null;
  error: string | null;
}
export interface ImportDocument { id: string; filename: string; available: boolean; size: number; created_at?: string }
export interface ImportPreview {
  id: string; portfolio_id: string; portfolio_name: string; account_name: string | null; created_at: string;
  preview_token: string; rows: ImportRow[]; orders: ImportOrderGroup[];
  documents: ImportDocument[];
  settings: ImportSettings;
}
export interface ImportBatch {
  id: string; created_at: string; row_count: number; document_count: number;
  /** Righe registrate, escluse e ancora aperte (né registrate né unite né escluse). */
  recorded_rows: number; excluded_rows: number; open_rows: number;
}
export const listImports = (portfolioId: string) => request<ImportBatch[]>(`/api/portfolios/${portfolioId}/imports`);
export const clearImports = (portfolioId: string) => request<{ deleted_batches: number; deleted_rows: number; deleted_documents: number; remaining_files: number }>(`/api/portfolios/${portfolioId}/imports`, { method: "DELETE" });
export const getImportSettings = (portfolioId: string) => request<ImportSettings>(`/api/portfolios/${portfolioId}/import-settings`);
export const setImportSettings = (portfolioId: string, settings: ImportSettings) =>
  request<ImportSettings>(`/api/portfolios/${portfolioId}/import-settings`, { method: "PUT", body: JSON.stringify(settings) });
export const getImport = (batchId: string) => request<ImportPreview>(`/api/imports/${batchId}`);
export const deleteImport = (batchId: string) => request<{ remaining_files: number }>(`/api/imports/${batchId}`, { method: "DELETE" });
export const deleteImportRow = (row: ImportRow) => request<{ batch_id: string; batch_deleted: boolean; deleted_rows: number; deleted_documents: string[]; remaining_files: number }>(`/api/import-rows/${row.id}?version=${row.version}`, { method: "DELETE" });
export const commitImport =(preview: ImportPreview, rows: ImportRow[]) => request<{ inserted: number; updated: number }>(`/api/imports/${preview.id}/commit`, {
  method: "POST", body: JSON.stringify({ preview_token: preview.preview_token, rows: rows.map(r => ({ id: r.id, version: r.version })) })
});
interface AggregationSummary { parts: number; quantity: number; price: number; total: number; fees: number; target_id: string | null }
export const aggregateImport = (preview: ImportPreview, rows: ImportRow[]) => request<{ batch_id: string; row_id: string; summary: AggregationSummary }>(`/api/imports/${preview.id}/aggregate`, {
  method: "POST", body: JSON.stringify({ preview_token: preview.preview_token, rows: rows.map(r => ({ id: r.id, version: r.version })) }),
});
/** Tutti gli ordini sommabili della bozza in un colpo: ognuno diventa la sua operazione. */
export interface ImportOrdersAggregation {
  batch_id: string;
  aggregated: { broker_order: string; row_id: string; summary: AggregationSummary }[];
  skipped: { broker_order: string; reason: string | null }[];
}
export const aggregateImportOrders = (preview: ImportPreview) => request<ImportOrdersAggregation>(`/api/imports/${preview.id}/aggregate-orders`, {
  method: "POST", body: JSON.stringify({ preview_token: preview.preview_token }),
});
export const importDocumentUrl = (id: string) => `${API_BASE_URL}/api/import-documents/${id}`;
export const deleteImportDocument = (id?: string) => request(`/api/import-documents${id ? `/${id}` : ""}`, { method: "DELETE" });
export async function uploadImport(portfolioId: string, file: File, batchId?: string, asNewPart = false, uploadId: string = newUuid()): Promise<{ batch_id: string; already_loaded: boolean; diagnostic_reference?: string | null }> {
  if (file.size > 10 * 1024 * 1024) throw new Error("Ogni file può occupare al massimo 10 MB.");
  const data = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = () => reject(new Error("Impossibile leggere il file."));
    reader.readAsDataURL(file);
  });
  return request(`/api/portfolios/${portfolioId}/imports`, { method: "POST", body: JSON.stringify({ filename: file.name, content_base64: data, batch_id: batchId, as_new_part: asNewPart, upload_id: uploadId }) });
}
