import type { InstrumentCardSummary } from "../types/instrument";
import type { TaxSource, Transaction, TransactionCreatePayload, TransactionType } from "../types/wealth";
import { todayIsoDate } from "./dates";

export interface TransactionFormState {
  tax_source: TaxSource;
  type: TransactionType;
  card_id: string;
  trade_date: string;
  quantity: string;
  price_mode: "unit" | "total";
  price: string;
  total: string;
  amount: string;
  split_ratio: string;
  accrued_interest: string;
  fees: string;
  fees_currency: string;
  tax: string;
  tax_currency: string;
  fx_rate: string;
  /** Dove si muove la liquidità: EUR (convertita sul conto in euro) o la valuta
   *  del titolo, sulla sezione in valuta del conto. */
  settlement_currency: string;
  note: string;
}

export type TransactionFieldErrors = Partial<Record<keyof TransactionFormState, string>>;

export function emptyTransactionForm(): TransactionFormState {
  return {
    tax_source: "unknown",
    type: "buy", card_id: "", trade_date: todayIsoDate(), quantity: "",
    price_mode: "unit", price: "", total: "", amount: "", split_ratio: "",
    accrued_interest: "", fees: "0", fees_currency: "EUR", tax: "0",
    tax_currency: "EUR", fx_rate: "1", settlement_currency: "EUR", note: ""
  };
}

/** Il punto singolo è decimale, anche per i valori precompilati da API.
 * Per le migliaia con punto si usa la virgola: 1.234,00. Nessun parseFloat
 * permissivo: una contabile incollata male deve dare errore, non un altro importo. */
export function parseDecimal(raw: string): number {
  let value = raw.trim();
  if (!value) return NaN;
  if (value.includes(",")) {
    if (!/^[+-]?(?:\d*|\d{1,3}(?:\.\d{3})+|\d{1,3}(?:[ \u00a0\u202f]\d{3})+),\d+$/.test(value)) return NaN;
    value = value.replace(/[. \u00a0\u202f]/g, "").replace(",", ".");
  } else if (/[ \u00a0\u202f]/.test(value)) {
    if (!/^[+-]?\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:\.\d+)?$/.test(value)) return NaN;
    value = value.replace(/[ \u00a0\u202f]/g, "");
  }
  // String(number) può produrre esponenti nei valori molto piccoli restituiti
  // dall'API: anche questi devono poter essere ripetuti senza perdita di cifre.
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(value)) return NaN;
  return Number(value);
}

export const optionalDecimal = (value: string): number => value.trim() ? parseDecimal(value) : 0;
export const priceFactor = (type?: string | null): number => type === "bond" ? 0.01 : 1;
const isPricedType = (type: TransactionType): boolean =>
  ["buy", "sell", "redemption", "transfer_in"].includes(type);

export function transactionPayload(form: TransactionFormState, card: InstrumentCardSummary | null): TransactionCreatePayload {
  const priced = isPricedType(form.type);
  const split = form.type === "split";
  // Un trasferimento non ha campo imposta: un valore rimasto da un altro tipo
  // di operazione non deve partire nascosto.
  const taxed = !split && form.type !== "transfer_in";
  const currency = card?.currency?.toUpperCase() ?? "EUR";
  const quantity = parseDecimal(form.quantity);
  // Regolata in valuta: commissioni e imposta stanno anche loro sulla sezione.
  const settlement = settlementOf(form, currency);
  const settled = settlement !== "EUR";
  return {
    card_id: form.card_id, type: form.type, trade_date: form.trade_date,
    quantity: priced ? quantity : null,
    price: priced ? (form.price_mode === "unit" ? parseDecimal(form.price)
      : parseDecimal(form.total) / (quantity * priceFactor(card?.instrument_type))) : null,
    amount: form.type === "dividend" ? parseDecimal(form.amount) : null,
    split_ratio: split ? parseDecimal(form.split_ratio) : null,
    accrued_interest: priced && card?.instrument_type === "bond" ? optionalDecimal(form.accrued_interest) : 0,
    fees: split ? 0 : optionalDecimal(form.fees),
    fees_currency: split ? "EUR" : settled ? settlement : form.fees_currency,
    // Anche sugli acquisti: la Tobin tax, o l'imposta di un eseguito importato.
    tax: taxed ? optionalDecimal(form.tax) : 0,
    tax_source: form.tax_source,
    tax_currency: split ? "EUR" : settled ? settlement : form.tax_currency,
    fx_rate: currency === "EUR" || split ? 1 : parseDecimal(form.fx_rate),
    settlement_currency: settlement,
    note: form.note.trim() || null
  };
}

/** La valuta di regolamento ammessa: la valuta del titolo solo dove la
 *  liquidità si muove davvero (non split né trasferimenti). */
export function settlementOf(form: Pick<TransactionFormState, "type" | "settlement_currency">, currency: string): string {
  if (form.type === "split" || form.type === "transfer_in" || currency === "EUR") return "EUR";
  return form.settlement_currency === currency ? currency : "EUR";
}

