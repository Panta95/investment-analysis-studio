import type { ExposureItem } from "../components/ExposureList";
import { readAmount } from "./portfolioStates";
import type { ModelCategory, ModelSort } from "../types/portfolio";

export interface ModelPositionDraft {
  card_id: string; card_name: string; isin: string; canonical_symbol: string;
  has_snapshot: boolean; shares: string; weight_pct: string; enabled: boolean;
  category_id: string | null; relative_weight_pct: string; sort_order: number;
  /** Peso nella categoria (relativo) o sul portafoglio intero (assoluto). */
  weight_basis: WeightBasis; absolute_weight_pct: string;
}
export type WeightBasis = "relative" | "absolute";
export interface ModelCategoryDraft extends Omit<ModelCategory, "weight_pct"> { weight_pct: string }
export const previewNumber = (value: string) => {
  const n = Number(value.trim().replace(",", "."));
  return Number.isFinite(n) && n >= 0 ? n : 0;
};
export function readModelNumber(value: string, label: string, percent = true): number | null {
  if (!value.trim()) return null;
  const n = Number(value.trim().replace(",", "."));
  if (!/^\d+(?:[.,]\d+)?$/.test(value.trim()) || !Number.isFinite(n) || n < 0 || (percent && n > 100)) {
    throw new Error(`${label}: inserisci ${percent ? "una percentuale tra 0 e 100" : "un numero positivo"}.`);
  }
  return n;
}
/** La cifra target di un modello, in euro: vuota = non impostata. */
export function readTargetAmount(value: string): number | null {
  if (!value.trim()) return null;
  const amount = readAmount(value, "Cifra target");
  if (!(amount > 0)) throw new Error("Cifra target: inserisci un importo positivo.");
  return amount;
}
/** Il controvalore di una quota della cifra target; null senza cifra. */
export const amountShare = (amount: number | null, pct: number) => amount == null ? null : amount * pct / 100;
/**
 * I pesi di un modello per categorie. A ogni livello si riportano a 100; un peso
 * assoluto (quota del portafoglio) diventa prima relativo alla sua categoria,
 * dividendo per il peso effettivo di questa. Una categoria spenta pesa zero con tutto
 * cio' che contiene. Stessa regola di model_allocation.py.
 */
export function resolveModelAllocation(categories: ModelCategoryDraft[], positions: ModelPositionDraft[]) {
  const weights: Record<string, number> = Object.fromEntries(positions.map(p => [p.card_id, 0]));
  const relativeWeights = { ...weights };
  /** Il peso nella categoria prima della normalizzazione (gli assoluti gia' convertiti). */
  const memberInputs = { ...weights };
  const categoryWeights: Record<string, number> = {};
  const memberInputTotals: Record<string, number> = {};
  const issues: string[] = [];
  const memberWeight = (p: ModelPositionDraft, categoryWeight: number) => p.weight_basis === "absolute"
    ? (categoryWeight ? previewNumber(p.absolute_weight_pct) / categoryWeight * 100 : 0)
    : previewNumber(p.relative_weight_pct);
  function visit(all: ModelCategoryDraft[], parentWeight: number) {
    const nodes = all.filter(c => c.enabled !== false);
    for (const off of all.filter(c => c.enabled === false)) categoryWeights[off.id] = 0;
    const total = nodes.reduce((sum, c) => sum + previewNumber(c.weight_pct), 0);
    for (const node of nodes) {
      const weight = total ? parentWeight * previewNumber(node.weight_pct) / total : 0;
      categoryWeights[node.id] = weight;
      const children = categories.filter(c => c.parent_id === node.id);
      if (children.length) {
        if (weight > 0 && !children.some(c => previewNumber(c.weight_pct) > 0)) issues.push(`${node.name}: inserisci pesi positivi nelle sottocategorie.`);
        visit(children, weight);
      } else {
        const members = positions.filter(p => p.category_id === node.id && p.enabled);
        if (!weight && members.some(p => p.weight_basis === "absolute" && previewNumber(p.absolute_weight_pct) > 0))
          issues.push(`${node.name}: un peso assoluto richiede una categoria con peso positivo.`);
        for (const p of members) memberInputs[p.card_id] = memberWeight(p, weight);
        const subtotal = members.reduce((sum, p) => sum + memberInputs[p.card_id], 0);
        memberInputTotals[node.id] = subtotal;
        if (weight > 0 && subtotal <= 0) issues.push(`${node.name}: aggiungi almeno uno strumento o indice attivo con peso positivo.`);
        for (const p of members) {
          relativeWeights[p.card_id] = subtotal ? memberInputs[p.card_id] / subtotal * 100 : 0;
          weights[p.card_id] = weight * relativeWeights[p.card_id] / 100;
        }
      }
    }
  }
  const roots = categories.filter(c => c.parent_id === null);
  const categoryInputTotal = roots.filter(c => c.enabled !== false).reduce((sum, c) => sum + previewNumber(c.weight_pct), 0);
  if (!(categoryInputTotal > 0)) issues.push("Inserisci almeno una categoria con peso positivo.");
  visit(roots, 100);
  return { weights, relativeWeights, memberInputs, categoryWeights, categoryInputTotal, memberInputTotals, issues, complete: !issues.length };
}
export function ordered<T extends { sort_order: number }>(items: T[], sort: ModelSort, weight: (item: T) => number | null): T[] {
  return [...items].sort((a, b) => {
    if (sort === "weight") {
      const aw = weight(a), bw = weight(b);
      if (aw === null && bw !== null) return 1;
      if (bw === null && aw !== null) return -1;
      const delta = (bw ?? 0) - (aw ?? 0);
      if (delta) return delta;
    }
    return a.sort_order - b.sort_order;
  });
}
export function reorderItems<T extends { sort_order: number }>(items: T[], from: number, to: number): T[] {
  const result = [...items].sort((a, b) => a.sort_order - b.sort_order);
  const [moved] = result.splice(from, 1);
  result.splice(to, 0, moved);
  return result.map((item, index) => ({ ...item, sort_order: index }));
}

export interface CategoryDonut { id: string; name: string; weight: number; items: ExposureItem[] }
/** Le ciambelle di una composizione: categorie, strumenti e l'interno di ogni categoria. */
export interface CompositionDonuts { categories: ExposureItem[]; instruments: ExposureItem[]; groups: CategoryDonut[] }
