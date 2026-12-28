import { request } from "./http";
import type { OrganizationValues, PortfolioOrganization } from "../types/organization";
export function getOrganization(id: string, signal?: AbortSignal): Promise<PortfolioOrganization> {
  return request(`/api/portfolios/${encodeURIComponent(id)}/organization`, { signal });
}
export function saveOrganization(id: string, values: OrganizationValues, revision: number): Promise<PortfolioOrganization> {
  return request(`/api/portfolios/${encodeURIComponent(id)}/organization`, {
    method: "PATCH", body: JSON.stringify({ ...values, expected_revision: revision })
  });
}
