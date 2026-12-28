import { describe, expect, it } from "vitest";
import type { ImportRow } from "../api/brokerImports";
import { matchesFilter, cashByCurrency, missingCards, rowCash, rowReason, rowSource } from "../routes/broker-import/model";

type RowFields = Omit<Partial<ImportRow>, "source"> & { source?: Partial<ImportRow["source"]> };
const row = (overrides: RowFields) => ({
  status: "ready", payload: {}, origins: [], candidates: [], draft_matches: [], errors: [], cash_amount: null, cash_change: null,
  ...overrides,
  source: { details: {}, payload: {}, source_kind: "pdf", ...overrides.source },
}) as unknown as ImportRow;

describe("righe dell'importazione", () => {
  it("elenca gli ISIN senza scheda, uno per ISIN e valuta", () => {
    const card = [{ id: "c1", name: "Scheda" }];
    const rows = [
      row({ status: "incomplete", cards: [], source: { isin: "LU0533033238", name: "MUL LY W HEAL C C" } }),
      row({ status: "incomplete", cards: [], source: { isin: "lu0533033238 ", currency: "eur" } }),
      row({ status: "incomplete", cards: [], source: { isin: "US0378331005", name: "APPLE", currency: "USD" } }),
      row({ status: "incomplete", cards: [], source: { isin: "US0378331005", name: "APPLE" } }),
      row({ status: "ready", cards: card, source: { isin: "IE00B4L5Y983" } }),
      row({ status: "excluded", cards: [], source: { isin: "IT0000000001" } }),
      row({ status: "imported", cards: [], source: { isin: "IT0000000002" } }),
      row({ status: "incomplete", cards: [], source: { name: "Fondo Zurich", instrument_key: "fondo zurich" } }),
    ];
    expect(missingCards(rows)).toEqual([
      { isin: "LU0533033238", currency: "EUR", name: "MUL LY W HEAL C C", rows: 2 },
      { isin: "US0378331005", currency: "USD", name: "APPLE", rows: 1 },
      { isin: "US0378331005", currency: "EUR", name: "APPLE", rows: 1 },
    ]);
  });
  it("dà alla liquidità il segno del tipo quando la riga non è ancora valida", () => {
    expect(rowCash(row({ status: "incomplete", payload: { type: "buy" }, source: { total: 100 } }))).toEqual({ value: -100, estimated: true, currency: "EUR" });
    expect(rowCash(row({ status: "incomplete", payload: { type: "sell" }, source: { total: 100 } }))).toEqual({ value: 100, estimated: true, currency: "EUR" });
    expect(rowCash(row({ cash_amount: -50 }))).toEqual({ value: -50, estimated: false, currency: "EUR" });
    // Un'integrazione muove la liquidità solo della differenza.
    expect(rowCash(row({ status: "integration", cash_amount: -1500, cash_change: -1.5 }))).toEqual({ value: -1.5, estimated: false, currency: "EUR" });
  });
  it("tiene la liquidità regolata in valuta nella sua valuta", () => {
    expect(rowCash(row({ status: "incomplete", payload: { type: "dividend", settlement_currency: "USD" }, source: { total: 120.31 } })))
      .toEqual({ value: 120.31, estimated: true, currency: "USD" });
    expect(rowCash(row({ cash_amount: 120.31, cash_currency: "USD" }))).toEqual({ value: 120.31, estimated: false, currency: "USD" });
    expect(cashByCurrency([row({ cash_change: -100 }), row({ cash_change: 120.31, cash_currency: "USD" }), row({ cash_change: -50 })]))
      .toEqual([{ currency: "EUR", value: -150 }, { currency: "USD", value: 120.31 }]);
  });
  it("dice da dove viene la riga", () => {
    const origin = (filename: string, locator: string) => ({ document_id: filename, filename, locator });
    expect(rowSource(row({ origins: [origin("movimenti.xlsx", "riga 12")] }))).toBe("Excel · riga 12");
    expect(rowSource(row({ origins: [origin("contabile.pdf", "pagina 1")] }))).toBe("PDF · contabile.pdf");
    expect(rowSource(row({ origins: [origin("contabile.pdf", "pagina 1"), origin("movimenti.xlsx", "riga 15")] }))).toBe("PDF + Excel · riga 15");
    expect(rowSource(row({ source: { broker_order: "81234", order_executions: [{}, {}] as ImportRow["source"]["order_executions"] } }))).toBe("2 contabili PDF · ordine 81234");
  });
  it("filtra: già registrate comprende le righe trovate nel registro", () => {
    expect(matchesFilter(row({ status: "already_recorded" }), "imported")).toBe(true);
    expect(matchesFilter(row({ status: "already_recorded" }), "work")).toBe(false);
    expect(matchesFilter(row({ status: "missing_transaction" }), "work")).toBe(true);
  });
  it("distingue un duplicato nella stessa bozza da uno in un'altra", () => {
    const match = (batch_id: string) => [{ id: "x", name: "", source_kind: "pdf", batch_id }];
    expect(rowReason(row({ status: "duplicate", draft_matches: match("b1") }), "b1")).toBe("Simile a un'altra riga di questa bozza");
    expect(rowReason(row({ status: "duplicate", draft_matches: match("b2") }), "b1")).toBe("Simile a una riga di un'altra bozza");
  });
});
