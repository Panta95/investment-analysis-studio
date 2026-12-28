import { request } from "./http";
import type { EquivalentGroup, EquivalentGroupValues } from "../types/equivalents";

const path = (id: string) => `/api/equivalent-groups/${encodeURIComponent(id)}`;
export const listEquivalentGroups = (signal?: AbortSignal) => request<EquivalentGroup[]>("/api/equivalent-groups", { signal });
export const createEquivalentGroup = (values: EquivalentGroupValues) => request<EquivalentGroup>("/api/equivalent-groups", { method: "POST", body: JSON.stringify(values) });
export const updateEquivalentGroup = (id: string, values: EquivalentGroupValues, revision: number) =>
  request<EquivalentGroup>(path(id), { method: "PUT", body: JSON.stringify({ ...values, expected_revision: revision }) });
export const deleteEquivalentGroup = (id: string, revision: number) => request<void>(`${path(id)}?expected_revision=${revision}`, { method: "DELETE" });
