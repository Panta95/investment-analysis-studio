/** Rendimenti annui composti, in frazione (0.0324 = 3,24%). */
export interface BondYields {
  settlement_date: string;
  gross: number;
  net: number | null;
  net_without_gain_tax: number | null;
  modified_duration: number;
}

export interface BondAnalysis {
  card_id: string;
  quantity: number;
  tax_rate: number;
  purchases: { transaction_id: string; trade_date: string; quantity: number; price: number; yields: BondYields | null }[];
  position_net_yield: number | null;
  current_price: number | null;
  current_price_date: string | null;
  current: BondYields | null;
  warnings: string[];
}

export interface BondSaleRequest {
  quantity: number;
  price: number;
  trade_date: string;
  fees: number;
}

export interface BondSalePreview {
  card_id: string;
  trade_date: string;
  settlement_date: string;
  quantity: number;
  price: number;
  proceeds: number;
  fees: number;
  cost_basis: number;
  accrued: number;
  accrued_tax: number;
  issue_discount: number | null;
  issue_discount_tax: number;
  /** Positivo plusvalenza, negativo minusvalenza. */
  fiscal_result: number;
  gain_tax: number;
  loss_carried: number;
  loss_weight: number;
  tax_rate: number;
  net_cash: number;
  break_even_price: number;
  hold: {
    maturity_date: string;
    coupons: number;
    coupons_net: number;
    redemption: number;
    fiscal_result: number;
    net_cash: number;
    net_yield_given_up: BondYields | null;
  } | null;
  wallet: { wallet_id: string; error: string | null; totals: Record<string, number> | null; incomplete: boolean } | null;
  warnings: string[];
}
