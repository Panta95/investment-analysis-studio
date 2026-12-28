import { describe, expect, it, vi } from "vitest";
import { invalidPeriod, ledgerQuery, ledgerSuffix } from "../api/ledgerFilters";
import { movementsExportUrl } from "../api/accounts";
import { transactionsExportUrl } from "../api/transactions";

vi.mock("../api/http", () => ({ API_BASE_URL: "", request: vi.fn() }));

describe("ledger filters", () => {
  it("preserves literal query characters and serializes only supported filters", () => {
    const query = ledgerQuery({ query: "  Società 100%_ + &  ", category: "altre entrate", dateFrom: "2026-01-01", ...{ offset: 100, limit: 50 } });
    expect(query.get("query")).toBe("Società 100%_ + &");
    expect(query.get("category")).toBe("altre entrate");
    expect(query.get("date_from")).toBe("2026-01-01");
    expect(query.has("offset")).toBe(false);
    expect(ledgerSuffix({ query: "   ", cardId: "" })).toBe("");
  });
  it("uses the same filter names for listings and both CSV exports", () => {
    const filters = { query: "x%", cardId: "card/1", transactionType: "sell" as const, dateTo: "2026-12-31" };
    expect(transactionsExportUrl("p/1", filters)).toContain(`/p%2F1/transactions/export${ledgerSuffix(filters)}`);
    expect(movementsExportUrl("a/1", { query: "x%", category: "altre spese" })).toContain(`/a%2F1/movements/export${ledgerSuffix({ query: "x%", category: "altre spese" })}`);
    expect(transactionsExportUrl("p")).not.toContain("?");
    expect(movementsExportUrl("a")).not.toContain("?");
  });
  it("accepts one-sided and inclusive ranges and rejects inverted dates", () => {
    expect(invalidPeriod({ dateFrom: "2026-01-01" })).toBe(false);
    expect(invalidPeriod({ dateTo: "2026-01-01" })).toBe(false);
    expect(invalidPeriod({ dateFrom: "2026-01-01", dateTo: "2026-01-01" })).toBe(false);
    expect(invalidPeriod({ dateFrom: "2026-02-01", dateTo: "2026-01-01" })).toBe(true);
  });
});
