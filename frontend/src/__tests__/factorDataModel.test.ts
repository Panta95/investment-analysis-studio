import { describe, expect, it } from "vitest";

import { coverage, detectFormat, isStale, readValue, shortName, thin, usageText, usesOfRevision } from "../routes/factor-data/model";
import type { FactorSeries, FactorSeriesUse } from "../types/factors";

const use = (name: string, revision_id: string | null): FactorSeriesUse => ({ series_id: "s", configuration_id: name, name, revision_id });

describe("Dati e fonti", () => {
  it("riconosce separatore e decimali dal file", () => {
    expect(detectFormat("date;value\n2010-01-04;76,2\n")).toEqual({ delimiter: ";", decimal: "," });
    expect(detectFormat("﻿date,value\n2010-01-04,76.2\n")).toEqual({ delimiter: ",", decimal: "." });
    expect(detectFormat("date;value\n2010-01-04;76.2\n")).toEqual({ delimiter: ";", decimal: "." });
  });

  it("scrive i valori salvati come li legge l'analisi", () => {
    expect(readValue(0.015, "decimal")).toBe("1,50%");
    expect(readValue(0.000123, "decimal")).toBe("0,0123%");
    expect(readValue(87.9, "basis_points")).toBe("87,9 pb");
    expect(readValue(1234.5, "index_points")).toBe("1.234,5");
    expect(readValue(null, "decimal")).toBe("mancante");
  });

  it("mette il periodo su una scala comune dal 1990", () => {
    const bar = coverage("2019-10-01", "2026-10-30", 2027);
    expect(bar.left).toBeCloseTo((2019.75 - 1990) / 37 * 100, 0);
    expect(bar.left + bar.width).toBeLessThanOrEqual(100);
    expect(coverage("1926-07-31", "1950-01-31", 2027).left).toBe(0);
  });

  it("dice chi usa una serie e una revisione", () => {
    expect(usageText([])).toBe("—");
    expect(usageText([use("Core", null)], 2)).toBe("Core · 2 di altri utenti");
    expect(usageText([use("A", null), use("B", "r1"), use("C", null)])).toBe("3 configurazioni");
    const uses = [use("Fissata", "r1"), use("Corrente", null)];
    expect(usesOfRevision(uses, "r1", "r2")).toEqual([{ name: "Fissata", fixed: true }]);
    expect(usesOfRevision(uses, "r2", "r2")).toEqual([{ name: "Corrente", fixed: false }]);
  });

  it("segna i dati vecchi secondo la frequenza", () => {
    const today = new Date("2026-11-04T12:00:00");
    expect(isStale("2026-10-30", true, today)).toBe(false);
    expect(isStale("2026-10-01", true, today)).toBe(true);
    expect(isStale("2026-08-31", false, today)).toBe(false);
    expect(isStale("2026-06-30", false, today)).toBe(true);
  });

  it("accorcia i nomi French e dirada i punti del grafico", () => {
    const french = { id: "french-developed-rf", provider: "french_developed", metadata: { name: "French Developed · RF · Monetario USA" } } as FactorSeries;
    expect(shortName(french)).toBe("RF · monetario USA");
    const points = Array.from({ length: 4001 }, (_, index) => index);
    const thinned = thin(points);
    expect(thinned.length).toBeLessThanOrEqual(1501);
    expect(thinned[thinned.length - 1]).toBe(4000);
  });
});
