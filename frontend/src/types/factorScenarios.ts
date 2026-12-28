import type { FactorAnalysisRequest, FactorAnalysisResult } from "./factorAnalysis";

export interface HistoricalSelection {
  episode: "financial_crisis" | "covid" | "inflation_2022" | "custom";
  start?: string | null;
  end?: string | null;
}
export interface FactorScenarioRequest {
  configuration: FactorAnalysisRequest;
  objective_portfolio_id: string | null;
  objective_rebalancing: "monthly" | "none";
  historical: HistoricalSelection;
  shock: { values: Record<string, number> } | null;
}
export interface HistoricalReplay {
  status: "available" | "unavailable" | "outside_linear_range";
  reason: string | null;
  actual_kind: "observed_twr" | "composition_simulation";
  expected_periods: number;
  available_periods: number;
  start_date: string | null;
  end_date: string | null;
  actual_compounded_return: number | null;
  reconstructed_compounded_return: number | null;
  points: {
    start_date: string;
    end_date: string;
    factors: Record<string, number>;
    risk_free_return: number | null;
    actual_return: number;
    reconstructed_return: number;
    actual_cumulative_return: number;
    reconstructed_cumulative_return: number | null;
  }[];
}
export interface ShockImpact {
  factor_contributions: Record<string, number>;
  total_impact: number;
  outside_sample_keys: string[];
  outside_linear_range: boolean;
}
export interface FactorScenarioResult {
  methodology_version: "factor-scenarios-v1";
  configuration: FactorScenarioRequest;
  generated_at: string;
  primary: FactorAnalysisResult;
  objective: FactorAnalysisResult | null;
  active_risk: {
    observations: number;
    variance: number;
    systematic_variance: number;
    residual_variance: number;
    residual_covariance: number;
    systematic_residual_covariance: number;
    tracking_error_annualized_pct: number;
    reconciliation_error: number;
    beta_differences: Record<string, number>;
  } | null;
  historical_window: { name: string; start: string; end: string; context_source: string | null; window_convention: string };
  primary_history: HistoricalReplay;
  objective_history: HistoricalReplay | null;
  primary_shock: ShockImpact | null;
  objective_shock: ShockImpact | null;
  warnings: string[];
}
