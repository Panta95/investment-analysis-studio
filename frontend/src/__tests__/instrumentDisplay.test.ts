import { describe, expect, it } from "vitest";
import { analysisSourceForCard, expenseRatioToPercent, percentToExpenseRatio } from "../lib/instrumentDisplay";
import type { InstrumentCardSummary } from "../types/instrument";

describe("unità e identificativi mostrati all'utente", () => {
  it("mostra 0,19% e conserva il rapporto 0.0019 al salvataggio", () => {
    expect(expenseRatioToPercent(0.0019)).toBe("0.19");
    expect(percentToExpenseRatio("0.19")).toBe(0.0019);
    expect(percentToExpenseRatio(expenseRatioToPercent(0))).toBe(0);
    expect(percentToExpenseRatio(expenseRatioToPercent(null))).toBeNull();
    expect(percentToExpenseRatio("abc")).toBeNull();
  });
  it("usa il ticker quotato per le azioni e l'ISIN per i fondi", () => {
    const card = { instrument_type: "stock", isin: "US0000000001", primary_identifier: "US0000000001", yahoo_symbol: "TEST.MI" } as InstrumentCardSummary;
    expect(analysisSourceForCard(card)).toEqual({ provider: "yahoo", symbol: "TEST.MI" });
    expect(analysisSourceForCard({ ...card, instrument_type: "etf" })).toEqual({ provider: "morningstar", symbol: card.isin });
  });
  it("instrada obbligazioni e certificati sulla loro cache Borsa Italiana", () => {
    for (const kind of ["bond", "certificate"] as const) {
      expect(analysisSourceForCard({ instrument_type: kind, isin: "IT0000000001", primary_identifier: "IT0000000001" } as InstrumentCardSummary))
        .toEqual({ provider: "borsaitaliana", symbol: "IT0000000001" });
    }
  });
});
