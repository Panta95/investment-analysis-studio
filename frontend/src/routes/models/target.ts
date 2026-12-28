import type { SearchableOption } from "../../components/SearchableSelect";
import { draftNumber, effectiveBand, type CategoryDraft } from "../../lib/targetModels";
import type { EquivalentGroup } from "../../types/equivalents";
import type { InstrumentCardSummary } from "../../types/instrument";
import { CASH_CATEGORY, CASH_ID, GOVT_CATEGORY, GOVT_ID, type ComparisonRow, type TargetComparison } from "../../types/targetModels";
import { typeTag } from "../instruments/model";
import { categoryLabel } from "./model";

/** Una voce dell'obiettivo come si legge in una riga: nome, tipo e cosa la riempie. */
interface ItemLabel { label: string; tag: string; sub: string }

export interface TargetCatalog {
  cards: Map<string, InstrumentCardSummary>;
  groups: Map<string, EquivalentGroup>;
  names: Record<string, string>;
}

export function itemLabel(cardId: string, catalog: TargetCatalog): ItemLabel {
  if (cardId === CASH_ID) return { label: "Liquidità del conto", tag: "Conto", sub: "il saldo del conto collegato al portafoglio" };
  if (cardId === GOVT_ID) return { label: "Titoli di Stato", tag: "Voce", sub: "le governative che possiedi e l'obiettivo non elenca" };
  const group = catalog.groups.get(cardId);
  if (group) {
    const members = group.members.map((member) => catalog.cards.get(member.card_id)?.canonical_symbol || member.name || member.card_id);
    return { label: group.name, tag: "Equivalenti", sub: members.join(", ") };
  }
  const card = catalog.cards.get(cardId);
  if (card) return { label: card.name ?? catalog.names[cardId] ?? cardId, tag: typeTag(card), sub: card.canonical_symbol || card.isin || "" };
  return { label: catalog.names[cardId] ?? cardId, tag: "", sub: "" };
}

/** Ciò che si può aggiungere in una categoria: gruppi, strumenti e, dove vanno, le voci generiche. */
export function itemOptions(categoryId: string, catalog: TargetCatalog, taken: Set<string>): SearchableOption[] {
  const owner = new Map([...catalog.groups.values()].flatMap((group) => group.members.map((member) => [member.card_id, group.name] as const)));
  const placeholders: SearchableOption[] = [
    ...(categoryId === CASH_CATEGORY ? [{ value: CASH_ID, label: "Liquidità del conto", detail: "il saldo del conto collegato al portafoglio" }] : []),
    ...(categoryId === GOVT_CATEGORY ? [{ value: GOVT_ID, label: "Titoli di Stato", detail: "voce generica: la riempiono le governative possedute" }] : []),
  ];
  return [
    ...placeholders,
    ...[...catalog.groups.values()].map((group) => ({
      value: group.id, label: group.name, detail: `Strumenti equivalenti: ${group.members.map((member) => member.name || member.card_id).join(" · ")}`,
    })),
    ...[...catalog.cards.values()].map((card) => ({
      value: card.id, label: card.name || card.id,
      detail: [card.canonical_symbol, card.isin, owner.has(card.id) ? `conta come il gruppo «${owner.get(card.id)}»` : null].filter(Boolean).join(" · "),
    })),
  ].filter((option) => !taken.has(option.value));
}

/** Gli strumenti a leva: solo schede, niente gruppi né voci generiche. */
export function leveragedOptions(catalog: TargetCatalog, taken: Set<string>): SearchableOption[] {
  return [...catalog.cards.values()].filter((card) => !taken.has(card.id))
    .map((card) => ({ value: card.id, label: card.name || card.id, detail: [card.canonical_symbol, card.isin].filter(Boolean).join(" · ") }));
}

/** Una categoria rispetto alla bozza: obiettivo, banda, peso di oggi e se è fuori. */
interface BandReading {
  id: string;
  label: string;
  weight: number;
  band: number | null;
  now: number | null;
  out: "sotto" | "sopra" | null;
}

export function bandReadings(categories: CategoryDraft[], shown: string[], comparison: TargetComparison | null): BandReading[] {
  const rows = new Map((comparison?.rows ?? []).filter((row) => row.kind === "category").map((row) => [row.id, row]));
  return categories.filter((category) => shown.includes(category.category_id)).map((category) => {
    const weight = draftNumber(category.weight);
    const band = effectiveBand(weight, category.band, category.relBand);
    const now = rows.get(category.category_id)?.actual_pct ?? null;
    const out = band == null || now == null ? null
      : now < weight - band - 1e-9 ? "sotto" : now > weight + band + 1e-9 ? "sopra" : null;
    return { id: category.category_id, label: categoryLabel(category.category_id), weight, band, now, out };
  });
}

/** Lo stato salvato di un portafoglio collegato, in una pillola: "in banda", "Obbligazionario sotto". */
export function linkedStatus(comparison: TargetComparison | null): { tone: "measured" | "estimate" | "neutral"; text: string } {
  if (!comparison) return { tone: "neutral", text: "non calcolabile" };
  const out = comparison.rows.filter((row: ComparisonRow) => row.status === "below" || row.status === "above");
  if (out.length === 1) return { tone: "estimate", text: `${out[0].label} ${out[0].status === "below" ? "sotto" : "sopra"}` };
  if (out.length) return { tone: "estimate", text: `${out.length} fuori banda` };
  if (comparison.rows.some((row) => row.status === "unavailable" || row.status === "mismatch")) return { tone: "neutral", text: "da completare" };
  if (comparison.rows.some((row) => row.status === "within")) return { tone: "measured", text: "in banda" };
  return { tone: "neutral", text: "senza bande" };
}
