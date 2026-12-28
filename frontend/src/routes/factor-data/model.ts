import type { FactorDataOverview, FactorSeries, FactorSeriesUse, SeriesKind, SeriesUnit } from "../../types/factors";

/** Le fonti pubbliche che l'app sa scaricare; il cambio USD/EUR viene dai cambi dell'app. */
export interface PublicSource {
  id: "ecb_estr" | "french_developed" | "french_momentum" | "fx_usd";
  name: string;
  contents: string;
  frequency: string;
  /** Nel menu di "Aggiorna tutte le fonti". */
  menuLabel: string;
  menuHint: string;
  daily: boolean;
}

export const SOURCES: PublicSource[] = [
  { id: "ecb_estr", name: "BCE · €STR composto", contents: "Riferimento monetario in euro, dal 2019", frequency: "giornaliera · EUR", menuLabel: "€STR composto", menuHint: "BCE · giornaliera", daily: true },
  { id: "french_developed", name: "Kenneth French · cinque fattori", contents: "Mercato, dimensione, valore, redditività, investimento e RF USA", frequency: "mensile · USD", menuLabel: "Cinque fattori French", menuHint: "mensile · USD", daily: false },
  { id: "french_momentum", name: "Kenneth French · momentum", contents: "Vincenti meno perdenti (WML)", frequency: "mensile · USD", menuLabel: "Momentum French", menuHint: "mensile · USD", daily: false },
  { id: "fx_usd", name: "Cambio USD/EUR", contents: "Per le analisi in USD e i fattori French", frequency: "giornaliera", menuLabel: "Cambio USD/EUR", menuHint: "per le analisi in USD", daily: true },
];

interface SourceState {
  /** L'ultimo dato salvato. */
  end: string | null;
  /** Quando i dati sono cambiati l'ultima volta (la revisione più recente o il download dei cambi). */
  updated: string | null;
}

export function sourceState(source: PublicSource, series: FactorSeries[], overview: FactorDataOverview | null): SourceState {
  if (source.id === "fx_usd") return { end: overview?.usd_eur.last_date ?? null, updated: overview?.usd_eur.updated_at ?? null };
  const revisions = series.filter((item) => item.provider === source.id).map((item) => item.current_revision).filter((r) => r != null);
  const max = (values: string[]) => values.length ? values.reduce((a, b) => (a > b ? a : b)) : null;
  return { end: max(revisions.map((r) => r.end_date)), updated: max(revisions.map((r) => r.created_at)) };
}

/** Dati vecchi: più di 10 giorni per una fonte giornaliera, più di 100 per una mensile (French esce con un paio di mesi di ritardo). */
export function isStale(end: string | null, daily: boolean, today = new Date()): boolean {
  if (!end) return false;
  const days = (today.getTime() - new Date(`${end}T00:00:00`).getTime()) / 86_400_000;
  return days > (daily ? 10 : 100);
}

export type SeriesFilter = "all" | "monetary" | "factors" | "imported";

const MONETARY: SeriesKind[] = ["risk_free_index", "risk_free_return"];

export function matchesFilter(series: FactorSeries, filter: SeriesFilter): boolean {
  if (filter === "monetary") return MONETARY.includes(series.metadata.kind);
  if (filter === "factors") return series.provider === "french_developed" || series.provider === "french_momentum";
  if (filter === "imported") return series.provider === "csv";
  return true;
}

export const GROUPS = ["Riferimento monetario · BCE", "Fattori French · mercati sviluppati", "Importate da CSV"] as const;

export function groupOf(series: FactorSeries): (typeof GROUPS)[number] {
  if (series.provider === "ecb_estr") return GROUPS[0];
  if (series.provider === "csv") return GROUPS[2];
  return GROUPS[1];
}

/** Ticker e nome breve delle serie French ("French Developed · SMB · Dimensione" → "SMB · dimensione"). */
export function shortName(series: FactorSeries): string {
  const parts = series.metadata.name.split(" · ");
  if (series.provider !== "csv" && series.provider !== "ecb_estr" && parts.length === 3) return `${parts[1]} · ${parts[2].charAt(0).toLowerCase()}${parts[2].slice(1)}`;
  return series.metadata.name;
}

/** Le serie French nell'ordine del modello (mercato, poi gli stili, il momentum e RF); le importate per nome. */
const FRENCH_ORDER = ["mkt-rf", "smb", "hml", "rmw", "cma", "wml", "rf"].map((key) => `french-developed-${key}`);
export function seriesOrder(a: FactorSeries, b: FactorSeries): number {
  const rank = (item: FactorSeries) => { const index = FRENCH_ORDER.indexOf(item.id); return index < 0 ? FRENCH_ORDER.length : index; };
  return rank(a) - rank(b) || a.metadata.name.localeCompare(b.metadata.name, "it");
}

/** La scala comune della barra del periodo: dal 1990 all'anno prossimo. */
export const SCALE_START = 1990;
export function scaleEnd(today = new Date()): number { return today.getFullYear() + 1; }

