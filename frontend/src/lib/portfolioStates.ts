import { formatNumber } from "./format";
import type { CategoryId } from "../types/organization";
import type { Cadence, PortfolioState, PortfolioStateValues, StateRow } from "../types/portfolioStates";

/** Le righe come si scrivono: il testo resta com'e' finche' non si salva. */
export interface StateRowDraft {
  card_id: string; quantity: string;
  /** "" = la categoria predefinita della scheda. */
  category_id: CategoryId | "";
}
/**
 * Uno stato si scrive con le quote finali oppure, partendo da un altro, con quanto si e'
 * comprato e venduto: allora quote e liquidita' sono variazioni su `previous`.
 */
export type StateDraftMode = "absolute" | "delta";
export interface StatePrevious {
  as_of: string; cash: number; quantities: Record<string, number>; categories: Record<string, CategoryId | null>;
}
export interface StateDraft {
  as_of: string; note: string; cash: string; rows: StateRowDraft[];
  mode: StateDraftMode; previous?: StatePrevious;
}

export const CADENCES: { value: Cadence; label: string }[] = [
  { value: "weekly", label: "Settimanale" },
  { value: "biweekly", label: "Ogni due settimane" },
  { value: "monthly", label: "Mensile" },
  { value: "bimonthly", label: "Bimestrale" },
  { value: "quarterly", label: "Trimestrale" }
];
/** Come il backend: oltre dieci anni non e' un passaggio fra due portafogli. */
const MAX_PLAN_MONTHS = 120;

const text = (n: number) => String(n).replace(".", ",");
/** Le somme di decimali scritti a mano senza i residui della virgola mobile. */
const tidy = (n: number) => Math.round(n * 1e8) / 1e8;

export const emptyStateDraft = (asOf: string): StateDraft => ({
  as_of: asOf, note: "", cash: "0", rows: [{ card_id: "", quantity: "", category_id: "" }], mode: "absolute"
});

/** Uno stato salvato come bozza, per modificarlo. */
export function stateDraft(state: PortfolioState, asOf = state.as_of): StateDraft {
  return {
    as_of: asOf, note: state.note ?? "", cash: text(state.cash), mode: "absolute",
    rows: state.rows.map(r => ({ card_id: r.card_id, quantity: text(r.quantity), category_id: r.category_id ?? "" }))
  };
}

/** Il punto di partenza del prossimo stato: le stesse quote, che si possono riscrivere o variare. */
export function nextStateDraft(state: PortfolioState, asOf: string): StateDraft {
  return {
    ...stateDraft(state, asOf),
    previous: {
      as_of: state.as_of, cash: state.cash,
      quantities: Object.fromEntries(state.rows.map(r => [r.card_id, r.quantity])),
      categories: Object.fromEntries(state.rows.map(r => [r.card_id, r.category_id ?? null]))
    }
  };
}

/** Un numero non negativo, con la virgola o il punto come separatore decimale. */
export function readAmount(value: string, label: string): number {
  const text = value.trim();
  if (!/^\d+(?:[.,]\d+)?$/.test(text)) throw new Error(`${label}: inserisci un numero non negativo.`);
  return Number(text.replace(",", "."));
}

/** Una variazione: un numero col segno, + per gli acquisti e - per le vendite. Vuoto vale 0. */
export function readChange(value: string, label: string): number {
  const text = value.trim().replace("−", "-");
  if (!text) return 0;
  if (!/^[+-]?\d+(?:[.,]\d+)?$/.test(text)) throw new Error(`${label}: inserisci un numero, col segno meno per le vendite.`);
  return Number(text.replace(",", "."));
}

/** Le righe scritte, con strumento e testo: le vuote si ignorano. */
function filledRows(draft: StateDraft) {
  const seen = new Set<string>();
  return draft.rows.map((row, index) => ({ row, index })).filter(({ row }) => row.card_id || row.quantity.trim()).map(({ row, index }) => {
    if (!row.card_id) throw new Error(`Riga ${index + 1}: scegli lo strumento.`);
    if (seen.has(row.card_id)) throw new Error("Uno strumento può comparire una sola volta nello stato.");
    seen.add(row.card_id);
    return { row, index };
  });
}

