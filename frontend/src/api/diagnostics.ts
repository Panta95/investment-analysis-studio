import { API_BASE_URL, request } from "./http";

export interface DiagnosticStatus {
  morningstar_prices?: { status: string; stage?: string; at?: string; error_code?: string };
  architecture: string; parser: string; pypdf: string | null; openpyxl: string | null;
  app_version: string; commit: string | null; python: string; mstarpy: string | null;
  uptime_seconds: number; debug_active: boolean; expires_at: string | null; persistent: boolean;
  morningstar_session: { status: string; age_hours: number | null; max_age_hours: number };
  /** L'ultima chiamata per provider dall'avvio del backend. */
  providers?: Record<string, { status: "ok" | "failed"; operation: string | null; error_code: string | null; at: string }>;
}
export interface DiagnosticEvent {
  id: string; timestamp: string; level: string; event: string;
  provider: string | null; request_id: string | null; operation_id: string | null;
  operation?: string; error_code?: string; duration_ms?: number;
  [key: string]: unknown;
}
interface DiagnosticPage { events: DiagnosticEvent[]; next_cursor: string | null }
const base = "/api/admin/diagnostics";
export const diagnosticStatus = () => request<DiagnosticStatus>(`${base}/status`);
export const setDiagnosticDebug = (action: "start" | "extend" | "stop") =>
  request<DiagnosticStatus>(`${base}/debug`, { method: "POST", body: JSON.stringify({ action }) });
export const diagnosticEvents = (query: URLSearchParams, signal?: AbortSignal) =>
  request<DiagnosticPage>(`${base}/events?${query}`, { signal });
export const diagnosticExportUrl = (query: URLSearchParams) => `${API_BASE_URL}${base}/export?${query}`;

export interface DiagnosticIssue {
  id: string; code: string; title: string; action: string; level: string;
  category: string; activity: string | null; provider: string | null;
  entity_type: string | null; entity_id: string | null; card_id: string | null;
  first_seen: string; last_seen: string; last_success_at: string | null;
  event_count: number; attempt_count: number;
  /** Tentativi per ora nelle ultime 24 ore: 0 = 23 ore fa, 23 = l'ora in corso. */
  hours?: number[];
}
export interface DiagnosticIssueSummary {
  errors: number; errors_resolved: number; warnings: number; warnings_resolved: number;
  attempts: number; events: number; top_provider: { provider: string; attempts: number } | null;
}
export interface DiagnosticIssuePage {
  issues: DiagnosticIssue[]; total: number; truncated: boolean; next_cursor: string | null;
  summary?: DiagnosticIssueSummary;
}
export const diagnosticIssues = (query: URLSearchParams, signal?: AbortSignal) =>
  request<DiagnosticIssuePage>(`${base}/issues?${query}`, { signal });
