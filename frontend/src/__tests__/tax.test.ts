import { describe, expect, it } from "vitest";
import { estimatedFees, newSale, saleDraft, salePayload, taxNumber } from "../lib/tax";
import type { TaxPosition } from "../types/tax";
const position: TaxPosition = { portfolio_id: "p", portfolio_name: "Fineco", card_id: "c", card_name: "Titolo", isin: null, instrument_type: "stock", currency: "EUR", quotation_mode: null, quantity: 10, fiscal_unit_cost_eur: 100, price: 120, price_date: "2026-10-19", fx_rate: 1, fx_date: null, profile: { kind: "diverse", rate: 26, government_share: 0 }, warnings: [], fees: { fee_fixed: 2, fee_pct: .1, fee_min: 1, fee_max: 5, fractional_shares: false } };
describe("Fiscalità", () => {
  it("conserva i decimali italiani e distingue rettifica zero da assenza", () => {
    expect(taxNumber("1.234,56", "Minus")).toBe(1234.56);
    expect(taxNumber("-12,50", "Risultato")).toBe(-12.5);
    expect(taxNumber("", "Costo", true)).toBeNull();
    expect(taxNumber("0", "Costo", true)).toBe(0);
    expect(() => taxNumber("abc", "Minus")).toThrow();
  });
  it("calcola le commissioni anche su nominale e cambio", () => {
    expect(estimatedFees(position, 10, 120, 1)).toBe(3.2);
    expect(estimatedFees(position, 100, 120, 1)).toBe(7);
    expect(estimatedFees({ ...position, instrument_type: "bond" }, 1000, 100, .9)).toBe(3);
  });
  it("riapre uno scenario preservando prezzi e rettifiche", () => {
    const draft = { ...newSale(position, "2026-10-19"), quantity: "5", price: "125,50", result: "0", cost: "", capital: "12,50" };
    const payload = salePayload(draft, [position], 2);
    expect(payload.price).toBe(125.5);
    expect(payload.fiscal_result_eur).toBe(0);
    expect(payload.fiscal_cost_eur).toBeNull();
    expect(payload.capital_income_eur).toBe(12.5);
    expect(salePayload(saleDraft(payload), [position], 2)).toEqual(payload);
  });
  it("rifiuta una posizione chiusa o input incompleti senza inventare dati", () => {
    const draft = newSale(position, "2026-10-19");
    expect(() => salePayload(draft, [], 0)).toThrow(/non è più disponibile/);
    expect(() => salePayload({ ...draft, price: "" }, [position], 0)).toThrow();
    expect(() => salePayload({ ...draft, quantity: "-1" }, [position], 0)).toThrow();
    expect(newSale({ ...position, price: null, fx_rate: null }, "2026-10-19").fx).toBe("");
  });
});
