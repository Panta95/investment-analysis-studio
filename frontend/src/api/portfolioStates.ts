import { request } from "./http";
import type { PlanRequest, PortfolioState, PortfolioStateValues, TransitionPlan } from "../types/portfolioStates";
const base = "/api/portfolio-states";
const url = (id: string) => `${base}/${encodeURIComponent(id)}`;
export const listPortfolioStates = (signal?: AbortSignal) => request<PortfolioState[]>(base, { signal });
export const createPortfolioState = (values: PortfolioStateValues) => request<PortfolioState>(base, { method: "POST", body: JSON.stringify(values) });
export const updatePortfolioState = (id: string, values: PortfolioStateValues, revision: number) => request<PortfolioState>(url(id), { method: "PUT", body: JSON.stringify({ ...values, expected_revision: revision }) });
export const deletePortfolioState = (id: string, revision: number) => request<void>(`${url(id)}?expected_revision=${revision}`, { method: "DELETE" });
export function getTransitionPlan(stateId: string, plan: PlanRequest, signal?: AbortSignal) {
  const params = new URLSearchParams({
    contribution: String(plan.contribution), start_date: plan.startDate,
    buy_months: String(plan.buys.months), buy_cadence: plan.buys.cadence,
    sell_months: String(plan.sells.months), sell_cadence: plan.sells.cadence
  });
  if (plan.targetModelId) params.set("target_model_id", plan.targetModelId);
  if (plan.modelPortfolioId) params.set("model_portfolio_id", plan.modelPortfolioId);
  plan.buyWith?.forEach(id => params.append("buy_with", id));
  plan.sellWith?.forEach(id => params.append("sell_with", id));
  return request<TransitionPlan>(`${url(stateId)}/plan?${params}`, { signal });
}
