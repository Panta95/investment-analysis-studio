import type { AnalysisInstrument } from "../../lib/analysisPreset";
import { toCsv } from "../../lib/downloads";
import type {
  AnalysisInstrumentInput,
  AnalysisPortfolioInput,
  PriceCoverage,
  RollingWindowUnit,
  SeriesProviderLiteral
} from "../../types/market";
import type { ChartRow } from "../../components/charts/chartUtils";

export const PROVIDER_LABELS: Record<SeriesProviderLiteral, string> = {
  morningstar: "Morningstar",
  yahoo: "Yahoo Finance",
  borsaitaliana: "Borsa Italiana (MOT)",
  composite: "dalle sue posizioni",
};

export type ResultTab = "returns" | "risk" | "composition";
export const RESULT_TABS: { value: ResultTab; label: string }[] = [
  { value: "returns", label: "Rendimenti" },
  { value: "risk", label: "Rischio" },
  { value: "composition", label: "Composizione" },
];

export interface PeriodPreset {
  key: string;
  label: string;
  type?: "ytd" | "max";
  offset?: { years?: number; months?: number; days?: number };
}

/** I periodi del controllo segmentato; gli altri stanno sotto "Date…". */
export const PERIOD_PRESETS: PeriodPreset[] = [
  { key: "ytd", label: "Da inizio anno", type: "ytd" },
  ...[1, 3, 5, 10, 15, 20, 30].map((years) => ({
    key: `${years}y`, label: `${years} ${years === 1 ? "anno" : "anni"}`, offset: { years },
  })),
  { key: "max", label: "Massimo", type: "max" },
];
export const MAIN_PERIODS = ["1y", "3y", "5y", "max"];

interface RollingPreset { label: string; value: number; unit: RollingWindowUnit }
export const ROLLING_PRESETS: RollingPreset[] = [
  { label: "30 giorni", value: 30, unit: "day" },
  { label: "3 mesi", value: 3, unit: "month" },
  { label: "6 mesi", value: 6, unit: "month" },
  { label: "1 anno", value: 1, unit: "year" },
  { label: "3 anni", value: 3, unit: "year" },
  { label: "5 anni", value: 5, unit: "year" },
  { label: "10 anni", value: 10, unit: "year" },
];
/** Le finestre nella card dei rendimenti mobili; le altre nei Parametri. */
export const CARD_WINDOWS = ["6-month", "1-year", "3-year"];

export function rollingPresetKey(value: number, unit: RollingWindowUnit) {
  return `${value}-${unit}`;
}

export function rollingLabel(value: number, unit: RollingWindowUnit): string {
  const preset = ROLLING_PRESETS.find((item) => item.value === value && item.unit === unit);
  if (preset) return preset.label;
  const names = { day: ["giorno", "giorni"], month: ["mese", "mesi"], year: ["anno", "anni"] }[unit];
  return `${value} ${value === 1 ? names[0] : names[1]}`;
}

/** La durata di una finestra mobile in anni, come la conta il backend (365,25 giorni l'anno). */
export function rollingWindowYears(window: { value: number; unit: RollingWindowUnit }): number {
  if (window.unit === "day") return window.value / 365.25;
  if (window.unit === "month") return window.value / 12;
  return window.value;
}

/**
 * I rendimenti mobili totali resi annui: ((1 + r)^(1/anni) - 1). Sulla durata nominale
 * della finestra, la stessa per ogni punto. Sotto il -100% non c'e' un tasso: null.
 */
export function annualizeRolling(rows: Array<Record<string, number | string | null>>,
  window: { value: number; unit: RollingWindowUnit }): Array<Record<string, number | string | null>> {
  const years = rollingWindowYears(window);
  if (!(years > 0)) return rows;
  return rows.map(row => Object.fromEntries(Object.entries(row).map(([key, value]) => {
    if (key === "date" || typeof value !== "number") return [key, value];
    const growth = 1 + value / 100;
    return [key, growth > 0 ? (growth ** (1 / years) - 1) * 100 : null];
  })));
}

export function toAnalysisInputs(
  instruments: AnalysisInstrument[],
): AnalysisInstrumentInput[] {
  // La leva viaggia solo se c'è: le richieste senza leva restano identiche,
  // e con loro la firma che decide se l'analisi è da ricalcolare.
  // Una voce della scheda porta la scheda: il backend cerca la serie fra le sue
  // fonti (anche Yahoo per un ETF indicato con l'ISIN), non solo sotto provider:simbolo.
  return instruments.map((instrument) => ({
    provider: instrument.provider,
    symbol: instrument.symbol,
    ...(instrument.leverage != null && instrument.leverage !== 1
      ? { leverage: instrument.leverage }
      : {}),
    ...(instrument.cardId ? { card_id: instrument.cardId } : {}),
  }));
}

