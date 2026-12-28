import { describe, expect, it } from "vitest";
import { clearFactorDrafts, factorDraftFromStored, readFactorDraft, writeFactorDraft } from "../lib/factorDraft";
import type { FactorAnalysisRequest } from "../types/factorAnalysis";

function storage() {
  const values = new Map<string, string>();
  return {
    get length() { return values.size; }, key: (i: number) => [...values.keys()][i] ?? null,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
    removeItem: (key: string) => { values.delete(key); },
  };
}
const request: FactorAnalysisRequest = {
  portfolio_id: "portfolio", perspective: "current_composition", model: "multi_asset", currency: "EUR",
  frequency: "weekly", start: "2020-02-29", end: "2026-09-24", rebalancing: "none", rolling_window: 104,
  factors: [{ source: "card", id: "world", role: "equity", revision_id: null }, { source: "series", id: "rates", role: "rates", revision_id: "pinned-v1" }],
  include_momentum: false, risk_free_series_id: "rf", risk_free_revision_id: "rf-v2",
};

describe("bozza fattoriale", () => {
  it("ripristina tutti i parametri e le revisioni fissate dopo una nuova lettura", () => {
    const cache = storage();
    writeFactorDraft("alice", request, cache);
    expect(readFactorDraft("alice", cache)).toEqual(request);
    expect(readFactorDraft("bob", cache)).toBeNull();
  });
  it("conserva una bozza incompleta senza ripristinare il vecchio portafoglio", () => {
    const cache = storage();
    writeFactorDraft("alice", request, cache);
    const blank = { ...request, portfolio_id: "", factors: [{ source: "card" as const, id: "", role: "equity" as const }], start: null };
    writeFactorDraft("alice", blank, cache);
    expect(readFactorDraft("alice", cache)).toEqual(blank);
  });
  it("mantiene French, valuta USD e momentum disattivato", () => {
    const french = { ...request, model: "french" as const, currency: "USD" as const, frequency: "monthly" as const, include_momentum: false, factors: [] };
    expect(factorDraftFromStored({ version: 1, request: french })).toEqual(french);
  });
  it("scarta formati sconosciuti e dati corrotti senza renderizzarli", () => {
    for (const value of [null, {}, { version: 2, request }, { version: 1, request: { ...request, factors: {} } },
      { version: 1, request: { ...request, currency: ["EUR"] } },
      { version: 1, request: { ...request, factors: [{ source: "bad", id: "x", role: "equity" }] } },
      { version: 1, request: { ...request, rolling_window: NaN } },
      { version: 1, request: { ...request, start: "2025-02-29" } }]) {
      expect(factorDraftFromStored(value)).toBeNull();
    }
    const cache = storage();
    writeFactorDraft("alice", request, cache);
    cache.setItem(cache.key(0)!, "{");
    expect(readFactorDraft("alice", cache)).toBeNull();
  });
  it("conserva solo la richiesta, senza risultati o proprietà aggiunte", () => {
    const parsed = factorDraftFromStored({ version: 1, request: { ...request, results: { value: 100 } }, result: { value: 100 } });
    expect(parsed).toEqual(request);
    expect(parsed).not.toHaveProperty("results");
  });
  it("pulisce tutte le bozze fattoriali al logout, senza cancellare altre preferenze", () => {
    const cache = storage();
    cache.setItem("theme", "dark");
    writeFactorDraft("alice", request, cache); writeFactorDraft("bob", request, cache);
    clearFactorDrafts(cache);
    expect(readFactorDraft("alice", cache)).toBeNull();
    expect(readFactorDraft("bob", cache)).toBeNull();
    expect(cache.getItem("theme")).toBe("dark");
  });
  it("resta utilizzabile senza storage o quando le scritture falliscono", () => {
    const cache = { ...storage(), setItem: () => { throw new Error("QuotaExceededError"); } };
    expect(() => writeFactorDraft("alice", request, cache)).not.toThrow();
    expect(readFactorDraft("alice", null)).toBeNull();
    expect(() => clearFactorDrafts(null)).not.toThrow();
  });
});
