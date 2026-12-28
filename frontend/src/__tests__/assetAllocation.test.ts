import { describe, expect, it } from "vitest";

import { assetAllocationItems } from "../lib/assetAllocation";

describe("assetAllocationItems", () => {
  it("mappa i bucket sulle etichette italiane e scarta gli zeri", () => {
    const items = assetAllocationItems({
      equity: 60,
      bond: 40,
      cash: 0,
      other: 0,
      not_classified: 0
    });

    expect(items).toEqual([
      { label: "Azionario", weight: 60, count: 0 },
      { label: "Obbligazionario", weight: 40, count: 0 }
    ]);
  });

  it("restituisce una lista vuota senza allocazione", () => {
    expect(assetAllocationItems(null)).toEqual([]);
    expect(assetAllocationItems(undefined)).toEqual([]);
  });

  it("ignora i valori non numerici", () => {
    const items = assetAllocationItems({ equity: "n.d.", bond: 100 });

    expect(items).toEqual([{ label: "Obbligazionario", weight: 100, count: 0 }]);
  });
});
