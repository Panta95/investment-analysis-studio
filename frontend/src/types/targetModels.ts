/** Bande: tolerance_pp in punti percentuali, tolerance_rel_pct in % del target; vale la piu' stretta. */
export interface TargetInstrument { card_id: string; weight_pct: number; tolerance_pp: number | null; tolerance_rel_pct?: number | null }
export interface TargetCategory {
  category_id: string; weight_pct: number; tolerance_pp: number | null; tolerance_rel_pct?: number | null;
  instruments: TargetInstrument[];
}
/** In capitale le categorie sommano a 100; in esposizione oltre, e la differenza e' la leva. */
export type TargetMeasure = "capital" | "exposure";
export interface TargetModelValues {
  name: string; description: string | null; categories: TargetCategory[];
  measure?: TargetMeasure;
  /** La quota a leva, solo in esposizione: pesi dentro la quota, che sommano a 100. */
  leveraged?: TargetInstrument[];
  /** La cifra che il target ripartisce, per leggerne i pesi in euro. */
  target_amount?: number | null;
}
export interface TargetModel extends TargetModelValues {
  id: string; revision: number; created_at: string; updated_at: string;
  linked_portfolios: { id: string; name: string }[]; instrument_names: Record<string, string>;
}
export interface ComparisonRow {
  id: string; kind: "category" | "instrument"; label: string; parent_id: string | null; category_id: string | null;
  market_value: number | null; portfolio_pct: number | null; actual_pct: number | null; denominator: string;
  target_pct: number | null; target_portfolio_pct: number | null; tolerance_pp: number | null;
  tolerance_rel_pct?: number | null; band_pp?: number | null; band_source?: "absolute" | "relative" | null;
  lower_pct: number | null; upper_pct: number | null; drift_pp: number | null; delta_value: number | null;
  free_pct: number | null; partial: boolean; warning: string | null;
  /** La riga e' la liquidita' del conto, non uno strumento. */
  is_cash?: boolean;
  /** La riga e' un gruppo di strumenti equivalenti, e questi sono i suoi membri. */
  is_group?: boolean; members?: string[];
  status: "below" | "within" | "above" | "no_band" | "no_target" | "unavailable" | "mismatch";
}
export interface TargetComparison {
  portfolio_id: string; model_id: string | null; model_name: string | null;
  model_kind: "categories" | "instruments" | null; model_revision: number | null;
  total_market_value: number; complete: boolean; rows: ComparisonRow[]; warnings: string[];
  /** Saldo in euro del conto collegato, e se conta nei pesi. */
  cash_value?: number | null; cash_included?: boolean;
  measure?: TargetMeasure;
  /** Solo in esposizione, in % del portafoglio: esposizione 150 e finanziamento 50 sono la leva 1,5x. */
  financing_pct?: number | null; target_financing_pct?: number | null;
  exposure_pct?: number | null; target_exposure_pct?: number | null;
}

/** La riga della quota a leva nel confronto: capitale degli strumenti a leva. */
export const LEVERAGED_ID = "leveraged";
/** Il tetto dell'esposizione totale di un target in esposizione. */
export const MAX_EXPOSURE_PCT = 300;

/** La liquidita' del conto come voce di un target: sta solo nella categoria Liquidita'. */
export const CASH_ID = "liquidita";
export const CASH_CATEGORY = "cash";
/** I titoli di stato come voce generica: quali comprare lo decide il mercato. Stanno
 *  solo nell'Obbligazionario, e li riempiono le governative possedute non elencate. */
export const GOVT_ID = "titoli-di-stato";
export const GOVT_CATEGORY = "bonds";
/** Le voci di un target che non sono schede del catalogo. */
export const PLACEHOLDER_IDS: ReadonlySet<string> = new Set([CASH_ID, GOVT_ID]);

/** Un obiettivo dalle posizioni di oggi di un portafoglio reale, non salvato. */
export interface TargetProposal {
  portfolio_id: string; portfolio_name: string; market_value: number;
  categories: TargetCategory[]; instrument_names: Record<string, string>;
  excluded: { label: string; reason: "unvalued" | "unclassified" }[];
}
