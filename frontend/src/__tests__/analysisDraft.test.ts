import { describe, expect, it } from "vitest";
import { clearAnalysisDrafts, readAnalysisDraft, writeAnalysisDraft } from "../lib/analysisDraft";
import { createInstrument, type AnalysisPreset } from "../lib/analysisPreset";

function storage() {
  const values = new Map<string, string>();
  return {
    get length() { return values.size; },
    key: (index: number) => [...values.keys()][index] ?? null,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
    removeItem: (key: string) => { values.delete(key); },
  };
}
const draft: AnalysisPreset = {
  id: "draft", name: "Bozza", instruments: [createInstrument({ provider: "morningstar", symbol: "IE00B4L5Y983", displayName: "World", source: "card", cardId: "world", secondary: null, itemRange: 2 })],
  portfolioIds: ["model"], componentPortfolioIds: ["model"], startDate: "2020-01-01", endDate: "2026-09-23",
  selectedPeriodPreset: "custom", maxRangeStrategy: "oldest", rollingWindowValue: 12,
  rollingWindowUnit: "month", rollingWindowPosition: "start", currencyMode: "native", hiddenKeys: ["component"],
};

describe("bozza di confronto", () => {
  it("conserva selezione, listing e parametri senza condividerli con altri utenti", () => {
    const cache = storage();
    writeAnalysisDraft("alice", draft, cache);
    expect(readAnalysisDraft("alice", cache)).toEqual(draft);
    expect(readAnalysisDraft("bob", cache)).toBeNull();
  });
  it("ricorda anche la rimozione dell'ultima selezione e il periodo impostato", () => {
    const cache = storage();
    writeAnalysisDraft("alice", draft, cache);
    const empty = { ...draft, instruments: [], portfolioIds: [], componentPortfolioIds: [] };
    writeAnalysisDraft("alice", empty, cache);
    expect(readAnalysisDraft("alice", cache)).toEqual(empty);
  });
  it("il logout rimuove le bozze lasciando le altre preferenze", () => {
    const cache = storage();
    cache.setItem("theme", "dark");
    writeAnalysisDraft("alice", draft, cache);
    writeAnalysisDraft("bob", draft, cache);
    clearAnalysisDrafts(cache);
    expect(readAnalysisDraft("alice", cache)).toBeNull();
    expect(readAnalysisDraft("bob", cache)).toBeNull();
    expect(cache.getItem("theme")).toBe("dark");
  });
  it("ignora storage non disponibile e JSON corrotto", () => {
    const cache = storage();
    writeAnalysisDraft("alice", draft, cache);
    cache.setItem(cache.key(0)!, "{");
    expect(readAnalysisDraft("alice", cache)).toBeNull();
    expect(readAnalysisDraft("alice", null)).toBeNull();
    expect(() => writeAnalysisDraft("alice", draft, null)).not.toThrow();
  });
});
