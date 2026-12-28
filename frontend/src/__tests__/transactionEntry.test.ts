import { describe, expect, it } from "vitest";
import {
  continuedTransactionForm, emptyTransactionForm, parseDecimal, similarTransactions,
  transactionCashAmount, transactionPayload, validateTransactionForm
} from "../lib/transactionEntry";
import type { InstrumentCardSummary } from "../types/instrument";
import type { Transaction } from "../types/wealth";

const card = { id: "etf", currency: "EUR", instrument_type: "etf" } as InstrumentCardSummary;
const form = () => ({ ...emptyTransactionForm(), card_id: card.id, trade_date: "2026-01-05", quantity: "10", price: "123,45", fees: "2,50" });

describe("numeri dell’eseguito", () => {
  it.each([
    ["1.234,56", 1234.56], ["1234,56", 1234.56], ["1234.56", 1234.56],
    ["1 234,56", 1234.56], ["1\u202f234,56", 1234.56], [" 0,00125 ", 0.00125],
    ["1.234", 1.234], ["-2,5", -2.5], ["0", 0], [",5", 0.5], ["1e-7", 0.0000001]
  ])("legge %s senza cambiare precisione", (input, expected) => expect(parseDecimal(input)).toBe(expected));
  it.each(["", " ", "1,2,3", "12.34,56", "12 34", "10 euro", "Infinity", "1e", "1,234.56"])(
    "rifiuta %s senza troncamenti", input => expect(Number.isNaN(parseDecimal(input))).toBe(true)
  );
  it("lascia vuoti solo gli importi accessori e segnala i campi errati", () => {
    expect(validateTransactionForm({ ...form(), fees: "" }, card)).toEqual({});
    const errors = validateTransactionForm({ ...form(), quantity: "", fees: "abc", price: "-1", trade_date: "2026-02-30" }, card);
    expect(Object.keys(errors).sort()).toEqual(["fees", "price", "quantity", "trade_date"]);
  });
});

describe("contabile e inserimento consecutivo", () => {
  it("accetta il rateo di regolamento negativo senza cambiare i vincoli dei costi", () => {
    const bond = { ...card, instrument_type: "bond", quotation_mode: "clean" } as InstrumentCardSummary;
    const draft = { ...form(), quantity: "25000", price: "95,64", fees: "6,95", accrued_interest: "-22,19" };
    expect(validateTransactionForm(draft, bond)).toEqual({});
    expect(transactionCashAmount(transactionPayload(draft, bond), bond)).toBeCloseTo(-23894.76, 2);
    expect(validateTransactionForm({ ...draft, fees: "-1" }, bond)).toHaveProperty("fees");
    expect(validateTransactionForm({ ...draft, accrued_interest: "Infinity" }, bond)).toHaveProperty("accrued_interest");
    const dirty = { ...bond, quotation_mode: "dirty" } as InstrumentCardSummary;
    expect(transactionCashAmount(transactionPayload(draft, dirty), dirty)).toBeCloseTo(-23916.95, 2);
  });
  it("converte il totale in prezzo e somma le commissioni separatamente", () => {
    const payload = transactionPayload({ ...form(), price_mode: "total", total: "1.234,50" }, card);
    expect(payload.price).toBe(123.45);
    expect(transactionCashAmount(payload, card)).toBe(-1237);
  });
  it("per i bond usa il nominale, senza sommare due volte il rateo tel quel", () => {
    const bond = { ...card, instrument_type: "bond", quotation_mode: "clean" } as InstrumentCardSummary;
    const draft = { ...form(), quantity: "1.000,00", price: "98,75", accrued_interest: "12,50", fees: "5" };
    expect(transactionCashAmount(transactionPayload(draft, bond), bond)).toBe(-1005);
    const dirty = { ...bond, quotation_mode: "dirty" } as InstrumentCardSummary;
    expect(transactionCashAmount(transactionPayload(draft, dirty), dirty)).toBe(-992.5);
    const total = transactionPayload({ ...draft, price_mode: "total", total: "987,50" }, bond);
    expect(total.price).toBe(98.75);
  });
  it("applica il cambio solo alle voci nella valuta del titolo", () => {
    const usd = { ...card, currency: "USD" };
    const draft = { ...form(), type: "sell" as const, price: "100", fx_rate: "0,9", tax: "10", tax_currency: "USD" };
    expect(transactionCashAmount(transactionPayload(draft, usd), usd)).toBe(888.5);
    expect(transactionCashAmount(transactionPayload({ ...draft, fx_rate: "1" }, usd), usd)).toBeNull();
    expect(validateTransactionForm({ ...draft, fx_rate: "0" }, usd)).toHaveProperty("fx_rate");
  });
  it("non manda importi nascosti rimasti da un altro tipo di operazione", () => {
    const draft = { ...form(), type: "transfer_in" as const, tax: "100", accrued_interest: "30" };
    expect(transactionPayload(draft, card)).toMatchObject({ tax: 0, accrued_interest: 0 });
    expect(transactionPayload({ ...draft, type: "split", split_ratio: "4" }, card)).toMatchObject({
      fees: 0, tax: 0, accrued_interest: 0, price: null, quantity: null, split_ratio: 4
    });
  });
  it("conserva il contesto, ma richiede i nuovi dati dell’eseguito", () => {
    const continued = continuedTransactionForm({ ...form(), note: "Prima rata", fx_rate: "0,9", tax: "10", accrued_interest: "4" });
    expect(continued).toMatchObject({ card_id: card.id, trade_date: "2026-01-05", fees: "2,50", type: "buy", quantity: "", price: "", fx_rate: "1", tax: "0", accrued_interest: "", note: "" });
    expect(validateTransactionForm(continued, card)).toHaveProperty("quantity");
  });
  it("calcola anche cedole e trasferimenti, distinguibili nella presentazione", () => {
    const dividend = transactionPayload({ ...form(), type: "dividend", amount: "100", tax: "26" }, card);
    expect(transactionCashAmount(dividend, card)).toBe(71.5);
    const transfer = transactionPayload({ ...form(), type: "transfer_in" }, card);
    expect(transactionCashAmount(transfer, card)).toBe(-1237);
    // L'imposta di un acquisto (Tobin tax, o importata) si paga col prezzo, e
    // modificando l'operazione resta quella del modulo.
    const taxed = transactionPayload({ ...form(), tax: "2" }, card);
    expect(taxed.tax).toBe(2);
    expect(transactionCashAmount(taxed, card)).toBe(-1239);
  });
});

