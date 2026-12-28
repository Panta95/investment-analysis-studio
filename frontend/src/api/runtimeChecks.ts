import type { PriceValidationDetails } from "../types/priceValidation";
import { API_BASE_URL, request } from "./http";

export type RuntimeKind = "morningstar" | "yahoo" | "borsa_bond" | "borsa_certificate";
export type RuntimeState = "pending" | "running" | "passed" | "failed" | "not_applicable" | "interrupted";
export interface RuntimeSelection { kind: RuntimeKind; identifier?: string; card_id?: string }
export interface RuntimeCatalog {
  targets: { kind: RuntimeKind; provider: string; label: string; identifier: string; steps: string[] }[];
  messages: Record<string, string>;
}
export interface RuntimeResult extends PriceValidationDetails {
  status: RuntimeState; code: string | null; count: number;
  first_date: string | null; last_date: string | null; currency: string | null;
  security_id: string | null; exchange: string | null;
  preview: Record<string, string | number | null>[];
  traceback: unknown[];
}
export interface RuntimeStep {
  id: string; kind: RuntimeKind; provider: string; label: string; step: string;
  target: { kind: RuntimeKind; identifier: string; security_id?: string | null; currency?: string | null };
  status: RuntimeState; duration_ms: number | null; result: RuntimeResult | null;
}
export interface RuntimeSummary {
  id: string; status: RuntimeState; created_at: string; finished_at: string | null; error_code: string | null;
}
export interface RuntimeRun extends RuntimeSummary {
  start_date: string; end_date: string; steps: RuntimeStep[];
}
const base = "/api/admin/diagnostics/runtime-tests";
export const runtimeCatalog = () => request<RuntimeCatalog>(`${base}/catalog`);
export const runtimeRuns = () => request<{ runs: RuntimeSummary[] }>(base);
export const runtimeRun = (id: string) => request<RuntimeRun>(`${base}/${encodeURIComponent(id)}`);
export const startRuntimeRun = (selections: RuntimeSelection[]) => request<RuntimeRun>(base, { method: "POST", body: JSON.stringify({ selections }) });
export const cancelRuntimeRun = (id: string) => request<RuntimeRun>(`${base}/${encodeURIComponent(id)}/cancel`, { method: "POST" });
export const runtimeExportUrl = (id: string) => `${API_BASE_URL}${base}/${encodeURIComponent(id)}/export`;
