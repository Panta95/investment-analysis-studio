import { describe, expect, it } from "vitest";
import { validManualPrice } from "../lib/manualPrice";

describe("prezzi manuali", () => {
  it("distingue zero esplicito da campo vuoto e rispetta il tipo", () => {
    expect(validManualPrice("0", "bond")).toBe(true);
    expect(validManualPrice("0", "certificate")).toBe(true);
    expect(validManualPrice("0", "stock")).toBe(false);
    expect(validManualPrice("", "bond")).toBe(false);
    expect(validManualPrice(" ", "certificate")).toBe(false);
  });
  it("rifiuta negativi e non finiti, accetta prezzi positivi", () => {
    for (const value of ["-1", "Infinity", "NaN", "true"]) expect(validManualPrice(value, "bond")).toBe(false);
    expect(validManualPrice("98.75", "bond")).toBe(true);
  });
});