export function statePayload(draft: StateDraft): PortfolioStateValues {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(draft.as_of)) throw new Error("Indica la data dello stato.");
  const note = draft.note.trim() || null;
  if (draft.mode === "delta" && draft.previous) {
    const previous = draft.previous;
    const rows = filledRows(draft).flatMap(({ row, index }) => {
      const before = previous.quantities[row.card_id];
      const change = readChange(row.quantity, `Riga ${index + 1}, variazione`);
      if (before == null && change <= 0) throw new Error(`Riga ${index + 1}: per uno strumento nuovo indica le quote comprate.`);
      const quantity = tidy((before ?? 0) + change);
      if (quantity < 0) throw new Error(`Riga ${index + 1}: vendi più di quanto c’era (${formatNumber(before ?? 0, 4)}).`);
      return quantity > 0 ? [{ card_id: row.card_id, quantity, category_id: row.category_id || null }] : [];
    });
    // Uno strumento dello stato di partenza che non compare resta com'era.
    const written = new Set(draft.rows.map(r => r.card_id));
    for (const [card_id, quantity] of Object.entries(previous.quantities)) {
      if (!written.has(card_id)) rows.push({ card_id, quantity, category_id: previous.categories[card_id] ?? null });
    }
    const cash = tidy(previous.cash + readChange(draft.cash, "Variazione della liquidità"));
    if (cash < 0) throw new Error(`La liquidità scenderebbe sotto zero: c’erano ${formatNumber(previous.cash, 2)} €.`);
    return { as_of: draft.as_of, note, cash, rows };
  }
  const rows = filledRows(draft).map(({ row, index }) => {
    const quantity = readAmount(row.quantity, `Riga ${index + 1}, quote`);
    if (quantity <= 0) throw new Error(`Riga ${index + 1}: le quote devono essere maggiori di zero.`);
    return { card_id: row.card_id, quantity, category_id: row.category_id || null };
  });
  return { as_of: draft.as_of, note, cash: readAmount(draft.cash || "0", "Liquidità"), rows };
}

/**
 * La stessa bozza nell'altro modo: dalle quote finali alle variazioni e ritorno, senza
 * perdere nulla. Senza uno stato di partenza resta com'e'. Un valore scritto male lo
 * dice, come al salvataggio.
 */
export function switchStateMode(draft: StateDraft, mode: StateDraftMode): StateDraft {
  if (!draft.previous || draft.mode === mode) return draft;
  const previous = draft.previous;
  const blank = (r: StateRowDraft) => !r.card_id && !r.quantity.trim();
  if (mode === "delta") {
    const rows = draft.rows.map((row, index) => {
      if (blank(row)) return row;
      const quantity = readAmount(row.quantity || "0", `Riga ${index + 1}, quote`);
      const change = tidy(quantity - (previous.quantities[row.card_id] ?? 0));
      return { ...row, quantity: change ? text(change) : "" };
    });
    // Uno strumento tolto dalle quote finali e' stato venduto per intero.
    const kept = new Set(draft.rows.map(r => r.card_id));
    const sold = Object.entries(previous.quantities).filter(([id]) => !kept.has(id))
      .map(([card_id, quantity]): StateRowDraft => ({ card_id, quantity: text(-quantity), category_id: previous.categories[card_id] ?? "" }));
    const cash = tidy(readAmount(draft.cash || "0", "Liquidità") - previous.cash);
    return { ...draft, mode, rows: [...rows, ...sold], cash: cash ? text(cash) : "" };
  }
  const rows = draft.rows.map((row, index) => {
    if (blank(row)) return row;
    const quantity = tidy((previous.quantities[row.card_id] ?? 0) + readChange(row.quantity, `Riga ${index + 1}, variazione`));
    return { ...row, quantity: text(Math.max(quantity, 0)) };
  }).filter(row => blank(row) || row.quantity !== "0");
  const cash = tidy(previous.cash + readChange(draft.cash, "Variazione della liquidità"));
  return { ...draft, mode, rows, cash: text(Math.max(cash, 0)) };
}

/** I mesi di un orizzonte: interi, da 0 (tutto subito) al massimo del piano. */
export function readMonths(value: string, label: string): number {
  const text = value.trim();
  if (!/^\d+$/.test(text) || Number(text) > MAX_PLAN_MONTHS) throw new Error(`${label}: indica i mesi, da 0 a ${MAX_PLAN_MONTHS}.`);
  return Number(text);
}

/** La categoria di una riga nello stato: la sua, se no quella della scheda. */
export const rowCategory = (row: Pick<StateRow, "category_id" | "default_category">): CategoryId | "unclassified" =>
  row.category_id ?? row.default_category ?? "unclassified";

/** I prezzi con cui si guarda uno stato: quelli della sua data o quelli di oggi. */
export type StateValuation = "as_of" | "today";
