import { describe, expect, it } from "vitest";

import { buildSlices, UNCOVERED_LABEL } from "../components/charts/donutSlices";

describe("buildSlices", () => {
  it("aggiunge la fetta 'Non coperto' quando la copertura è sotto 100", () => {
    const slices = buildSlices([{ label: "Azionario", weight: 87, count: 0 }], 87, 6, undefined);

    const uncovered = slices.find((slice) => slice.label === UNCOVERED_LABEL);
    expect(uncovered?.weight).toBeCloseTo(13, 5);
  });

  it("non aggiunge la fetta grigia con copertura piena", () => {
    const slices = buildSlices([{ label: "Azionario", weight: 100, count: 0 }], 100, 6, undefined);

    expect(slices.some((slice) => slice.label === UNCOVERED_LABEL)).toBe(false);
  });

  it("raccoglie la coda oltre maxSlices in 'Altre'", () => {
    const items = Array.from({ length: 8 }, (_, i) => ({
      label: `T${i}`,
      weight: 10,
      count: 0
    }));

    const slices = buildSlices(items, undefined, 6, undefined);

    const others = slices.find((slice) => slice.label.startsWith("Altre"));
    expect(others?.weight).toBeCloseTo(20, 5); // 8 - 6 = 2 voci da 10
    expect(others?.label).toBe("Altre (2)");
  });

  it("scarta i pesi non positivi", () => {
    const slices = buildSlices(
      [
        { label: "A", weight: 60, count: 0 },
        { label: "B", weight: 0, count: 0 }
      ],
      undefined,
      6,
      undefined
    );

    expect(slices.map((slice) => slice.label)).toEqual(["A"]);
  });
});
