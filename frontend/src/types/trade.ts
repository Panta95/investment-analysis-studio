/**
 * Prezzo di uno strumento con sopra, marcate, le proprie operazioni.
 *
 * Tutti i prezzi qui dentro sono nella valuta della scheda, non in euro, e sono
 * gia' rettificati per gli split: il pallino di un acquisto cade sulla serie
 * storica anche se il prezzo davvero pagato all'epoca era un altro.
 */

export interface PricePoint {
  date: string;
  price: number;
}

export interface AvgCostPoint {
  date: string;
  /** null prima del primo acquisto: una media di niente non esiste. */
  price: number | null;
}

type TradeMarkerType = "buy" | "sell" | "redemption" | "transfer_in";

export interface TradeMarker {
  id: string;
  portfolio_id: string;
  portfolio_name: string | null;
  date: string;
  type: TradeMarkerType;
  quantity: number;
  price: number;
  /** Controvalore in valuta della scheda: decide l'area del pallino. */
  amount: number;
  lot_return_pct: number | null;
}

export interface DividendMarker {
  date: string;
  amount: number | null;
  amount_eur: number;
}

export interface SplitMarker {
  date: string;
  ratio: number;
}

export interface TradeTimingSummary {
  quantity: number;
  avg_cost: number | null;
  invested: number | null;
  market_value: number | null;
  unrealized_pct: number | null;
  period_avg_price: number | null;
  timing_edge_pct: number | null;
}

export interface TradeTiming {
  card_id: string;
  card_name: string | null;
  /** La valuta dei numeri di questa risposta: quella della scheda, o EUR. */
  currency: string;
  /** La valuta della scheda: se non e' EUR, la vista in euro ha qualcosa da dire. */
  native_currency: string;
  instrument_type: string | null;
  portfolio_id: string | null;
  last_price: number | null;
  last_date: string | null;
  prices: PricePoint[];
  avg_cost: AvgCostPoint[];
  trades: TradeMarker[];
  dividends: DividendMarker[];
  splits: SplitMarker[];
  summary: TradeTimingSummary;
  /** La prima operazione con quantità, anche fuori finestra; null se non ce ne sono. */
  first_trade_date?: string | null;
  warnings: string[];
}
