import type { Allocation, CmaMapping, ConstructionPosition } from "../types/construction";
import { newUuid } from "./uuid";
export const newConstructionId = newUuid;
/** Impronta stabile di un valore: chiavi in ordine, e un campo nullo vale quanto un campo assente
 *  (il backend riempie i facoltativi con null, la bozza li lascia fuori). */
export function constructionFingerprint(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(constructionFingerprint).join(",")}]`;
  if (value !== null && typeof value === "object") return `{${Object.entries(value).filter(([, v]) => v !== undefined && v !== null).sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => `${JSON.stringify(k)}:${constructionFingerprint(v)}`).join(",")}}`;
  return JSON.stringify(value) ?? "null";
}
export function duplicateAllocation(allocation: Allocation): Allocation {
  return { ...structuredClone(allocation), id: newConstructionId(), name: `${allocation.name} · copia` };
}
export function latestMappings(mappings: CmaMapping[]): CmaMapping[] {
  const latest = new Map<string, CmaMapping>();
  for (const mapping of mappings) if ((latest.get(mapping.card_id)?.revision ?? 0) < mapping.revision) latest.set(mapping.card_id, mapping);
  return [...latest.values()];
}
export function implementAllocation(allocation: Allocation, mappings: CmaMapping[]): Allocation {
  const positions = new Map<string, ConstructionPosition>();
  const latest = latestMappings(mappings);
  for (const p of allocation.positions.filter(p => p.weight_pct > 0)) {
    if (!p.implementation_card_id) throw new Error("Scegli uno strumento per ogni esposizione attiva.");
    const previous = positions.get(p.implementation_card_id);
    positions.set(p.implementation_card_id, { card_id: p.implementation_card_id, weight_pct: p.weight_pct + (previous?.weight_pct ?? 0), mapping_id: latest.find(m => m.card_id === p.implementation_card_id)?.id });
  }
  return { id: newConstructionId(), name: `${allocation.name} · strumenti`, kind: "instruments", positions: [...positions.values()] };
}
