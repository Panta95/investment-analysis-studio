import type { InstrumentCardSummary } from "../../types/instrument";
import type {
  Allocation, CmaAsset, CmaEdition, CmaMapping, ConstructionConfig, ConstructionPosition, ConstructionRun, ConstructionRunSummary
} from "../../types/construction";
import { constructionFingerprint, latestMappings } from "../../lib/construction";
import { formatNumber } from "../../lib/format";

export type LabTab = "allocations" | "scenarios" | "results" | "assumptions";

export const LAB_TABS: { value: LabTab; label: string }[] = [
  { value: "allocations", label: "Allocazioni" },
  { value: "scenarios", label: "Scenari" },
  { value: "results", label: "Risultati" },
  { value: "assumptions", label: "Ipotesi CMA" },
];

export const MAX_ALLOCATIONS = 4;
export const MAX_SCENARIOS = 5;

export const REBALANCING_LABELS: Record<ConstructionConfig["rebalancing"], string> = {
  yearly: "Annuale",
  monthly: "Mensile",
  none: "Assente",
};

const RUN_STATUS: Record<ConstructionRunSummary["status"], string> = {
  running: "Simulazione in corso",
  completed: "Completata",
  cancelled: "Annullata",
  interrupted: "Interrotta",
  failed: "Non riuscita",
};

/** Le classi che si possono mettere in un'allocazione: non l'inflazione, non le escluse. */
export const investable = (edition: CmaEdition | undefined): CmaAsset[] =>
  edition?.assets.filter((asset) => !["excluded", "inflation"].includes(asset.group)) ?? [];

/** Strumenti associabili alle CMA: fondi, ETF e certificati, non archiviati. */
export const mappableCards = (cards: InstrumentCardSummary[]) =>
  cards.filter((card) => ["etf", "fund", "certificate"].includes(card.instrument_type));

/** Il confronto fra bozza e calcolo ignora i campi vuoti: null e assente dicono la stessa cosa. */
export function sameConfiguration(a: ConstructionConfig | undefined, b: ConstructionConfig | undefined): boolean {
  if (!a || !b) return false;
  return constructionFingerprint(a) === constructionFingerprint(b);
}

/** "02/11 17:42": data e ora brevi di un calcolo. */
export function shortStamp(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "n.d.";
  return `${date.toLocaleDateString("it-IT", { day: "2-digit", month: "2-digit" })} ${date.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" })}`;
}

/** "12,9 %": percentuale con i decimali fissi, per le colonne di cifre. */
export const percentText = (value: number, decimals = 1) => `${formatNumber(value, decimals)} %`;

/** Una posizione parla di una classe o di uno strumento: il suo nome per le etichette. */
export function positionName(position: ConstructionPosition, edition: CmaEdition | undefined, cards: Map<string, InstrumentCardSummary>): string {
  if (position.asset_id) return edition?.assets.find((asset) => asset.id === position.asset_id)?.name ?? position.asset_id;
  const card = position.card_id ? cards.get(position.card_id) : undefined;
  return card?.name ?? position.card_id ?? "Posizione";
}

export const allocationKindLabel = (allocation: Allocation) =>
  allocation.source_snapshot ? "Da un modello" : allocation.kind === "assets" ? "Per classi di attivo" : "Per strumenti";

export type CostSource = "project" | "mapping" | "instrument_ter" | "not_considered";

/** Il costo che il calcolo userà per una posizione, con la sua origine (come `_prepare` nel backend). */
export function positionCost(position: ConstructionPosition, kind: Allocation["kind"], mappings: CmaMapping[], cards: Map<string, InstrumentCardSummary>): { cost: number | null; source: CostSource } {
  if (position.annual_cost_pct != null) return { cost: position.annual_cost_pct, source: "project" };
  if (kind === "assets") return { cost: null, source: "not_considered" };
  const mapping = mappings.find((item) => item.id === position.mapping_id);
  if (mapping?.annual_cost_pct != null) return { cost: mapping.annual_cost_pct, source: "mapping" };
  const ter = position.card_id ? cards.get(position.card_id)?.expense_ratio : null;
  if (ter != null) return { cost: ter * 100, source: "instrument_ter" };
  return { cost: null, source: "not_considered" };
}

export const COST_SOURCE_LABELS: Record<CostSource, string> = {
  project: "scelto per l'allocazione",
  mapping: "dall'associazione",
  instrument_ter: "dal TER della scheda",
  not_considered: "non considerato",
};

