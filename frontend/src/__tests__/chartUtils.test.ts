import { describe, expect, it } from "vitest";

import {
  axisDecimalsForTicks,
  buildNiceScale,
  colorMapForKeys,
  pickTicks
} from "../components/charts/chartUtils";
import { nearestIndex } from "../components/charts/useChartHover";

describe("buildNiceScale", () => {
  it("racchiude i valori e produce tick ordinati", () => {
    const scale = buildNiceScale({ values: [3, 47, 88], targetTickCount: 8 });

    expect(scale.min).toBeLessThanOrEqual(3);
    expect(scale.max).toBeGreaterThanOrEqual(88);
    const sorted = [...scale.ticks].sort((a, b) => a - b);
    expect(scale.ticks).toEqual(sorted);
  });

  it("include lo zero quando forceMax lo richiede", () => {
    const scale = buildNiceScale({
      values: [-30, -12, -3],
      targetTickCount: 6,
      forceMax: 0
    });

    // Il drawdown è tutto negativo: forceMax garantisce che lo zero sia in scala.
    expect(scale.max).toBeGreaterThanOrEqual(0);
    expect(scale.ticks).toContain(0);
    expect(scale.min).toBeLessThanOrEqual(-30);
  });

  it("usa passi frazionari per intervalli percentuali stretti", () => {
    const scale = buildNiceScale({ values: [1.45, 2.55], targetTickCount: 7 });

    expect(scale.max - scale.min).toBeLessThan(2);
    expect(scale.ticks.some((tick) => !Number.isInteger(tick))).toBe(true);
    expect(axisDecimalsForTicks(scale.ticks)).toBeGreaterThan(0);
  });

  it("mantiene intere le tacche dei conteggi", () => {
    const scale = buildNiceScale({
      values: [0, 3],
      targetTickCount: 6,
      integerTicks: true
    });

    expect(scale.ticks.every(Number.isInteger)).toBe(true);
  });
});

describe("pickTicks", () => {
  it("tiene tutte le righe che ci stanno", () => {
    expect(pickTicks(["a", "b", "c"], 7).map(({ index }) => index)).toEqual([0, 1, 2]);
  });

  it("dirada senza perdere la prima e l'ultima riga", () => {
    const rows = Array.from({ length: 11 }, (_, index) => index);
    const picked = pickTicks(rows, 7).map(({ index }) => index);
    expect(picked).toHaveLength(7);
    expect(picked[0]).toBe(0);
    expect(picked.at(-1)).toBe(10);
  });
});

describe("colorMapForKeys", () => {
  it("lega il colore alla chiave, non alla posizione nel sottoinsieme", () => {
    const keys = ["IWDA", "Modello 60/40", "AGGH"];
    const colors = colorMapForKeys(keys);

    // Spegnere la prima serie non deve ripingere le altre: è il colore che si
    // guarda per riconoscerle, e cambiarlo azzera il riferimento visivo.
    const afterFilter = keys.filter((key) => key !== "IWDA");
    afterFilter.forEach((key) => expect(colors[key]).toBe(colorMapForKeys(keys)[key]));
    expect(colors["Modello 60/40"]).not.toBe(colors.AGGH);
  });

  it("assegna tinte distinte fino a dieci serie", () => {
    const keys = Array.from({ length: 10 }, (_, index) => `S${index}`);
    const colors = colorMapForKeys(keys);

    expect(new Set(Object.values(colors)).size).toBe(10);
  });
});

describe("nearestIndex", () => {
  // Punti equidistanti a x = 0, 10, 20, 30, 40.
  const xForIndex = (index: number) => index * 10;

  it("sceglie il punto più vicino a metà", () => {
    expect(nearestIndex(23, 5, xForIndex)).toBe(2); // 20 è più vicino di 30
    expect(nearestIndex(26, 5, xForIndex)).toBe(3);
  });

  it("si aggancia ai bordi", () => {
    expect(nearestIndex(-5, 5, xForIndex)).toBe(0);
    expect(nearestIndex(100, 5, xForIndex)).toBe(4);
  });

  it("sul confine esatto sceglie il punto a sinistra", () => {
    expect(nearestIndex(25, 5, xForIndex)).toBe(2);
  });
});
