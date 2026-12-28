export interface AttributionPeriod {
  start_date: string;
  end_date: string;
  portfolio_return: number;
  contributions: Record<string, number>;
  wealth_before: number;
  cumulative_return: number;
  cumulative_contributions: Record<string, number>;
  reconciliation_error: number;
}

export interface FactorAttribution {
  methodology_version: "factor-attribution-v1";
  coefficient_basis: "full_sample_ols";
  returns: {
    method: "chronological_wealth_linking";
    return_basis: "total_returns";
    compounded_return: number;
    linked_contributions: Record<string, number>;
    reconciliation_error: number;
    max_period_reconciliation_error: number;
    periods: AttributionPeriod[];
  };
  risk: {
    method: "sample_covariance_euler";
    return_basis: "total_returns" | "excess_returns";
    observations: number;
    covariance_ddof: 1;
    periods_per_year: number;
    status: "available" | "near_zero_variance";
    variance_floor: number;
    variance: number;
    volatility_annualized_pct: number;
    systematic_variance: number;
    residual_variance: number;
    systematic_residual_covariance: number;
    reconciliation_error: number;
    contribution_reconciliation_error: number;
    factor_keys: string[];
    factor_covariance: number[][];
    contributions: {
      key: string;
      variance_contribution: number;
      share_pct: number | null;
      volatility_contribution_annualized_pct: number | null;
    }[];
    total_return_variance: number;
    risk_free_variance: number;
    risk_free_target_covariance: number;
    total_reconciliation_error: number;
  };
}