/** Costo annuo medio dell'allocazione ai pesi inseriti e la frase sulla sua origine. */
export function allocationCost(allocation: Allocation, mappings: CmaMapping[], cards: Map<string, InstrumentCardSummary>): { cost: number; origin: string } {
  const active = allocation.positions.filter((position) => position.weight_pct > 0);
  const total = active.reduce((sum, position) => sum + position.weight_pct, 0);
  const rows = active.map((position) => ({ weight: position.weight_pct, ...positionCost(position, allocation.kind, mappings, cards) }));
  const cost = total > 0 ? rows.reduce((sum, row) => sum + row.weight * (row.cost ?? 0), 0) / total : 0;
  const sources = [...new Set(rows.map((row) => row.source))];
  let origin: string;
  if (!sources.length) origin = "nessuna voce con peso";
  else if (sources.length === 1) origin = sources[0] === "instrument_ter" ? "dal TER delle schede" : sources[0] === "mapping" ? "dalle associazioni" : COST_SOURCE_LABELS[sources[0]];
  else if (sources.includes("not_considered")) origin = "in parte non considerato";
  else origin = "da più origini";
  return { cost, origin };
}

export const allocationTotal = (allocation: Allocation) =>
  allocation.positions.reduce((sum, position) => sum + position.weight_pct, 0);

export const isComplete = (allocation: Allocation) => Math.abs(allocationTotal(allocation) - 100) < 1e-6;

/** Ciò che impedisce il calcolo, prima ancora di chiederlo al server. */
export function configurationIssues(config: ConstructionConfig): string[] {
  const issues: string[] = [];
  for (const allocation of config.allocations) {
    if (!allocation.positions.some((position) => position.weight_pct > 0)) issues.push(`${allocation.name}: nessuna voce con peso.`);
    else if (!isComplete(allocation)) issues.push(`${allocation.name}: i pesi sommano a ${formatNumber(allocationTotal(allocation), 1)} %, non a 100.`);
    if (allocation.kind === "instruments" && allocation.positions.some((position) => position.weight_pct > 0 && !position.mapping_id))
      issues.push(`${allocation.name}: uno strumento non è associato alle classi CMA.`);
  }
  return issues;
}

/** Le classi CMA che il progetto usa: direttamente o tramite le associazioni degli strumenti. */
export function usedAssetIds(config: ConstructionConfig | undefined, mappings: CmaMapping[]): Set<string> {
  const used = new Set<string>();
  for (const allocation of config?.allocations ?? []) for (const position of allocation.positions) {
    if (position.asset_id) used.add(position.asset_id);
    const mapping = mappings.find((item) => item.id === position.mapping_id);
    mapping?.exposures.forEach((exposure) => used.add(exposure.asset_id));
  }
  return used;
}

/** Dopo aver salvato un'associazione, tutte le posizioni di quello strumento la usano. */
export function withMapping(config: ConstructionConfig, mapping: CmaMapping): ConstructionConfig {
  return {
    ...config,
    allocations: config.allocations.map((allocation) => allocation.kind !== "instruments" ? allocation : {
      ...allocation,
      positions: allocation.positions.map((position) => position.card_id === mapping.card_id ? { ...position, mapping_id: mapping.id } : position),
    }),
  };
}

export const latestMappingFor = (mappings: CmaMapping[], cardId: string | null | undefined) =>
  latestMappings(mappings).find((mapping) => mapping.card_id === cardId);

/** L'ultimo calcolo concluso del progetto e l'ultimo in assoluto (anche in corso o non riuscito). */
export function projectRuns(runs: ConstructionRunSummary[], projectId: string | undefined) {
  const own = projectId ? runs.filter((run) => run.project_id === projectId) : [];
  return { latest: own[0], completed: own.find((run) => run.status === "completed"), all: own };
}

/** Il valore di un percentile in euro di oggi, con l'inflazione costante dello scenario. */
export const deflate = (value: number, month: number, inflationPct: number, real: boolean) =>
  real ? value / (1 + inflationPct / 100) ** (month / 12) : value;

export type RunState =
  | { kind: "none" }
  | { kind: "running"; progress: number }
  | { kind: "failed"; label: string }
  | { kind: "fresh"; at: string }
  | { kind: "stale"; at: string };

/** Lo stato dei risultati per la testata: del gg/mm hh:mm, da aggiornare, in corso. */
export function runState(latest: ConstructionRun | ConstructionRunSummary | undefined, shown: ConstructionRun | undefined, config: ConstructionConfig | undefined): RunState {
  if (latest?.status === "running") return { kind: "running", progress: latest.progress };
  if (latest && latest.status !== "completed" && (!shown || latest.created_at > shown.created_at)) return { kind: "failed", label: RUN_STATUS[latest.status] };
  if (!shown) return { kind: "none" };
  return sameConfiguration(shown.snapshot.configuration, config) ? { kind: "fresh", at: shown.created_at } : { kind: "stale", at: shown.created_at };
}
