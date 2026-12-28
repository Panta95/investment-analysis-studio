import type { AnalysisFactor, FactorAnalysisRequest } from "../types/factorAnalysis";
import { clearDraftPrefix, draftStorage } from "./sessionDraft";

const PREFIX = "investimenti:factor-draft:";
const VERSION = 1;
const ROLES = new Set(["equity", "rates", "credit", "gold", "fx", "style", "other"]);
const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const oneOf = (value: unknown, choices: string[]) => typeof value === "string" && choices.includes(value);
const optionalId = (value: unknown) => value == null || typeof value === "string";
function optionalDate(value: unknown) {
  if (value == null) return true;
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

/** Una bozza può essere incompleta (portafoglio/fonti ancora vuoti).
 * Si controlla la forma, senza applicare i vincoli di un calcolo già pronto. */
export function factorDraftFromStored(value: unknown): FactorAnalysisRequest | null {
  if (!isRecord(value) || value.version !== VERSION || !isRecord(value.request)) return null;
  const r = value.request;
  if (typeof r.portfolio_id !== "string" ||
      !oneOf(r.perspective, ["actual_history", "current_composition", "model"]) ||
      !oneOf(r.model, ["benchmark", "multi_asset", "french"]) ||
      !oneOf(r.currency, ["EUR", "USD"]) ||
      !oneOf(r.frequency, ["monthly", "weekly"]) ||
      !oneOf(r.rebalancing, ["monthly", "none"]) ||
      typeof r.rolling_window !== "number" || !Number.isFinite(r.rolling_window) ||
      typeof r.include_momentum !== "boolean" || !optionalDate(r.start) || !optionalDate(r.end) ||
      !optionalId(r.risk_free_series_id) || !optionalId(r.risk_free_revision_id) ||
      !Array.isArray(r.factors) || r.factors.length > 6) return null;
  const factors: AnalysisFactor[] = [];
  for (const f of r.factors) {
    if (!isRecord(f) || (f.source !== "card" && f.source !== "series") ||
        typeof f.id !== "string" || (typeof f.role !== "string" || !ROLES.has(f.role)) || !optionalId(f.revision_id)) return null;
    factors.push({ source: f.source, id: f.id, role: f.role as AnalysisFactor["role"], revision_id: f.revision_id as string | null | undefined });
  }
  return {
    portfolio_id: r.portfolio_id, perspective: r.perspective as FactorAnalysisRequest["perspective"],
    model: r.model as FactorAnalysisRequest["model"], currency: r.currency as FactorAnalysisRequest["currency"],
    frequency: r.frequency as FactorAnalysisRequest["frequency"], rebalancing: r.rebalancing as FactorAnalysisRequest["rebalancing"],
    rolling_window: r.rolling_window, include_momentum: r.include_momentum, factors,
    start: r.start as string | null | undefined, end: r.end as string | null | undefined,
    risk_free_series_id: r.risk_free_series_id as string | null | undefined,
    risk_free_revision_id: r.risk_free_revision_id as string | null | undefined,
  };
}

export function readFactorDraft(userId: string, storage = draftStorage()) {
  if (!storage) return null;
  try {
    const raw = storage.getItem(PREFIX + userId);
    return raw ? factorDraftFromStored(JSON.parse(raw)) : null;
  } catch { return null; }
}

/** La configurazione salvata da cui parte la bozza, se c'è. */
export function readFactorSavedId(userId: string, storage = draftStorage()): string | null {
  if (!storage) return null;
  try {
    const raw = storage.getItem(PREFIX + userId);
    const value: unknown = raw ? JSON.parse(raw) : null;
    return isRecord(value) && typeof value.saved_id === "string" ? value.saved_id : null;
  } catch { return null; }
}

export function writeFactorDraft(userId: string, request: FactorAnalysisRequest, storage = draftStorage(), savedId: string | null = null) {
  if (!storage) return;
  try {
    // La whitelist esclude risultati ed eventuali proprietà estranee alla richiesta.
    const draft = factorDraftFromStored({ version: VERSION, request });
    if (draft) storage.setItem(PREFIX + userId, JSON.stringify({ version: VERSION, request: draft, ...(savedId ? { saved_id: savedId } : {}) }));
  } catch { /* La bozza in memoria resta disponibile se lo storage è pieno. */ }
}
export function clearFactorDrafts(storage = draftStorage()) { clearDraftPrefix(PREFIX, storage); }
