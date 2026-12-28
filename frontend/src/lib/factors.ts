import type { FactorMetadata, SeriesKind, SeriesUnit } from "../types/factors";

export const SERIES_KINDS: Record<SeriesKind, string> = {
  total_return_index: "Indice total return", price_index: "Indice di prezzo",
  etf_proxy: "ETF come proxy", long_short: "Fattore long-short",
  excess_return: "Rendimento in eccesso", risk_free_index: "Indice monetario",
  risk_free_return: "Rendimento monetario", macro_change: "Variazione macro",
};
export const SERIES_UNITS: Record<SeriesUnit, string> = {
  index_points: "Punti indice / prezzo", decimal: "Decimali (0.015 = 1,5%)",
  percent: "Percentuali (1.5 = 1,5%)", basis_points: "Punti base (100 = 1 punto %)",
};
export const FREQUENCIES = { daily: "Giornaliera", weekly: "Settimanale", monthly: "Mensile" };
export const HEDGING = { unknown: "Non dichiarata", unhedged: "Non coperta", hedged: "Coperta", not_applicable: "Non applicabile" };
export const isIndexKind = (kind: SeriesKind) => ["total_return_index", "price_index", "etf_proxy", "risk_free_index"].includes(kind);
export function eligibleRiskFree(metadata: FactorMetadata): boolean {
  return metadata.kind === "risk_free_index" && metadata.currency === "EUR" && metadata.frequency === "daily"
    && ["not_applicable", "unhedged"].includes(metadata.hedging);
}
