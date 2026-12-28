import { describe, expect, it } from "vitest";
import { emptyTransactionForm } from "../lib/transactionEntry";
import {
  apiFieldErrors,
  chartCard,
  entrySummary,
  entryTerms,
  entryUnitPrice,
  followableModels,
  formFromPlan,
  formFromTransaction,
  instrumentChoices,
  patchedForm
} from "../routes/real-portfolio/model";
import type { InstrumentCardSummary } from "../types/instrument";
import type { PortfolioSummary } from "../types/portfolio";
import type { PlannedTrade, PortfolioPerformance, Transaction } from "../types/wealth";

const bond = { id: "btp", currency: "EUR", instrument_type: "bond" } as InstrumentCardSummary;
const usd = { id: "aapl", currency: "usd", instrument_type: "stock" } as InstrumentCardSummary;

describe("modulo dell'operazione", () => {
  it("un'obbligazione si scrive col corso, un titolo estero nella sua valuta", () => {
    expect(entryTerms(emptyTransactionForm(), bond)).toMatchObject({ isBond: true, isForeign: false, priceLabel: "Corso (es. 98,75)" });
    const terms = entryTerms({ ...emptyTransactionForm(), type: "transfer_in", fx_rate: "1" }, usd);
    expect(terms).toMatchObject({ cardCurrency: "USD", suffix: " (USD)", priceLabel: "Prezzo di carico (USD)", totalLabel: "Costo di carico totale (USD)", fxFromCache: true });
  });

  it("il prezzo unitario viene dal totale diviso le quote, col corso in centesimi", () => {
    const form = { ...emptyTransactionForm(), price_mode: "total" as const, total: "9875", quantity: "10000" };
    expect(entryUnitPrice(form, bond)).toBeCloseTo(98.75);
    expect(entryUnitPrice({ ...form, quantity: "0" }, bond)).toBeNull();
  });

  it("l'anteprima dice cosa succede al conto", () => {
    const form = emptyTransactionForm();
    const base = { valid: true, fxFromCache: false, cardCurrency: "EUR", amount: -1234.5 };
    expect(entrySummary({ ...form, type: "split" }, base)).toBe("nessun flusso: moltiplica le quote");
    expect(entrySummary(form, { ...base, valid: false })).toBe("compila i campi");
    expect(entrySummary(form, { ...base, fxFromCache: true, cardCurrency: "USD" })).toBe("flusso al cambio USD→EUR del giorno");
    expect(entrySummary({ ...form, type: "transfer_in" }, base)).toMatch(/^capitale investito .* · non tocca il conto$/);
  });
});

describe("strumento del grafico", () => {
  const positions = [{ card_id: "a", market_value: 10 }, { card_id: "b", market_value: 30 }] as PortfolioPerformance["positions"];
  it("resta quello scelto finché è in portafoglio, altrimenti il più grande", () => {
    expect(chartCard(positions, "a")).toBe("a");
    expect(chartCard(positions, "venduto")).toBe("b");
    expect(chartCard([], "a")).toBe("");
  });
});

describe("modulo dell'operazione, trasformazioni", () => {
  const positions = [{ card_id: "btp", quantity: 5000, market_value: 5000 }] as PortfolioPerformance["positions"];
  const maturing = { ...bond, maturity_date: "2030-03-01", redemption_price: null } as InstrumentCardSummary;

  it("cambiare strumento azzera cambio, rateo e imposta, e riporta in euro le valute non ammesse", () => {
    const form = { ...emptyTransactionForm(), card_id: "aapl", fx_rate: "1.1", accrued_interest: "3", tax: "5", fees_currency: "USD", tax_currency: "USD" };
    expect(patchedForm(form, { card_id: "btp" }, [maturing, usd], positions)).toMatchObject({
      card_id: "btp", fx_rate: "1", accrued_interest: "", tax: "0", fees_currency: "EUR", tax_currency: "EUR",
    });
    expect(patchedForm(form, { note: "x" }, [maturing, usd], positions)).toMatchObject({ fx_rate: "1.1", tax: "5" });
  });

  it("il rimborso si precompila dalla scheda e dalla posizione, solo nei campi vuoti", () => {
    const form = { ...emptyTransactionForm(), card_id: "btp" };
    expect(patchedForm(form, { type: "redemption" }, [maturing], positions)).toMatchObject({
      quantity: "5000", price: "100", trade_date: "2030-03-01",
    });
    expect(patchedForm({ ...form, quantity: "1000" }, { type: "redemption" }, [maturing], positions).quantity).toBe("1000");
  });

  it("un'operazione registrata torna nel modulo dal prezzo unitario", () => {
    const transaction = { type: "buy", card_id: "btp", trade_date: "2025-01-02", quantity: 10, price: 98.5, fees: 2, fx_rate: null, tax: null, note: null } as unknown as Transaction;
    expect(formFromTransaction(transaction)).toMatchObject({ price_mode: "unit", price: "98.5", quantity: "10", fees: "2", fx_rate: "1", tax: "0", tax_source: "legacy", note: "" });
  });

  it("il consiglio di riallineamento diventa un acquisto o una vendita con numeri arrotondati", () => {
    const row = { card_id: "a", delta_value: -300, suggested_quantity: -3, last_price: 10.187999725341797, commission: 1.234 } as PlannedTrade;
    expect(formFromPlan(row)).toMatchObject({ type: "sell", card_id: "a", quantity: "3", price: "10.188", fees: "1.23" });
  });

  it("gli errori del backend vanno sul campo, e il prezzo scritto come totale sul totale", () => {
    const detail = [{ loc: ["body", "price"] }, { loc: ["body", "inesistente"] }];
    expect(apiFieldErrors(detail, { ...emptyTransactionForm(), price_mode: "total" })).toEqual({ total: "Controlla il valore inserito." });
    expect(apiFieldErrors("testo", emptyTransactionForm())).toEqual({});
  });

  it("prima gli strumenti in portafoglio, e da modello solo quelli a pesi", () => {
    const cards = [usd, { ...bond, name: "BTP", primary_identifier: "IT0001" }] as InstrumentCardSummary[];
    expect(instrumentChoices(cards, positions).map((item) => [item.value, item.detail.split(" · ")[0]])).toEqual([["btp", "In portafoglio"], ["aapl", "Azione"]]);
    const portfolios = [
      { id: "m", name: "M", kind: "model", allocation_mode: "weight", position_count: 2 },
      { id: "q", name: "Q", kind: "model", allocation_mode: "quantity", position_count: 2 },
      { id: "r", name: "R", kind: "real", allocation_mode: "weight", position_count: 2 },
      { id: "v", name: "V", kind: "model", allocation_mode: "weight", position_count: 0 },
    ] as unknown as PortfolioSummary[];
    expect(followableModels(portfolios)).toEqual([{ id: "m", label: "M" }]);
  });
});
