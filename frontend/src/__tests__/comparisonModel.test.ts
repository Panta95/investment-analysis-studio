import { describe, expect, it } from "vitest";
import { bestKey, deepestDrawdown, lastDates, monthsBetween, windowSpread } from "../routes/analysis/model";

describe("letture del confronto", () => {
  it("trova la caduta più profonda con massimo, minimo e recupero", () => {
    const rows = [
      { date: "2024-01-01", a: 0, b: 0 },
      { date: "2024-02-01", a: -5, b: -1 },
      { date: "2024-03-01", a: 0, b: -2 },
      { date: "2024-04-01", a: -12, b: -3 },
      { date: "2024-05-01", a: -4, b: null },
      { date: "2024-06-01", a: 0, b: -6 },
    ];
    expect(deepestDrawdown(rows, "a")).toEqual({ depth: -12, peak: "2024-03-01", trough: "2024-04-01", recovery: "2024-06-01" });
    expect(deepestDrawdown(rows, "b")).toEqual({ depth: -6, peak: "2024-01-01", trough: "2024-06-01", recovery: null });
    expect(deepestDrawdown([{ date: "2024-01-01", a: 0 }], "a")).toBeNull();
  });

  it("conta i mesi fra due date, almeno uno", () => {
    expect(monthsBetween("2024-01-10", "2024-04-18")).toBe(3);
    expect(monthsBetween("2024-01-10", "2024-01-12")).toBe(1);
  });

  it("descrive la distribuzione delle finestre", () => {
    const rows = [1, 2, 3, 4, -5].map((value, index) => ({ date: `d${index}`, a: value }));
    const spread = windowSpread(rows, "a")!;
    expect(spread.worst).toBe(-5);
    expect(spread.best).toBe(4);
    expect(spread.median).toBe(2);
    expect(spread.q1).toBe(1);
    expect(spread.q3).toBe(3);
    expect(spread.positive).toBe(80);
    expect(windowSpread([{ date: "x", a: null }], "a")).toBeNull();
  });

  it("sceglie il migliore di una colonna solo se c'è un confronto", () => {
    expect(bestKey([["a", 1], ["b", 3], ["c", null]], "high")).toBe("b");
    expect(bestKey([["a", 13.7], ["b", 8.5]], "low")).toBe("b");
    expect(bestKey([["a", 1]], "high")).toBeNull();
  });

  it("dice fino a quando ha prezzi ogni voce", () => {
    const rows = [{ date: "2024-01-01", a: 100, b: 100 }, { date: "2024-01-02", a: 101, b: null }];
    expect(lastDates(rows, ["a", "b"])).toEqual({ a: "2024-01-02", b: "2024-01-01" });
  });
});
