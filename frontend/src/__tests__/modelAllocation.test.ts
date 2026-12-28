import { describe, it, expect } from "vitest";
import { amountShare, resolveModelAllocation, readModelNumber, readTargetAmount, ordered, reorderItems, type ModelPositionDraft, type ModelCategoryDraft } from "../lib/modelAllocation";
const categories: ModelCategoryDraft[] = [
  { id: "equity", name: "Azionario", parent_id: null, weight_pct: "60", sort_order: 0 },
  { id: "bonds", name: "Obbligazionario", parent_id: null, weight_pct: "40", sort_order: 1 },
];
const draft = (card_id: string, category_id: string, relative_weight_pct: string, sort_order = 0): ModelPositionDraft => ({
  card_id, category_id, relative_weight_pct, sort_order, card_name: card_id, isin: "", canonical_symbol: "", has_snapshot: false,
  shares: "", weight_pct: "", enabled: true, weight_basis: "relative", absolute_weight_pct: ""
});
const positions: ModelPositionDraft[] = [["a", "equity", "40"], ["b", "equity", "40"], ["c", "equity", "20"], ["d", "bonds", "100"]]
  .map(([card_id, category_id, weight], index) => draft(card_id, category_id, weight, index));
describe("Model category allocation", () => {
  it("normalizes every level and preserves inputs", () => {
    expect(resolveModelAllocation(categories, positions).weights).toEqual({ a: 24, b: 24, c: 12, d: 40 });
    const edited = positions.map(p => p.card_id === "a" ? { ...p, relative_weight_pct: "25" } : p);
    expect(resolveModelAllocation(categories, edited).weights.a).toBeCloseTo(60 * 25 / 85);
    expect(edited[0].relative_weight_pct).toBe("25");
  });
  it("turns an absolute weight into a share of its category first", () => {
    const half = categories.map(c => ({ ...c, weight_pct: "50" }));
    const mixed = [draft("a", "equity", "50"), { ...draft("b", "equity", ""), weight_basis: "absolute" as const, absolute_weight_pct: "25" }, draft("d", "bonds", "100")];
    const result = resolveModelAllocation(half, mixed);
    expect(result.weights).toEqual({ a: 25, b: 25, d: 50 });
    expect(result.memberInputs.b).toBe(50);
    expect(result.memberInputTotals).toEqual({ equity: 100, bonds: 100 });
    // Le categorie raddoppiano ma restano alla pari: l'assoluto resta il 25%.
    const doubled = resolveModelAllocation(categories.map(c => ({ ...c, weight_pct: "100" })), mixed);
    expect(doubled.categoryInputTotal).toBe(200);
    expect(doubled.weights.b).toBe(25);
  });
  it("reports the input sums before normalization", () => {
    const result = resolveModelAllocation(categories.map(c => c.id === "equity" ? { ...c, weight_pct: "70" } : c),
      positions.map(p => p.card_id === "d" ? { ...p, relative_weight_pct: "90" } : p));
    expect(result.categoryInputTotal).toBe(110);
    expect(result.memberInputTotals).toEqual({ equity: 100, bonds: 90 });
  });
  it("redistributes only within the disabled instrument's group", () => {
    const result = resolveModelAllocation(categories, positions.map(p => p.card_id === "a" ? { ...p, enabled: false } : p));
    expect(result.weights.a).toBe(0);
    expect(result.weights.b).toBeCloseTo(40);
    expect(result.weights.c).toBeCloseTo(20);
    expect(result.complete).toBe(true);
  });
  it("reports positive empty categories without reallocating them", () => {
    const result = resolveModelAllocation(categories, positions.slice(0, -1));
    expect(result.complete).toBe(false);
    expect(Object.values(result.weights).reduce((a, b) => a + b, 0)).toBe(60);
    expect(result.issues[0]).toContain("Obbligazionario");
    expect(resolveModelAllocation(categories.map(c => c.id === "bonds" ? { ...c, weight_pct: "0" } : c), positions.slice(0, -1)).complete).toBe(true);
  });
  it("flags an absolute weight in a zero category and an empty model", () => {
    const zero = categories.map(c => c.id === "bonds" ? { ...c, weight_pct: "0" } : c);
    const absolute = positions.map(p => p.card_id === "d" ? { ...p, weight_basis: "absolute" as const, absolute_weight_pct: "10" } : p);
    expect(resolveModelAllocation(zero, absolute).issues[0]).toContain("Obbligazionario");
    expect(resolveModelAllocation([], []).complete).toBe(false);
  });
  it("reads the target amount and its shares", () => {
    expect(readTargetAmount("")).toBeNull();
    expect(readTargetAmount("12500,5")).toBe(12500.5);
    expect(() => readTargetAmount("0")).toThrow();
    expect(() => readTargetAmount("abc")).toThrow();
    expect(amountShare(20000, 25)).toBe(5000);
    expect(amountShare(null, 25)).toBeNull();
  });
  it("accepts Italian decimals and rejects invalid numbers", () => {
    expect(readModelNumber("12,5", "Peso")).toBe(12.5);
    expect(readModelNumber("", "Peso")).toBeNull();
    for (const v of ["NaN", "Infinity", "-2", "101", "2e1", "abc"]) expect(() => readModelNumber(v, "Peso")).toThrow();
  });
  it("keeps manual ordering through sorting, ties and missing valuations", () => {
    const items = [{ id: "a", sort_order: 0, weight: 20 }, { id: "b", sort_order: 1, weight: 60 }, { id: "c", sort_order: 2, weight: 20 }, { id: "d", sort_order: 3, weight: null }];
    const byWeight = ordered(items, "weight", x => x.weight);
    expect(byWeight.map(x => x.id)).toEqual(["b", "a", "c", "d"]);
    expect(ordered(byWeight, "manual", x => x.weight)).toEqual(items);
    expect(reorderItems(items, 0, 2).map(x => x.id)).toEqual(["b", "c", "a", "d"]);
  });
});

describe("Disabled model categories", () => {
  it("weigh nothing and leave the other categories in proportion", () => {
    const categories: ModelCategoryDraft[] = [
      { id: "equity", name: "Azionario", parent_id: null, weight_pct: "50", sort_order: 0 },
      { id: "diversifiers", name: "Diversificatori", parent_id: null, weight_pct: "25", sort_order: 1 },
      { id: "cash", name: "Liquidità", parent_id: null, weight_pct: "25", sort_order: 2, enabled: false }
    ];
    const position = (card_id: string, category_id: string, enabled = true) => ({ card_id, card_name: card_id, isin: "", canonical_symbol: "", has_snapshot: false,
      shares: "", weight_pct: "", enabled, category_id, relative_weight_pct: "100", sort_order: 0, weight_basis: "relative", absolute_weight_pct: "" }) as ModelPositionDraft;
    const result = resolveModelAllocation(categories, [position("vwce", "equity"), position("gold", "diversifiers"), position("xeon", "cash", false)]);
    expect(result.complete).toBe(true);
    expect(result.categoryInputTotal).toBe(75);
    expect(result.categoryWeights.cash).toBe(0);
    expect(result.weights.vwce).toBeCloseTo(200 / 3);
    expect(result.weights.gold).toBeCloseTo(100 / 3);
    expect(result.weights.xeon).toBe(0);
  });
});
