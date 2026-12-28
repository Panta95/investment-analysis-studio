import { describe, expect, it } from "vitest";
import { suggestCategory } from "../routes/instrument-create/fields";

describe("suggestCategory", () => {
  it("proposes Bilanciati for mixed funds, before the equity and bond words", () => {
    expect(suggestCategory("isin", "EAA Fund EUR Moderate Allocation - Global")).toBe("balanced");
    expect(suggestCategory("isin", "Target Equity Allocation Fund")).toBe("balanced");
    expect(suggestCategory("isin", "LifeStrategy 40% Equity")).toBe("balanced");
    expect(suggestCategory("isin", "Global Multi-Asset Income Bond")).toBe("balanced");
  });

  it("keeps the other proposals", () => {
    expect(suggestCategory("isin", "EAA Fund EUR Corporate Bond")).toBe("bonds");
    expect(suggestCategory("isin", "EAA Fund Global Large-Cap Blend Equity")).toBe("equity");
    expect(suggestCategory("certificate", "Allocation")).toBe("certificates");
  });
});
