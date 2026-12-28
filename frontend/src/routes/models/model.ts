import { formatNumber, plural } from "../../lib/format";
import type { ModelOverviewItem, PortfolioRebalancing } from "../../types/portfolio";
import type { TargetModel } from "../../types/targetModels";

/** Le categorie dell'app, nell'ordine del catalogo, con il colore che le
 *  distingue in tutta la sezione (barre dei pesi, legende, alberi). */
const CATEGORY_COLORS: Record<string, string> = {
  equity: "var(--chart-1)",
  bonds: "var(--chart-3)",
  balanced: "var(--chart-4)",
  certificates: "var(--chart-2)",
  diversifiers: "var(--chart-5)",
  commodities: "var(--chart-7)",
  tactical: "var(--chart-8)",
  cash: "var(--chart-cash)",
  unclassified: "var(--chart-uncovered)",
};

const CATEGORY_LABELS: Record<string, string> = {
  equity: "Azionario",
  bonds: "Obbligazionario",
  balanced: "Bilanciati",
  certificates: "Certificati",
  diversifiers: "Diversificatori",
  commodities: "Materie prime",
  tactical: "Tattico",
  cash: "Liquidità",
  unclassified: "Da classificare",
};

export const categoryColor = (id: string) => CATEGORY_COLORS[id] ?? "var(--chart-uncovered)";
export const categoryLabel = (id: string) => CATEGORY_LABELS[id] ?? id;

/** Il ribilanciamento in minuscolo, come si legge in una frase o in una colonna. */
export const REBALANCING_SHORT: Record<PortfolioRebalancing, string> = {
  none: "nessuno",
  daily: "giornaliero",
  monthly: "mensile",
  quarterly: "trimestrale",
  yearly: "annuale",
};

export function kindLabel(model: { kind: string }): string {
  return model.kind === "benchmark" ? "Benchmark" : "Portafoglio modello";
}

/** Come è costruito un modello: "per strumenti, a percentuali", "per categorie". */
export function constructionLabel(model: { kind: string; construction_mode?: string; allocation_mode: string }): string {
  if (model.construction_mode === "categories") return "per categorie";
  const weights = model.allocation_mode === "weight" ? "a percentuali" : "a quote";
  return model.kind === "benchmark" ? weights : `per strumenti, ${weights}`;
}

/** Il ribilanciamento conta solo a pesi: a quote il modello resta com'è. */
export function rebalancingLabel(model: Pick<ModelOverviewItem, "construction_mode" | "allocation_mode" | "rebalancing">): string {
  if (model.construction_mode !== "categories" && model.allocation_mode === "shares") return "nessuno";
  return REBALANCING_SHORT[model.rebalancing] ?? model.rebalancing;
}

/** Le abbreviazioni della riga sotto la barra: "azi. 60 · obb. 30 · mat. 10". */
export function categoryAbbreviations(model: ModelOverviewItem): string {
  return model.categories
    .map((category) => `${category.id === "unclassified" ? "senza categoria" : `${category.label.slice(0, 3).toLowerCase()}.`} ${formatNumber(category.weight_pct, 0)}`)
    .join(" · ");
}

/** Dove è usato un modello, in una riga: "2 analisi · Laboratorio CMA · benchmark di PAC". */
export function usageText(model: ModelOverviewItem): string {
  const { usage } = model;
  const parts: string[] = [];
  if (usage.analyses.length) parts.push(plural(usage.analyses.length, "analisi", "analisi"));
  if (usage.projects.length) parts.push("Laboratorio CMA");
  if (usage.benchmark_of.length) parts.push(`benchmark di ${usage.benchmark_of.map((item) => item.name).join(", ")}`);
  if (usage.target_of.length) parts.push(`obiettivo di ${usage.target_of.map((item) => item.name).join(", ")}`);
  return parts.join(" · ");
}

/** Le categorie di un obiettivo con il peso, nell'ordine in cui le ha scritte. */
export function targetParts(target: TargetModel) {
  return target.categories
    .filter((category) => category.weight_pct > 0)
    .map((category) => ({
      key: category.category_id,
      label: categoryLabel(category.category_id),
      value: category.weight_pct,
      color: categoryColor(category.category_id),
    }));
}

const signed = (value: number) => `±${formatNumber(value, value % 1 ? 1 : 0)}`;

/** La misura e le bande di un obiettivo, in una riga: "sul capitale · bande da ±2 a ±5 punti". */
export function targetMeta(target: TargetModel): string {
  const total = target.categories.reduce((sum, category) => sum + category.weight_pct, 0);
  const measure = target.measure === "exposure"
    ? `sull'esposizione: ${formatNumber(total, 0)} %, leva ${(total / 100).toLocaleString("it-IT", { maximumFractionDigits: 2 })}×`
    : "sul capitale";
  const bands = target.categories.flatMap((category) => [category, ...category.instruments]);
  const absolute = bands.map((item) => item.tolerance_pp).filter((value): value is number => value != null && value > 0);
  const relative = bands.map((item) => item.tolerance_rel_pct).filter((value): value is number => value != null && value > 0);
  const parts: string[] = [];
  if (absolute.length) {
    const low = Math.min(...absolute), high = Math.max(...absolute);
    parts.push(low === high ? `bande ${signed(low)} punti` : `bande da ${signed(low)} a ${signed(high)} punti`);
  }
  if (relative.length) {
    const low = Math.min(...relative), high = Math.max(...relative);
    parts.push(`${absolute.length ? "o " : "bande "}${low === high ? signed(low) : `da ${signed(low)} a ${signed(high)}`} % del peso`);
  }
  return [measure, parts.length ? parts.join(" ") : "senza bande"].join(" · ");
}
