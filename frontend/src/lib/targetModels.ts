import { MAX_EXPOSURE_PCT, type TargetCategory, type TargetInstrument, type TargetMeasure, type TargetModelValues } from "../types/targetModels";
export interface InstrumentDraft { card_id: string; weight: string; band: string; relBand?: string }
export interface CategoryDraft { category_id: string; weight: string; band: string; relBand?: string; instruments: InstrumentDraft[] }
export const emptyCategory = (id: string): CategoryDraft => ({ category_id: id, weight: "0", band: "", relBand: "", instruments: [] });
/** Un numero come lo si scrive a mano, con la virgola. */
const text = (value: number | null | undefined) => value == null ? "" : String(value).replace(".", ",");
export function categoryDraft(node: TargetCategory): CategoryDraft {
  return { category_id: node.category_id, weight: text(node.weight_pct), band: text(node.tolerance_pp), relBand: text(node.tolerance_rel_pct),
    instruments: node.instruments.map(i => ({ card_id: i.card_id, weight: text(i.weight_pct), band: text(i.tolerance_pp), relBand: text(i.tolerance_rel_pct) })) };
}
export function readPercent(value: string, label: string): number {
  if (!/^\d+(?:[.,]\d+)?$/.test(value.trim())) throw new Error(`${label}: inserisci una percentuale tra 0 e 100.`);
  const parsed = Number(value.replace(",", "."));
  if (!Number.isFinite(parsed) || parsed < 0 || parsed > 100) throw new Error(`${label}: usa un valore tra 0 e 100.`);
  return parsed;
}
export const draftNumber = (value: string) => Number(value.replace(",", ".")) || 0;
export function instrumentDraft(item: TargetInstrument): InstrumentDraft {
  return { card_id: item.card_id, weight: text(item.weight_pct), band: text(item.tolerance_pp), relBand: text(item.tolerance_rel_pct) };
}
export function targetPayload(name: string, description: string, categories: CategoryDraft[],
  measure: TargetMeasure = "capital", leveraged: InstrumentDraft[] = [], targetAmount: number | null = null): TargetModelValues {
  if (!name.trim()) throw new Error("Inserisci il nome dell'obiettivo.");
  const seen = new Set<string>();
  const band = (value: string) => value.trim() === "" ? null : readPercent(value, "Banda");
  const relBand = (value = "") => value.trim() === "" ? null : readPercent(value, "Banda relativa");
  const instrument = (i: InstrumentDraft) => {
    if (!i.card_id || seen.has(i.card_id)) throw new Error("Scegli ogni strumento una sola volta.");
    seen.add(i.card_id);
    return { card_id: i.card_id, weight_pct: readPercent(i.weight, "Peso strumento"), tolerance_pp: band(i.band), tolerance_rel_pct: relBand(i.relBand) };
  };
  function convert(node: CategoryDraft): TargetCategory {
    const instruments = node.instruments.map(instrument);
    if (instruments.reduce((s, i) => s + i.weight_pct, 0) > 100.000001) throw new Error("Gli strumenti superano il 100% del comparto.");
    return { category_id: node.category_id, weight_pct: readPercent(node.weight, "Peso categoria"), tolerance_pp: band(node.band), tolerance_rel_pct: relBand(node.relBand), instruments };
  }
  const sleeve = measure === "exposure" ? leveraged.map(instrument) : [];
  const result = categories.map(convert);
  const total = result.reduce((s, c) => s + c.weight_pct, 0);
  if (measure === "capital" && Math.abs(total - 100) > 0.000001) throw new Error("Le categorie devono sommare al 100% del portafoglio.");
  if (measure === "exposure" && (total < 100 - 0.000001 || total > MAX_EXPOSURE_PCT + 0.000001))
    throw new Error(`In esposizione le categorie sommano almeno al 100% e al massimo al ${MAX_EXPOSURE_PCT}%.`);
  if (sleeve.length && Math.abs(sleeve.reduce((s, i) => s + i.weight_pct, 0) - 100) > 0.000001)
    throw new Error("I pesi della quota a leva devono sommare al 100%.");
  return { name: name.trim(), description: description.trim() || null, categories: result, measure, leveraged: sleeve, target_amount: targetAmount };
}

/**
 * La banda che vale, in punti: la piu' stretta fra l'assoluta e la relativa (in %
 * del peso). Null se nessuna delle due e' scritta.
 */
export function effectiveBand(weight: number, band: string, relBand = ""): number | null {
  const absolute = band.trim() === "" ? null : draftNumber(band);
  const relative = relBand.trim() === "" ? null : weight * draftNumber(relBand) / 100;
  if (absolute == null) return relative;
  return relative == null ? absolute : Math.min(absolute, relative);
}
