export interface CmaAsset {
  id: string; name: string; group: "equity" | "bonds" | "cash" | "gold" | "commodities" | "inflation" | "excluded";
  arithmetic_pct: number; compound_pct: number; volatility_pct: number; hedging: string; benchmark: string;
}
export interface CmaSummary { id: string; name: string; edition_year: number; as_of: string; source_url: string; filename: string }
export interface CmaEdition extends CmaSummary { assets: CmaAsset[]; correlation: number[][]; parser_version: string }
export interface CmaImportInput { filename: string; content_base64: string; as_of: string; source_url?: string; sheet?: string; columns?: Record<string, string>; preview_token?: string }
export interface CmaImportPreview { data: CmaEdition; preview_token: string; matrix_min_eigenvalue: number; warnings: string[] }
export interface ExposureWeight { asset_id: string; weight_pct: number }
export interface CmaMapping {
  id: string; card_id: string; card_name: string; edition_id: string; revision: number; exposures: ExposureWeight[];
  annual_cost_pct: number | null; gold_tracker: boolean; confirmed: true; notes: string;
}
export interface ConstructionPosition { weight_pct: number; asset_id?: string | null; card_id?: string | null; mapping_id?: string | null; implementation_card_id?: string | null; annual_cost_pct?: number | null }
export interface Allocation { id: string; name: string; kind: "assets" | "instruments"; positions: ConstructionPosition[]; source_snapshot?: { model_id: string; imported_at: string; normalization: string; input_total: number; allocation_mode: string } | null }
export interface CmaScenario { id: string; name: string; original: boolean; equity_delta_pp: number; correlation_blend: number; return_overrides: Record<string, number>; volatility_overrides: Record<string, number>; inflation_pct: number | null }
export interface ConstructionConfig { edition_id: string; capital: number; years: number; rebalancing: "yearly" | "monthly" | "none"; seed: number; allocations: Allocation[]; scenarios: CmaScenario[] }
export interface ConstructionProjectSummary { id: string; name: string; revision: number; updated_at: string; edition_id: string | null; allocations: number; scenarios: number }
export interface ConstructionProject { id: string; name: string; revision: number; updated_at: string; configuration: ConstructionConfig }
interface Correction { scenario_id: string; scenario_name: string; arithmetic_max: number; log_max: number; effective_max: number; original_correlation: number[][]; effective_correlation: number[][] }
export interface ConstructionSnapshot { methodology: string; configuration: ConstructionConfig; edition: CmaEdition; assets: CmaAsset[]; corrections: Correction[]; warnings: string[]; prepared_at?: string; allocations: { id: string; name: string; positions: { name: string; cost_pct: number | null; cost_source: string; weight_pct: number; exposures: ExposureWeight[] }[] }[] }
export interface ConstructionPreview { preview_token: string; snapshot: ConstructionSnapshot }
export interface BandPoint { month: number; p05: number; p25: number; p50: number; p75: number; p95: number }
export interface ConstructionResult {
  allocation_id: string; allocation_name: string; scenario_id: string; scenario_name: string; original: boolean; inflation_pct: number;
  arithmetic_pct: number; volatility_pct: number; terminal_p05: number; terminal_median: number; terminal_p95: number; terminal_real_median: number;
  probability_loss_pct: number; probability_real_loss_pct: number; expected_shortfall_pct: number; drawdown_median_pct: number; drawdown_p95_pct: number;
  bands: BandPoint[]; risk_contributions: { asset_id: string; name: string; weight_pct: number; risk_pct: number | null }[];
}
export interface ConstructionRunSummary { id: string; project_id: string | null; status: "running" | "completed" | "cancelled" | "interrupted" | "failed"; progress: number; created_at: string }
export interface ConstructionRun extends ConstructionRunSummary { snapshot: ConstructionSnapshot; error: string | null; result: { methodology: string; paths: number; results: ConstructionResult[] } | null }
