import type { FactorAnalysisRequest, FactorAnalysisResult, FactorConfiguration, FactorHistoryCheck } from "../types/factorAnalysis";
import type { FactorDataOverview, FactorImportPreview, FactorImportRequest, FactorSeries, FactorSeriesDetail } from "../types/factors";
import type { FactorScenarioRequest, FactorScenarioResult } from "../types/factorScenarios";
import { request } from "./http";

export function listFactorSeries(): Promise<FactorSeries[]> {
  return request("/api/factor-series");
}

export function analyzeFactorModel(payload: FactorAnalysisRequest, signal?: AbortSignal): Promise<FactorAnalysisResult> {
  return request("/api/factor-analysis", { method: "POST", body: JSON.stringify(payload), signal });
}

export function checkFactorHistory(payload: FactorAnalysisRequest, signal?: AbortSignal): Promise<FactorHistoryCheck> {
  return request("/api/factor-analysis/check", { method: "POST", body: JSON.stringify(payload), signal });
}

export function updateFactorConfiguration(id: string, name: string, configuration: FactorAnalysisRequest): Promise<FactorConfiguration> {
  return request(`/api/factor-analysis/configurations/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify({ name, configuration }) });
}

export function listFactorConfigurations(): Promise<FactorConfiguration[]> {
  return request("/api/factor-analysis/configurations");
}

export function analyzeFactorScenarios(payload: FactorScenarioRequest, signal?: AbortSignal): Promise<FactorScenarioResult> {
  return request("/api/factor-analysis/scenarios", { method: "POST", body: JSON.stringify(payload), signal });
}

export function saveFactorConfiguration(name: string, configuration: FactorAnalysisRequest): Promise<FactorConfiguration> {
  return request("/api/factor-analysis/configurations", { method: "POST", body: JSON.stringify({ name, configuration }) });
}

export function deleteFactorConfiguration(id: string): Promise<void> {
  return request(`/api/factor-analysis/configurations/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function getFactorSeries(id: string, revisionId?: string): Promise<FactorSeriesDetail> {
  const query = revisionId ? `?revision_id=${encodeURIComponent(revisionId)}` : "";
  return request(`/api/factor-series/${encodeURIComponent(id)}${query}`);
}

export function previewFactorImport(payload: FactorImportRequest): Promise<FactorImportPreview> {
  return request("/api/factor-series/import/preview", { method: "POST", body: JSON.stringify(payload) });
}

export function importFactorCsv(payload: FactorImportRequest): Promise<FactorSeries> {
  return request("/api/factor-series/import", { method: "POST", body: JSON.stringify(payload) });
}

export function refreshFactorSource(provider: string): Promise<{ series: FactorSeries[]; updated: number }> {
  return request(`/api/factor-series/providers/${encodeURIComponent(provider)}/refresh`, { method: "POST" });
}

export function getFactorDataOverview(): Promise<FactorDataOverview> {
  return request("/api/factor-series/overview");
}

export function deleteFactorSeries(id: string): Promise<void> {
  return request(`/api/factor-series/${encodeURIComponent(id)}`, { method: "DELETE" });
}
