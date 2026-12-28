import { request } from "./http";
import type { TargetModel, TargetModelValues, TargetComparison, TargetProposal } from "../types/targetModels";
export const listTargetModels = (signal?: AbortSignal) => request<TargetModel[]>("/api/target-models", { signal });
export const getTargetModel = (id: string) => request<TargetModel>(`/api/target-models/${encodeURIComponent(id)}`);
export const createTargetModel = (values: TargetModelValues) => request<TargetModel>("/api/target-models", { method: "POST", body: JSON.stringify(values) });
export const updateTargetModel = (id: string, values: TargetModelValues, revision: number) => request<TargetModel>(`/api/target-models/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify({ ...values, expected_revision: revision }) });
export const deleteTargetModel = (id: string, revision: number) => request<void>(`/api/target-models/${encodeURIComponent(id)}?expected_revision=${revision}`, { method: "DELETE" });
export const getTargetComparison = (id: string, signal?: AbortSignal) => request<TargetComparison>(`/api/portfolios/${encodeURIComponent(id)}/target-comparison`, { signal });
export const getTargetProposal = (portfolioId: string) => request<TargetProposal>(`/api/portfolios/${encodeURIComponent(portfolioId)}/target-proposal`);
