import type { FactorMetadata, FactorRevision } from "./factors";
import type { FactorAttribution } from "./factorAttribution";
import type { RegressionFit, RegressionFrequency } from "./regression";

export interface AnalysisFactor {
  source: "card" | "series";
  id: string;
  revision_id?: string | null;
  role: "equity" | "rates" | "credit" | "gold" | "fx" | "style" | "other";
}
export interface FactorAnalysisRequest {
  portfolio_id: string;
  perspective: "actual_history" | "current_composition" | "model";
  model: "benchmark" | "multi_asset" | "french";
  currency: "EUR" | "USD";
  frequency: RegressionFrequency;
  start?: string | null;
  end?: string | null;
  rebalancing: "monthly" | "none";
  rolling_window: number;
  factors: AnalysisFactor[];
  include_momentum: boolean;
  risk_free_series_id?: string | null;
  risk_free_revision_id?: string | null;
}
export interface FactorDescription {
  key: string;
  name: string;
  selection: AnalysisFactor;
  kind: string;
  unit: string;
  transformation: string;
  metadata: FactorMetadata | null;
  revision: FactorRevision | null;
}
export interface ChronologicalValidation {
  status: "available" | "insufficient";
  reason: string | null;
  training_observations: number;
  observations: number;
  rmse_pct: number | null;
  mae_pct: number | null;
  r_squared_vs_mean: number | null;
  points: { date: string; actual: number; predicted: number; historical_mean: number }[];
}
export interface CompositionWeight { card_id: string; name: string; weight_pct: number; price_date: string | null }
/** Il campione che userebbe un calcolo: `POST /api/factor-analysis/check`. */
export interface FactorHistoryCheck {
  observations: number;
  minimum: number;
  start_date: string | null;
  end_date: string | null;
  rolling_estimates: number;
  sources: { name: string; role: "target" | "factor" | "monetary"; start_date: string | null; end_date: string | null }[];
  excluded: CompositionWeight[];
}
export interface FactorAnalysisResult {
  methodology_version: string;
  configuration: FactorAnalysisRequest;
  generated_at: string;
  target: {
    name: string;
    snapshot_date: string | null;
    simulation_start_date: string | null;
    weights: CompositionWeight[];
    /** Obbligazioni dirette e certificati lasciati fuori dalla simulazione, col peso di prima. */
    excluded?: CompositionWeight[];
    rebalancing: string | null;
    costs: string;
  };
  factors: FactorDescription[];
  monetary: FactorDescription | null;
  return_basis: "total_returns" | "excess_returns";
  fit: RegressionFit;
  rolling: { date: string; fit: RegressionFit | null; reason: string | null }[];
  diagnostics: {
    keys: string[];
    correlation: number[][];
    vif: Record<string, number | null>;
    condition_number: number;
    joint_wald_p_value: number | null;
    autocorrelation_p_value: number | null;
    autocorrelation_lags: number;
    heteroskedasticity_p_value: number | null;
    influential_count: number;
    influential: { date: string; studentized_residual: number | null; cooks_distance: number | null }[];
  };
  validation: ChronologicalValidation;
  comparison: { name: string; fit: RegressionFit; validation: ChronologicalValidation } | null;
  attribution: FactorAttribution;
  sample: { start_date: string; end_date: string; portfolio_return: number; risk_free_return: number | null; target_return: number; factors: Record<string, number>; fitted_return: number | null; residual: number | null }[];
  excluded_periods: number;
  warnings: string[];
}
export interface FactorConfiguration {
  id: string;
  name: string;
  configuration: FactorAnalysisRequest;
  updated_at: string;
}
