import { describe, expect, it } from "vitest";
import { effectiveAssignments, groupComposition, groupDonuts, groupPositions } from "../lib/organization";

import type { OrganizationValues } from "../types/organization";

const DEFAULT_ORGANIZATION: OrganizationValues = {
  assignments: {}, group_order: ["equity", "bonds", "diversifiers", "commodities", "tactical", "cash"],
  category_sort: "manual", position_sort: "desc"
};

const positions = [
  { card_id: "a", card_name: "Alfa", market_value: 300 },
  { card_id: "b", card_name: "Beta", market_value: 100 },
  { card_id: "c", card_name: "Gamma", market_value: 200 },
  { card_id: "d", card_name: "Delta", market_value: 400 },
];
const org = { ...DEFAULT_ORGANIZATION, assignments: { a: "equity", b: "equity", c: "equity", d: "bonds" } } as const;
describe("Portfolio category calculations", () => {
  it("reports portfolio and category percentages", () => {
    const groups = groupPositions(positions, org, "shares");
    expect(groups.map(g => g.pct)).toEqual([60, 40]);
    expect(groups[0].rows.map(r => [r.position.card_id, r.portfolioPct])).toEqual([["a", 30], ["c", 20], ["b", 10]]);
    expect(groups[0].rows[0].categoryPct).toBe(50);
  });
  it("preserves the manual order or sorts by weight; unclassified stays last", () => {
    const weighted = groupPositions([...positions, { card_id: "u", market_value: 9000 }], { ...org, category_sort: "weight" }, "shares");
    expect(weighted.map(g => g.id)).toEqual(["equity", "bonds", "unclassified"]);
    const manual = groupPositions(positions, { ...org, group_order: ["bonds", "equity", "cash", "tactical", "commodities", "diversifiers"] }, "shares");
    expect(manual.map(g => g.id)).toEqual(["bonds", "equity"]);
  });
  it("handles partial categories, zero values and zero denominators", () => {
    const rows = [{ card_id: "missing", market_value: null }, { card_id: "zero", market_value: 0 }, { card_id: "known", market_value: 20 }];
    const [g] = groupPositions(rows, { ...DEFAULT_ORGANIZATION, position_sort: "asc" }, "shares");
    expect(g.partial).toBe(true);
    expect(g.pct).toBe(100);
    expect(g.rows.map(r => r.portfolioPct)).toEqual([0, 100, null]);
    expect(groupPositions(rows.slice(0, 2), DEFAULT_ORGANIZATION, "shares")[0].rows.every(r => r.portfolioPct == null && r.categoryPct == null)).toBe(true);
  });
  it("uses target weights independently from market values and excludes disabled rows", () => {
    const p = positions.map((p, i) => ({ ...p, weight_pct: i < 2 ? 30 : 20, enabled: i !== 3 }));
    const groups = groupPositions(p, org, "weight");
    expect(groups).toHaveLength(1);
    expect(groups[0].pct).toBe(100);
    expect(groups[0].rows[0].categoryPct).toBe(37.5);
  });
  it("keeps assignments portfolio-specific and tie-breaks deterministically by name", () => {
    const p = [{ card_id: "b", card_name: "Beta", market_value: 10 }, { card_id: "a", card_name: "Alfa", market_value: 10 }];
    const [first] = groupPositions(p, org, "shares");
    const [second] = groupPositions(p, { ...org, assignments: { a: "cash", b: "cash" } }, "shares");
    expect(first.id).toBe("equity"); expect(second.id).toBe("cash");
    expect(second.rows.map(r => r.position.card_id)).toEqual(["a", "b"]);
  });
});

describe("Card default categories", () => {
  it("place what the portfolio leaves unclassified, and give way to its choice", () => {
    const groups = groupPositions(positions, { ...org, assignments: { a: "equity" }, default_assignments: { b: "bonds", a: "cash" } }, "shares");
    expect(groups.map(g => [g.id, g.rows.map(r => r.position.card_id)])).toEqual([
      ["equity", ["a"]], ["bonds", ["b"]], ["unclassified", ["d", "c"]]
    ]);
  });
});

describe("Portfolio category bars", () => {
  it("lists each category and, under it, its instruments on the portfolio", () => {
    const items = groupComposition(groupPositions(positions, org, "shares"), { equity: "Azionario", bonds: "Obbligazionario" }, "shares");
    expect(items.map(i => [i.label, i.pct, i.value, i.depth ?? 0])).toEqual([
      ["Azionario", 60, 600, 0], ["Alfa", 30, 300, 1], ["Gamma", 20, 200, 1], ["Beta", 10, 100, 1],
      ["Obbligazionario", 40, 400, 0], ["Delta", 40, 400, 1]
    ]);
    expect(items.filter(i => i.depth).map(i => Math.round((i.share ?? 0) * 100) / 100)).toEqual([50, 33.33, 16.67, 100]);
    expect(groupComposition(groupPositions(positions, org, "weight"), {}, "weight").every(i => i.value === undefined)).toBe(true);
  });
});


describe("Portfolio composition donuts", () => {
  const labels = { equity: "Azionario", bonds: "Obbligazionario", unclassified: "Da classificare" };
  it("weigh categories and instruments on the portfolio, and each instrument on its category", () => {
    const donuts = groupDonuts(groupPositions(positions, org, "shares"), labels);
    expect(donuts.categories).toEqual([{ label: "Azionario", weight: 60, count: 3 }, { label: "Obbligazionario", weight: 40, count: 1 }]);
    expect(donuts.instruments.map(i => [i.label, i.weight])).toEqual([["Delta", 40], ["Alfa", 30], ["Gamma", 20], ["Beta", 10]]);
    expect(donuts.groups.map(g => [g.name, g.weight, g.items.map(i => [i.label, Math.round(i.weight * 100) / 100])])).toEqual([
      ["Azionario", 60, [["Alfa", 50], ["Gamma", 33.33], ["Beta", 16.67]]],
      ["Obbligazionario", 40, [["Delta", 100]]]
    ]);
  });
  it("leave out unknown values instead of drawing them as zero, and weigh the unclassified too", () => {
    const rows = [...positions, { card_id: "x", card_name: "Ignoto", market_value: null }, { card_id: "u", card_name: "Sciolto", market_value: 1000 }];
    const donuts = groupDonuts(groupPositions(rows, { ...org, assignments: { ...org.assignments, x: "equity" } }, "shares"), labels);
    expect(donuts.instruments.map(i => i.label)).not.toContain("Ignoto");
    expect(donuts.categories.map(c => c.label)).toEqual(["Da classificare", "Azionario", "Obbligazionario"]);
  });
});

describe("Equivalent groups in the organization", () => {
  const equivalents = [{ id: "equivalenti:w", name: "MSCI World", card_ids: ["a", "b"] }];
  it("put every member in the category of its group", () => {
    const assignments = effectiveAssignments({ ...org, equivalents, group_categories: { "equivalenti:w": "bonds" } });
    expect([assignments.a, assignments.b, assignments["equivalenti:w"], assignments.c]).toEqual(["bonds", "bonds", "bonds", "equity"]);
  });
  it("leave the members unclassified when the group has no category", () => {
    const groups = groupPositions(positions, { ...org, equivalents, group_categories: { "equivalenti:w": null } }, "shares");
    expect(groups.find(g => g.id === "unclassified")?.rows.map(r => r.position.card_id).sort()).toEqual(["a", "b"]);
  });
});
