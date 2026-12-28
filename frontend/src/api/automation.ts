import { request } from "./http";
import type { AutomationOverview, AutomationPolicy, AutomationRun } from "../types/automation";

export function getAutomation(): Promise<AutomationOverview> {
  return request("/api/admin/automation");
}
export function saveAutomation(policy: AutomationPolicy): Promise<AutomationOverview> {
  return request("/api/admin/automation", { method: "PUT", body: JSON.stringify(policy) });
}
interface RunFilters { target?: string; outcome?: string; q?: string }

export function getAutomationRuns(limit = 50, filters: RunFilters = {}): Promise<{ results: AutomationRun[] }> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (filters.target) params.set("target", filters.target);
  if (filters.outcome) params.set("outcome", filters.outcome);
  if (filters.q?.trim()) params.set("q", filters.q.trim());
  return request(`/api/admin/automation/runs?${params}`);
}
