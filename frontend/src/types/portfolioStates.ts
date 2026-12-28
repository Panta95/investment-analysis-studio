import type { CategoryId } from "./organization";
import type { TargetMeasure } from "./targetModels";

/**
 * Una riga dello stato: strumento e quote (per un'obbligazione il nominale), con la
 * categoria scelta per lo stato; null = quella predefinita della scheda.
 */
export interface StateRowInput { card_id: string; quantity: number; category_id?: CategoryId | null }
export interface PortfolioStateValues { as_of: string; note: string | null; cash: number; rows: StateRowInput[] }
export interface StateRow extends StateRowInput {
  card_name: string; isin: string | null; instrument_type: string | null; currency: string | null;
  /** Prezzo nella valuta dello strumento; per un'obbligazione il corso. */
  price: number | null; price_date: string | null; price_is_live: boolean;
  /** Euro per quota; null se mancano prezzo o cambio. */
  unit_value: number | null; market_value: number | null; warning: string | null;
  default_category: CategoryId | null;
  /** Lo stesso alla data dello stato: la chiusura e il cambio noti quel giorno. */
  as_of_price: number | null; as_of_price_date: string | null; as_of_market_value: number | null; as_of_warning: string | null;
}
export interface PortfolioState {
  id: string; as_of: string; note: string | null; cash: number; revision: number;
  created_at: string; updated_at: string; rows: StateRow[];
  instruments_value: number | null; total_value: number | null; complete: boolean;
  as_of_instruments_value: number | null; as_of_total_value: number | null; as_of_complete: boolean;
}

export type Cadence = "weekly" | "biweekly" | "monthly" | "bimonthly" | "quarterly";
export interface PlanSchedule { months: number; cadence: Cadence }
export interface PlanRow {
  card_id: string; label: string; isin: string | null;
  /** La voce Titoli di stato: si compra in euro, il titolo lo sceglie il mercato. */
  is_placeholder: boolean; in_target: boolean;
  current_quantity: number | null; current_value: number; current_pct: number;
  target_pct: number; target_value: number; delta_value: number;
  side: "buy" | "sell" | "hold"; quantity: number | null; unit_value: number | null;
  trade_value: number; residual: number; full_exit: boolean;
  final_quantity: number | null; final_value: number; final_pct: number;
  /** Il gruppo di strumenti equivalenti di cui la riga fa parte. */
  group_id?: string | null;
  /** La categoria in cui la riga pesa; null se non ne ha una. */
  category_id?: string | null;
}
/** Un gruppo di equivalenti nel piano: il target lo pesa come una posizione. */
export interface PlanGroup {
  id: string; name: string; card_ids: string[]; card_names: string[];
  side: "buy" | "sell" | "hold";
  buy_card_id: string | null; sell_card_id: string | null;
}
interface PlanOrder { card_id: string; label: string; side: "buy" | "sell"; quantity: number | null; amount: number }
export interface PlanStep { index: number; date: string; orders: PlanOrder[]; sells: number; buys: number; cash_after: number }
export interface TransitionPlan {
  state_id: string; as_of: string; model_id: string; model_name: string; measure: TargetMeasure;
  /** Un obiettivo o un modello di Modelli. */
  model_kind: "categories" | "instruments";
  start_date: string; contribution: number; buys: PlanSchedule; sells: PlanSchedule;
  instruments_value: number; cash_before: number; total: number;
  rows: PlanRow[]; steps: PlanStep[]; total_sell: number; total_buy: number; cash_after: number;
  /** Il peso della liquidita' nel target, in % del totale. */
  cash_target_pct?: number;
  /** Il saldo piu' basso lungo il piano: negativo, gli acquisti precedono le vendite. */
  min_cash: number; min_cash_date: string | null; warnings: string[];
  groups?: PlanGroup[];
}
export interface PlanRequest {
  /** Uno dei due: un obiettivo o un modello (a pesi). */
  targetModelId: string | null; modelPortfolioId: string | null; contribution: number; startDate: string; buys: PlanSchedule; sells: PlanSchedule;
  /** Per i gruppi di equivalenti: i membri scelti per comprare e per vendere. */
  buyWith?: string[]; sellWith?: string[];
}