describe("avviso duplicati", () => {
  const payload = transactionPayload(form(), card);
  const row = { ...payload, id: "existing" } as Transaction;
  it("trova lo stesso eseguito anche inserendo il totale anziché il prezzo", () => {
    const total = transactionPayload({ ...form(), price_mode: "total", total: "1.234,50", fees: "0", note: "Altra nota" }, card);
    expect(similarTransactions(total, [row], null)).toHaveLength(1);
    expect(similarTransactions(total, [row], "existing")).toHaveLength(0);
  });
  it("distingue date, strumenti, quantità e prezzi diversi", () => {
    for (const patch of [{ trade_date: "2026-01-06" }, { card_id: "altro" }, { quantity: 11 }, { price: 123.46 }]) {
      expect(similarTransactions({ ...payload, ...patch }, [row], null)).toHaveLength(0);
    }
  });
  it("riconosce cedole e split senza confrontare campi irrilevanti", () => {
    const dividend = { ...row, type: "dividend", amount: 100 } as Transaction;
    const split = { ...row, type: "split", split_ratio: 4 } as Transaction;
    expect(similarTransactions(dividend, [dividend], null)).toHaveLength(1);
    expect(similarTransactions({ ...dividend, amount: 101 }, [dividend], null)).toHaveLength(0);
    expect(similarTransactions(split, [split], null)).toHaveLength(1);
  });
});

describe("operazione regolata in valuta", () => {
  const usd = { id: "ust", currency: "USD", instrument_type: "bond", quotation_mode: "clean" } as InstrumentCardSummary;
  const coupon = { ...emptyTransactionForm(), card_id: usd.id, type: "dividend" as const, trade_date: "2024-02-15", amount: "137,50", tax: "17,19", settlement_currency: "USD" };
  it("porta commissioni e imposta nella valuta della sezione e non chiede il cambio", () => {
    const payload = transactionPayload(coupon, usd);
    expect(payload.settlement_currency).toBe("USD");
    expect([payload.fees_currency, payload.tax_currency]).toEqual(["USD", "USD"]);
    expect(transactionCashAmount(payload, usd)).toBeCloseTo(120.31, 2);
  });
  it("torna in euro dove la liquidità non si muove o il titolo è in euro", () => {
    expect(transactionPayload({ ...coupon, type: "transfer_in", quantity: "1000", price: "98" }, usd).settlement_currency).toBe("EUR");
    expect(transactionPayload({ ...coupon, settlement_currency: "USD" }, card).settlement_currency).toBe("EUR");
    expect(transactionCashAmount(transactionPayload({ ...coupon, settlement_currency: "EUR" }, usd), usd)).toBeNull();
  });
});
