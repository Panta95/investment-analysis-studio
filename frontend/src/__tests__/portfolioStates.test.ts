import { describe, expect, it } from "vitest";
import { emptyStateDraft, nextStateDraft, readMonths, rowCategory, stateDraft, statePayload, switchStateMode, type StateDraft } from "../lib/portfolioStates";
import type { PortfolioState } from "../types/portfolioStates";

const row = (card_id: string, quantity: string, category_id: StateDraft["rows"][number]["category_id"] = "") => ({ card_id, quantity, category_id });
const saved = { id: "s", as_of: "2026-01-31", note: "Inizio", cash: 500, revision: 1, created_at: "", updated_at: "",
  rows: [{ card_id: "swda", quantity: 10, category_id: null }, { card_id: "btp", quantity: 2000, category_id: "bonds" }],
  instruments_value: null, total_value: null, complete: false } as unknown as PortfolioState;

describe("portfolio states", () => {
  it("reads decimal commas and skips blank rows", () => {
    const draft: StateDraft = { as_of: "2026-10-28", note: "  ", cash: "1250,5", mode: "absolute", rows: [row("swda", "10,5", "equity"), row("", "")] };
    expect(statePayload(draft)).toEqual({ as_of: "2026-10-28", note: null, cash: 1250.5, rows: [{ card_id: "swda", quantity: 10.5, category_id: "equity" }] });
  });
  it("rejects missing instruments, duplicates and empty quantities", () => {
    const base = emptyStateDraft("2026-10-28");
    expect(() => statePayload({ ...base, rows: [row("", "3")] })).toThrow("scegli lo strumento");
    expect(() => statePayload({ ...base, rows: [row("a", "1"), row("a", "2")] })).toThrow("una sola volta");
    expect(() => statePayload({ ...base, rows: [row("a", "0")] })).toThrow("maggiori di zero");
    expect(() => statePayload({ ...base, rows: [row("a", "-1")] })).toThrow("non negativo");
    expect(() => statePayload({ ...base, as_of: "" })).toThrow("data");
  });
  it("copies a saved state as the start of the next one", () => {
    expect(stateDraft(saved, "2026-10-28")).toEqual({ as_of: "2026-10-28", note: "Inizio", cash: "500", mode: "absolute",
      rows: [row("swda", "10"), row("btp", "2000", "bonds")] });
    expect(nextStateDraft(saved, "2026-10-28").previous).toEqual({ as_of: "2026-01-31", cash: 500,
      quantities: { swda: 10, btp: 2000 }, categories: { swda: null, btp: "bonds" } });
  });
  it("adds purchases and sales to the previous state", () => {
    const draft = { ...switchStateMode(nextStateDraft(saved, "2026-10-28"), "delta") };
    expect(draft.rows).toEqual([row("swda", ""), row("btp", "", "bonds")]);
    expect(draft.cash).toBe("");
    const changed = { ...draft, cash: "-300,5", rows: [row("swda", "+2,5"), row("btp", "-2000", "bonds"), row("em", "4", "equity")] };
    expect(statePayload(changed)).toEqual({ as_of: "2026-10-28", note: "Inizio", cash: 199.5,
      rows: [{ card_id: "swda", quantity: 12.5, category_id: null }, { card_id: "em", quantity: 4, category_id: "equity" }] });
  });
  it("refuses selling more than held, negative cash and a new instrument without purchases", () => {
    const draft = switchStateMode(nextStateDraft(saved, "2026-10-28"), "delta");
    expect(() => statePayload({ ...draft, rows: [row("swda", "-11")] })).toThrow("vendi più di quanto c’era");
    expect(() => statePayload({ ...draft, cash: "-501" })).toThrow("sotto zero");
    expect(() => statePayload({ ...draft, rows: [...draft.rows, row("em", "-1")] })).toThrow("strumento nuovo");
    expect(() => statePayload({ ...draft, rows: [row("swda", "1x")] })).toThrow("col segno meno");
  });
  it("keeps an untouched instrument of the previous state with its category", () => {
    const draft = switchStateMode(nextStateDraft(saved, "2026-10-28"), "delta");
    expect(statePayload({ ...draft, rows: [row("swda", "1")] }).rows).toEqual([
      { card_id: "swda", quantity: 11, category_id: null }, { card_id: "btp", quantity: 2000, category_id: "bonds" }]);
  });
  it("switches between final quantities and changes without losing anything", () => {
    const start = nextStateDraft(saved, "2026-10-28");
    const edited = { ...start, cash: "800", rows: [row("swda", "12,5"), row("em", "4", "equity")] };
    const delta = switchStateMode(edited, "delta");
    expect(delta.cash).toBe("300");
    expect(delta.rows).toEqual([row("swda", "2,5"), row("em", "4", "equity"), row("btp", "-2000", "bonds")]);
    const back = switchStateMode(delta, "absolute");
    expect(back.cash).toBe("800");
    expect(back.rows).toEqual([row("swda", "12,5"), row("em", "4", "equity")]);
    expect(statePayload(back)).toEqual(statePayload(delta));
    expect(() => switchStateMode({ ...delta, rows: [row("swda", "abc")] }, "absolute")).toThrow("col segno meno");
  });
  it("limits the horizon to whole months up to ten years", () => {
    expect(readMonths("0", "Acquisti")).toBe(0);
    expect(readMonths("6", "Acquisti")).toBe(6);
    for (const value of ["", "1,5", "-1", "121"]) expect(() => readMonths(value, "Acquisti")).toThrow("da 0 a 120");
  });
  it("puts a row in the chosen category, then in the card default", () => {
    expect(rowCategory({ category_id: "diversifiers", default_category: "commodities" })).toBe("diversifiers");
    expect(rowCategory({ category_id: null, default_category: "bonds" })).toBe("bonds");
    expect(rowCategory({ category_id: null, default_category: null })).toBe("unclassified");
  });
});