export function validateTransactionForm(form: TransactionFormState, card: InstrumentCardSummary | null): TransactionFieldErrors {
  const errors: TransactionFieldErrors = {};
  if (!form.card_id || !card) errors.card_id = "Seleziona uno strumento.";
  const parsedDate = new Date(`${form.trade_date}T12:00:00Z`);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(form.trade_date) || !Number.isFinite(parsedDate.getTime()) ||
      parsedDate.toISOString().slice(0, 10) !== form.trade_date) errors.trade_date = "Inserisci una data valida.";
  else if (form.trade_date > todayIsoDate()) errors.trade_date = "La data non può essere futura.";
  function check(field: keyof TransactionFormState, positive = false) {
    const value = positive ? parseDecimal(form[field]) : optionalDecimal(form[field]);
    if (!Number.isFinite(value) || (positive ? value <= 0 : value < 0)) {
      errors[field] = positive ? "Inserisci un numero maggiore di zero." : "Inserisci un numero uguale o maggiore di zero.";
    }
  }
  if (isPricedType(form.type)) {
    check("quantity", true);
    check(form.price_mode === "unit" ? "price" : "total", true);
    if (card?.instrument_type === "bond" && !Number.isFinite(optionalDecimal(form.accrued_interest))) {
      errors.accrued_interest = "Inserisci un rateo di regolamento valido, anche negativo.";
    }
  }
  if (form.type === "dividend") check("amount", true);
  if (form.type === "split") {
    check("split_ratio", true);
    if (parseDecimal(form.split_ratio) === 1) errors.split_ratio = "Il rapporto deve essere diverso da 1.";
  } else {
    check("fees");
    if (form.type !== "transfer_in") check("tax");
    if (card?.currency && card.currency.toUpperCase() !== "EUR") check("fx_rate", true);
  }
  if (form.note.length > 2000) errors.note = "Usa al massimo 2.000 caratteri.";
  // Anche il risultato di quantità × prezzo deve essere rappresentabile.
  if (!Object.keys(errors).length && isPricedType(form.type)) {
    const payload = transactionPayload(form, card);
    if (!Number.isFinite(payload.price) || !Number.isFinite(payload.quantity! * payload.price! * payload.fx_rate!)) {
      errors[form.price_mode === "unit" ? "price" : "total"] = "Importo troppo grande.";
    }
  }
  return errors;
}

export function continuedTransactionForm(form: TransactionFormState): TransactionFormState {
  return {
    ...emptyTransactionForm(), type: form.type, card_id: form.card_id,
    trade_date: form.trade_date, price_mode: form.price_mode,
    fees: form.fees, fees_currency: form.fees_currency, tax_currency: form.tax_currency,
    settlement_currency: form.settlement_currency
  };
}

/** Un avviso, non un vincolo: due eseguiti identici possono essere legittimi.
 * Le spese non distinguono due eseguiti, la nota non è un identificativo. */
export function similarTransactions(payload: TransactionCreatePayload, rows: Transaction[], editingId: string | null): Transaction[] {
  const close = (a?: number | null, b?: number | null) =>
    a != null && b != null && Number.isFinite(a) && Number.isFinite(b) &&
    Math.abs(a - b) <= Math.max(1e-8, Math.max(Math.abs(a), Math.abs(b)) * 1e-10);
  return rows.filter(row => row.id !== editingId && row.card_id === payload.card_id &&
    row.type === payload.type && row.trade_date === payload.trade_date &&
    (isPricedType(payload.type) ? close(row.quantity, payload.quantity) && close(row.price, payload.price)
      : payload.type === "dividend" ? close(row.amount, payload.amount) : close(row.split_ratio, payload.split_ratio)));
}

/** Il movimento sul conto: in euro, o nella valuta della sezione se l'operazione
 *  vi è regolata (allora non serve il cambio). */
export function transactionCashAmount(payload: TransactionCreatePayload, card: InstrumentCardSummary | null): number | null {
  if (payload.type === "split") return 0;
  const settled = (payload.settlement_currency ?? "EUR") !== "EUR";
  const fx = settled ? 1 : payload.fx_rate ?? 1;
  if (!settled && card?.currency && card.currency.toUpperCase() !== "EUR" && fx === 1) return null;
  const fees = (payload.fees ?? 0) * (payload.fees_currency === "EUR" || settled ? 1 : fx);
  const tax = (payload.tax ?? 0) * (payload.tax_currency === "EUR" || settled ? 1 : fx);
  const accrued = card?.quotation_mode === "dirty" ? 0 : (payload.accrued_interest ?? 0) * fx;
  const gross = payload.type === "dividend" ? payload.amount! * fx
    : payload.quantity! * payload.price! * priceFactor(card?.instrument_type) * fx;
  const total = ["sell", "redemption", "dividend"].includes(payload.type)
    ? gross - fees - tax + accrued : -(gross + fees + tax + accrued);
  return Number.isFinite(total) ? total : null;
}