export function toPortfolioInputs(
  selectedIds: string[],
  expandedIds: string[],
): AnalysisPortfolioInput[] {
  return selectedIds.map((portfolio_id) => ({
    portfolio_id,
    include_components: expandedIds.includes(portfolio_id),
  }));
}

export function coverageText(coverage: PriceCoverage | undefined) {
  if (!coverage) return "copertura n.d.";
  if (!coverage.row_count) return "nessun prezzo in cache";
  return `${coverage.min_date ?? "n.d."} – ${coverage.max_date ?? "n.d."}`;
}

export function sessionStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    ok: "attiva",
    refreshed: "appena rinnovata",
    expired: "scaduta",
    missing: "assente",
    invalid: "non leggibile",
    incomplete: "incompleta",
  };
  return labels[status] ?? status;
}

export function metricsToCsv(metrics: Array<Record<string, number | string | null>>) {
  if (!metrics.length) return "";
  const headers = Object.keys(metrics[0]);
  return toCsv([headers, ...metrics.map((metric) => headers.map((header) => metric[header]))]);
}

// ---------------------------------------------------------------------------
// Letture delle serie calcolate dal backend

interface DrawdownEpisode {
  /** Il ribasso, in percentuale (negativo). */
  depth: number;
  peak: string;
  trough: string;
  /** Il primo giorno di nuovo al massimo; null se non c'è ancora tornata. */
  recovery: string | null;
}

/**
 * La caduta più profonda di una voce, dalla serie delle cadute dal massimo: il
 * massimo da cui parte (l'ultimo giorno a zero prima del minimo), il minimo e il
 * primo giorno di nuovo a zero dopo il minimo.
 */
export function deepestDrawdown(rows: ChartRow[], key: string): DrawdownEpisode | null {
  let lastPeak: string | null = null;
  let best: { depth: number; peak: string; trough: string; index: number } | null = null;
  const points: Array<[string, number]> = [];
  for (const row of rows) {
    const value = row[key];
    if (value == null || !Number.isFinite(Number(value))) continue;
    points.push([String(row.date), Number(value)]);
  }
  points.forEach(([day, value], index) => {
    if (value >= -1e-9) lastPeak = day;
    if (value < -1e-9 && (best == null || value < best.depth)) {
      best = { depth: value, peak: lastPeak ?? points[0][0], trough: day, index };
    }
  });
  if (best == null) return null;
  const found: { depth: number; peak: string; trough: string; index: number } = best;
  const back = points.slice(found.index + 1).find(([, value]) => value >= -1e-9);
  return { depth: found.depth, peak: found.peak, trough: found.trough, recovery: back ? back[0] : null };
}

/** Mesi fra due date, arrotondati, almeno uno. */
export function monthsBetween(from: string, to: string): number {
  const days = (Date.parse(to) - Date.parse(from)) / 86_400_000;
  return Math.max(1, Math.round(days / 30.44));
}

export interface WindowSpread {
  worst: number;
  q1: number;
  median: number;
  q3: number;
  best: number;
  /** Quota delle finestre positive, in percentuale. */
  positive: number;
  count: number;
}

function quantile(sorted: number[], q: number): number {
  const position = (sorted.length - 1) * q;
  const low = Math.floor(position);
  const high = Math.ceil(position);
  return sorted[low] + (sorted[high] - sorted[low]) * (position - low);
}

/** Come si distribuiscono i rendimenti delle finestre mobili di una voce. */
export function windowSpread(rows: ChartRow[], key: string): WindowSpread | null {
  const values = rows
    .map((row) => row[key])
    .filter((value): value is number => typeof value === "number" && Number.isFinite(value))
    .sort((a, b) => a - b);
  if (!values.length) return null;
  return {
    worst: values[0],
    q1: quantile(values, 0.25),
    median: quantile(values, 0.5),
    q3: quantile(values, 0.75),
    best: values[values.length - 1],
    positive: (values.filter((value) => value > 0).length / values.length) * 100,
    count: values.length,
  };
}

/** Il valore di una colonna e la direzione in cui è migliore. */
export type Direction = "high" | "low";

/** La chiave della voce migliore in una colonna; nessuna se c'è una sola voce. */
export function bestKey(values: Array<[string, number | null | undefined]>, direction: Direction): string | null {
  const present = values.filter((item): item is [string, number] => item[1] != null && Number.isFinite(item[1]));
  if (present.length < 2) return null;
  return present.reduce((best, item) => (direction === "high" ? item[1] > best[1] : item[1] < best[1]) ? item : best)[0];
}

/** L'ultima data con un valore per ogni voce: chi è rimasto indietro rispetto alle altre. */
export function lastDates(rows: ChartRow[], keys: string[]): Record<string, string> {
  const last: Record<string, string> = {};
  for (const row of rows) {
    for (const key of keys) {
      const value = row[key];
      if (value != null && Number.isFinite(Number(value))) last[key] = String(row.date);
    }
  }
  return last;
}