function yearFraction(iso: string): number {
  const day = new Date(`${iso}T00:00:00`);
  return day.getFullYear() + (day.getMonth() + (day.getDate() - 1) / 31) / 12;
}

export function coverage(start: string, end: string, last = scaleEnd()): { left: number; width: number } {
  const span = last - SCALE_START;
  const from = Math.max(SCALE_START, yearFraction(start));
  const to = Math.min(last, Math.max(from, yearFraction(end)));
  return { left: (from - SCALE_START) / span * 100, width: Math.max(0.6, (to - from) / span * 100) };
}

export function scaleTicks(last = scaleEnd()): number[] {
  const ticks = [];
  for (let year = SCALE_START; year < last; year += 10) ticks.push(year);
  return ticks;
}

/** Come sono scritti i valori nel file e come si conservano. */
export function unitText(series: FactorSeries): string {
  const unit = series.metadata.unit;
  if (unit === "percent") return "% nel file, salvato in decimali";
  if (unit === "decimal") return "decimali";
  if (unit === "basis_points") return "punti base";
  return "punti indice";
}

/** L'avviso sull'unità: i punti base sono la causa d'errore più comune negli shock. */
export function unitWarning(series: FactorSeries): string | null {
  return series.metadata.unit === "basis_points" ? "punti base: negli shock si scrive +100, non +1 %" : null;
}

export function usesBySeries(overview: FactorDataOverview | null): Map<string, FactorSeriesUse[]> {
  const result = new Map<string, FactorSeriesUse[]>();
  for (const use of overview?.uses ?? []) result.set(use.series_id, [...(result.get(use.series_id) ?? []), use]);
  return result;
}

/** "—", "Core ETF", "Core ETF e PAC", "3 configurazioni"; più quelle degli altri utenti. */
export function usageText(uses: FactorSeriesUse[], others = 0): string {
  const names = uses.map((use) => use.name);
  const own = !names.length ? "" : names.length === 1 ? names[0] : names.length === 2 ? `${names[0]} e ${names[1]}` : `${names.length} configurazioni`;
  const foreign = others ? `${others} di altri utenti` : "";
  return [own, foreign].filter(Boolean).join(" · ") || "—";
}

/** Le configurazioni (proprie) che leggono una revisione: fissate su di essa o, per la corrente, che seguono la corrente. */
export function usesOfRevision(uses: FactorSeriesUse[], revisionId: string, currentId: string | null): { name: string; fixed: boolean }[] {
  return uses
    .filter((use) => use.revision_id === revisionId || (use.revision_id == null && revisionId === currentId))
    .map((use) => ({ name: use.name, fixed: use.revision_id != null }));
}

const READ = new Intl.NumberFormat("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 4, useGrouping: "always" });
const POINTS = new Intl.NumberFormat("it-IT", { maximumFractionDigits: 4, useGrouping: "always" });

/** Un valore salvato, scritto come lo legge l'analisi. */
export function readValue(value: number | null, stored: SeriesUnit): string {
  if (value == null) return "mancante";
  if (stored === "decimal") return `${READ.format(value * 100)}%`;
  if (stored === "basis_points") return `${POINTS.format(value)} pb`;
  return POINTS.format(value);
}

/** La frase sotto l'anteprima: che cosa vuol dire un numero di questa serie. */
export function unitSentence(kind: SeriesKind, unit: SeriesUnit): string {
  if (unit === "basis_points") return "Nelle analisi usa le variazioni, in punti base: +100 vuol dire un punto percentuale in più, non +100 %.";
  if (unit === "percent") return "I valori sono percentuali: 1,5 nel file vuol dire 1,5 % e si conserva come 0,015.";
  if (unit === "decimal") return "I valori sono già decimali: 0,015 vuol dire 1,5 %. Se nel file c'è 1,5 per dire 1,5 %, scegli Percentuale.";
  if (kind === "risk_free_index") return "Sono livelli di un indice monetario: l'analisi ne usa il rapporto fra due date, non i livelli.";
  return "Sono livelli di un indice o di un prezzo: l'analisi ne usa le variazioni fra due date, non i livelli.";
}

/** Separatore delle colonne e dei decimali riconosciuti dalle prime righe del file. */
export function detectFormat(text: string): { delimiter: "," | ";"; decimal: "." | "," } {
  const lines = text.replace(/^﻿/, "").split(/\r?\n/).filter((line) => line.trim()).slice(0, 20);
  const delimiter = (lines[0] ?? "").includes(";") ? ";" : ",";
  const decimal = delimiter === ";" && lines.slice(1).some((line) => /\d,\d/.test(line.split(";")[1] ?? "")) ? "," : ".";
  return { delimiter, decimal };
}

/** Al massimo `limit` punti per il grafico: uno ogni k, sempre con l'ultimo. */
export function thin<T>(points: T[], limit = 1500): T[] {
  if (points.length <= limit) return points;
  const step = Math.ceil(points.length / limit);
  const result = points.filter((_, index) => index % step === 0);
  if (result[result.length - 1] !== points[points.length - 1]) result.push(points[points.length - 1]);
  return result;
}
