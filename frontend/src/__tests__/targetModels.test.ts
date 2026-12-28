import { describe, expect, it } from "vitest";
import { categoryDraft, emptyCategory, effectiveBand, readPercent, targetPayload } from "../lib/targetModels";
describe("target models", () => {
  it("preserves free allocations, decimal commas and empty versus zero bands", () => {
    const equity = { ...emptyCategory("equity"), weight: "40", band: "5", instruments: [{ card_id: "swda", weight: "50", band: "0" }] };
    const result = targetPayload(" Modello ", "", [equity, { ...emptyCategory("bonds"), weight: "60" }]);
    expect(result.name).toBe("Modello");
    expect(result.categories[0].weight_pct * result.categories[0].instruments[0].weight_pct / 100).toBe(20);
    expect(result.categories[0].instruments[0].tolerance_pp).toBe(0);
    expect(result.categories[1].tolerance_pp).toBeNull();
    expect(categoryDraft(result.categories[1]).band).toBe("");
    expect(readPercent("2,5", "Banda")).toBe(2.5);
  });
  it("rejects incomplete sums, excess instrument weights and duplicate instruments", () => {
    expect(() => targetPayload("M", "", [emptyCategory("equity")])).toThrow("100%");
    const equity = { ...emptyCategory("equity"), weight: "100", instruments: [{ card_id: "a", weight: "60", band: "" }, { card_id: "b", weight: "60", band: "" }] };
    expect(() => targetPayload("M", "", [equity])).toThrow("superano");
    equity.instruments[1] = { card_id: "a", weight: "40", band: "" };
    expect(() => targetPayload("M", "", [equity])).toThrow("una sola volta");
    for (const value of ["", "NaN", "Infinity", "-1", "101", "1abc"]) expect(() => readPercent(value, "Peso")).toThrow();
  });
  it("does not require instruments in a category", () => {
    const result = targetPayload("M", "", [{ ...emptyCategory("equity"), weight: "70" }, { ...emptyCategory("tactical"), weight: "30" }]);
    expect(result.categories.map(c => [c.category_id, c.instruments.length])).toEqual([["equity", 0], ["tactical", 0]]);
  });
  it("carries the relative band alongside the absolute one, both optional", () => {
    const equity = { ...emptyCategory("equity"), weight: "100", band: "3", relBand: "20,5",
      instruments: [{ card_id: "swda", weight: "50", band: "", relBand: "10" }] };
    const result = targetPayload("M", "", [equity]);
    expect(result.categories[0].tolerance_rel_pct).toBe(20.5);
    expect(result.categories[0].instruments[0].tolerance_pp).toBeNull();
    expect(result.categories[0].instruments[0].tolerance_rel_pct).toBe(10);
    expect(categoryDraft({ category_id: "bonds", weight_pct: 50, tolerance_pp: 2, instruments: [] }).relBand).toBe("");
    expect(() => targetPayload("M", "", [{ ...equity, relBand: "120" }])).toThrow("Banda relativa");
  });
});

describe("exposure targets", () => {
  it("lets the categories add up beyond 100 and carries the leveraged share", () => {
    const categories = [{ ...emptyCategory("equity"), weight: "70" }, { ...emptyCategory("bonds"), weight: "50" }];
    const result = targetPayload("M", "", categories, "exposure", [{ card_id: "ntsg", weight: "100", band: "" }]);
    expect(result.measure).toBe("exposure");
    expect(result.leveraged?.map(i => [i.card_id, i.weight_pct])).toEqual([["ntsg", 100]]);
    expect(() => targetPayload("M", "", categories)).toThrow("100%");
    expect(() => targetPayload("M", "", [{ ...emptyCategory("equity"), weight: "90" }], "exposure")).toThrow("almeno al 100%");
    expect(() => targetPayload("M", "", categories, "exposure", [{ card_id: "ntsg", weight: "60", band: "" }])).toThrow("quota a leva");
  });
  it("drops the leveraged share of a capital target", () => {
    const result = targetPayload("M", "", [{ ...emptyCategory("equity"), weight: "100" }], "capital", [{ card_id: "ntsg", weight: "100", band: "" }]);
    expect(result.leveraged).toEqual([]);
  });
});

describe("target drafts", () => {
  it("reads the narrower band, and none when both are empty", () => {
    expect(effectiveBand(40, "5", "")).toBe(5);
    expect(effectiveBand(40, "", "10")).toBe(4);
    expect(effectiveBand(40, "5", "10")).toBe(4);
    expect(effectiveBand(40, "", "")).toBeNull();
  });
  it("writes saved weights with a decimal comma", () => {
    expect(categoryDraft({ category_id: "equity", weight_pct: 72.4, tolerance_pp: 2.5, instruments: [] })).toMatchObject({ weight: "72,4", band: "2,5" });
  });
  it("sends the target amount with the model", () => {
    const categories = [{ ...emptyCategory("equity"), weight: "100" }];
    expect(targetPayload("M", "", categories).target_amount).toBeNull();
    expect(targetPayload("M", "", categories, "capital", [], 50000).target_amount).toBe(50000);
  });
});

