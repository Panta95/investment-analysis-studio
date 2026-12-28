export interface PriceValidationDetails {
  price_basis?: string | null;
  rows_received?: number;
  rows_usable?: number;
  rows_invalid?: number;
  rows_skipped?: number;
  rows_duplicate?: number;
  rows_excluded?: number;
  issue_count?: number;
  issues?: { code: string; severity?: "warning" | "error"; field: string; date?: string | null; provider?: string | null; symbol?: string | null }[];
  warnings?: string[];
}
