import type { BenchmarkKind } from "../types/wealth";
import { querySuffix } from "./query";

/** start e benchmark, condivisi dalle history aggregate (patrimonio, gruppi,
 *  intermediari): il confronto e' lo stesso del portafoglio singolo. */
export function historyQuery(
  start?: string,
  benchmark?: { kind: BenchmarkKind; id: string } | null,
  includeAccounts?: boolean
): string {
  const params = new URLSearchParams();
  if (includeAccounts !== undefined) params.set("include_accounts", String(includeAccounts));
  if (start) params.set("start", start);
  if (benchmark) {
    params.set(
      benchmark.kind === "card" ? "benchmark_card_id" : "benchmark_portfolio_id",
      benchmark.id
    );
  }
  return querySuffix(params);
}
