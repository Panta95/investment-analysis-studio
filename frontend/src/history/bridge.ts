/** Il trasporto resta indipendente da React e si disconnette al cambio utente. */
interface MutationBridge {
  readonly userId?: string;
  mutate<T>(path: string, options: RequestInit): Promise<T>;
}
let bridge: MutationBridge | null = null;
let generation = 0;
export const requestGeneration = () => generation;
export const mutationBridge = () => bridge;
export function installMutationBridge(next: MutationBridge) {
  bridge = next; generation++;
  return () => { if (bridge === next) { bridge = null; generation++; } };
}
export function mutationScope(path: string, method = "GET"): "supported" | "external" | null {
  if (!["POST", "PUT", "PATCH", "DELETE"].includes(method.toUpperCase())) return null;
  if ((method === "PUT" && /^\/api\/cards\/[^/]+\/tax-profile$/.test(path)) ||
      (method === "POST" && (path === "/api/tax-wallets" || /^\/api\/tax-wallets\/[^/]+\/activate$/.test(path))) ||
      (method === "PUT" && /^\/api\/tax-wallets\/[^/]+$/.test(path)) ||
      (method === "PATCH" && /^\/api\/tax-wallets\/[^/]+\/settlements\/[^/]+$/.test(path))) return "supported";
  if (/^\/api\/cards\/[^/]+\/replacement$/.test(path) ||
      /^\/api\/imports\/[^/]+\/commit$/.test(path) ||
      /^\/api\/portfolios\/[^/]+\/transactions(?:\/[^/]+)?$/.test(path) ||
      /^\/api\/accounts\/[^/]+\/movements(?:\/[^/]+)?$/.test(path) ||
      /^\/api\/accounts\/transfers(?:\/[^/]+)?$/.test(path) ||
      (method === "PATCH" && /^\/api\/portfolios\/[^/]+$/.test(path))) return "supported";
  return /^\/api\/(accounts|portfolios)(?:\/[^/]+)?$/.test(path) || (method.toUpperCase() === "POST" && path === "/api/construction/models") ? "external" : null;
}
