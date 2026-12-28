import type { RegressionRiskFree } from "./factors";
export type RegressionFrequency = "monthly" | "weekly";

export interface RegressionRequest {
  benchmark_card_id?: string | null;
  benchmark_portfolio_id?: string | null;
  start?: string | null;
  end?: string | null;
  frequency: RegressionFrequency;
  rolling_window: number;
  risk_free_series_id?: string | null;
  risk_free_revision_id?: string | null;
}

export interface RegressionCoefficient {
  name: string;
  estimate: number;
  standard_error: number | null;
  ci_low: number | null;
  ci_high: number | null;
  p_value: number | null;
}

export interface RegressionFit {
  observations: number;
  start_date: string;
  end_date: string;
  coefficients: RegressionCoefficient[];
  r_squared: number;
  adjusted_r_squared: number;
  residual_volatility_pct: number;
  intercept_annualized_pct: number;
  hac_lags: number;
  inference: "HAC-Bartlett-t";
  warnings: string[];
}

export interface PortfolioRegression {
  methodology_version: string;
  portfolio_id: string;
  portfolio_name: string;
  benchmark_name: string;
  currency: "EUR";
  perspective: "actual_history";
  return_basis: "total_returns_no_risk_free" | "excess_returns";
  risk_free: RegressionRiskFree | null;
  configuration: RegressionRequest;
  generated_at: string;
  fit: RegressionFit;
  rolling: { date: string; fit: RegressionFit | null; reason: string | null }[];
  sample: {
    start_date: string;
    end_date: string;
    portfolio_return: number;
    benchmark_return: number;
    risk_free_return: number | null;
    portfolio_excess_return: number | null;
    benchmark_excess_return: number | null;
    fitted_return: number | null;
    residual: number | null;
  }[];
  excluded_periods: number;
  warnings: string[];
}
