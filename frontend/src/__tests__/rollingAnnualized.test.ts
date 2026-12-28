import { describe, expect, it } from "vitest";
import { annualizeRolling, rollingWindowYears } from "../routes/analysis/model";

describe("rolling return annualizzato", () => {
  it("conta la finestra in anni come il backend", () => {
    expect(rollingWindowYears({ value: 6, unit: "month" })).toBe(0.5);
    expect(rollingWindowYears({ value: 3, unit: "year" })).toBe(3);
    expect(rollingWindowYears({ value: 365.25, unit: "day" })).toBe(1);
  });
  it("rende annuo il rendimento totale, saltando date e buchi", () => {
    const rows = [{ date: "2024-01-02", a: 21, b: null, c: -100 }];
    expect(annualizeRolling(rows, { value: 1, unit: "year" })[0].a).toBeCloseTo(21);
    const twoYears = annualizeRolling(rows, { value: 2, unit: "year" })[0];
    expect(twoYears.date).toBe("2024-01-02");
    expect(twoYears.a).toBeCloseTo(10);
    expect(twoYears.b).toBeNull();
    expect(twoYears.c).toBeNull();
    expect(annualizeRolling([{ date: "x", a: 5 }], { value: 6, unit: "month" })[0].a).toBeCloseTo(10.25);
  });
});
