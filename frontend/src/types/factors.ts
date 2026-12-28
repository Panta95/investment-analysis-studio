export type SeriesKind = "total_return_index" | "price_index" | "etf_proxy" | "long_short" | "excess_return" | "risk_free_index" | "risk_free_return" | "macro_change";
export type SeriesUnit = "index_points" | "decimal" | "percent" | "basis_points";
export type SeriesProvider = "csv" | "ecb_estr" | "french_developed" | "french_momentum";
export interface FactorMetadata {
  name: string;
  kind: SeriesKind;
  frequency: "daily" | "weekly" | "monthly";
  unit: SeriesUnit;
  currency: string;
  quotation_currency: string | null;
  hedging: "unhedged" | "hedged" | "not_applicable" | "unknown";
  hedge_currency: string | null;
  source: string;
  source_url: string | null;
  notes: string;
}
export interface FactorRevision {
  id: string;
  version: number;
  created_at: string;
  source_checksum: string;
  content_checksum: string;
  observations: number;
  missing: number;
  start_date: string;
  end_date: string;
}
export interface FactorSeries {
  id: string;
  provider: SeriesProvider;
  metadata: FactorMetadata;
  stored_unit: SeriesUnit;
  current_revision: FactorRevision | null;
}
export interface FactorObservation { date: string; value: number | null }
export interface FactorSeriesDetail extends FactorSeries {
  revisions: FactorRevision[];
  observations: FactorObservation[];
}
export interface FactorImportRequest {
  metadata: FactorMetadata;
  csv_text: string;
  delimiter: "," | ";";
  decimal_separator: "." | ",";
  series_id?: string | null;
  expected_revision?: string | null;
  preview_digest?: string | null;
}
export interface FactorImportPreview {
  digest: string;
  metadata: FactorMetadata;
  stored_unit: SeriesUnit;
  observations: number;
  missing: number;
  start_date: string;
  end_date: string;
  sample: FactorObservation[];
  /** Il valore com'è scritto nel file, riga per riga di `sample`. */
  sample_source: (string | null)[];
  warnings: string[];
}
export interface RegressionRiskFree {
  series_id: string;
  metadata: FactorMetadata;
  revision: FactorRevision;
}
/** Una configurazione fattoriale che legge la serie; `revision_id` nullo = segue la corrente. */
export interface FactorSeriesUse {
  series_id: string;
  configuration_id: string;
  name: string;
  revision_id: string | null;
}
export interface FactorDataOverview {
  uses: FactorSeriesUse[];
  /** Configurazioni di altri utenti, per serie. */
  other_uses: Record<string, number>;
  usd_eur: { currency: string; first_date: string | null; last_date: string | null; updated_at: string | null };
}
