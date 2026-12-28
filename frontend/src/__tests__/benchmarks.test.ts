import { describe, expect, it } from "vitest";

import {
  benchmarkKey,
  buildBenchmarkOptions,
  decodeBenchmark
} from "../lib/benchmarks";
import type { InstrumentCardSummary } from "../types/instrument";
import type { PortfolioSummary } from "../types/portfolio";

function card(overrides: Partial<InstrumentCardSummary>): InstrumentCardSummary {
  return { id: "c1", ...overrides } as InstrumentCardSummary;
}

function portfolio(overrides: Partial<PortfolioSummary>): PortfolioSummary {
  return {
    id: "p1",
    name: "Modello",
    kind: "model",
    position_count: 2,
    ...overrides
  } as PortfolioSummary;
}

describe("decodeBenchmark e benchmarkKey", () => {
  it("sono l'uno l'inverso dell'altro", () => {
    expect(decodeBenchmark(benchmarkKey("abc", null))).toEqual({
      kind: "card",
      id: "abc"
    });
    expect(decodeBenchmark(benchmarkKey(null, "xyz"))).toEqual({
      kind: "portfolio",
      id: "xyz"
    });
  });

  it("nessuna scelta e' una chiave vuota, e una chiave storta e' null", () => {
    expect(benchmarkKey(null, null)).toBe("");
    expect(decodeBenchmark("")).toBeNull();
    expect(decodeBenchmark(undefined)).toBeNull();
    expect(decodeBenchmark("senza-separatore")).toBeNull();
  });

  it("un id che contiene i due punti sopravvive al giro", () => {
    const decoded = decodeBenchmark("card:a:b");
    expect(decoded).toEqual({ kind: "card", id: "a:b" });
  });
});

describe("buildBenchmarkOptions", () => {
  it("mette le schede prima e i portafogli a pesi dopo, ognuno nel suo gruppo", () => {
    const options = buildBenchmarkOptions(
      [card({ id: "c1", name: "MSCI World" })],
      [portfolio({ id: "p1", name: "60/40" })]
    );
    expect(options).toEqual([
      { value: "card:c1", label: "MSCI World", group: "Strumenti e indici" },
      { value: "portfolio:p1", label: "60/40", group: "Modelli e benchmark" }
    ]);
  });

  it("esclude i portafogli reali e quelli vuoti: non hanno una curva da paragone", () => {
    const options = buildBenchmarkOptions(
      [],
      [
        portfolio({ id: "reale", kind: "real" }),
        portfolio({ id: "vuoto", position_count: 0 })
      ]
    );
    expect(options).toEqual([]);
  });

  it("per l'etichetta di una scheda senza nome ripiega su simbolo o ISIN", () => {
    const options = buildBenchmarkOptions(
      [card({ id: "c9", name: "", canonical_symbol: "SWDA", isin: "IE00B4L5Y983" })],
      []
    );
    expect(options[0].label).toBe("SWDA");
  });
});
