import type { SimulatedSale, TaxPosition } from "../types/tax";
import { parseDecimal } from "./transactionEntry";

export function taxToday() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Rome", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
}
export const positionKey = (p: { portfolio_id: string; card_id: string }) => `${p.portfolio_id}:${p.card_id}`;
export function taxNumber(value: string, label: string, optional = false): number | null {
  if (!value.trim() && optional) return null;
  const parsed = parseDecimal(value);
  if (!value.trim() || !Number.isFinite(parsed)) throw new Error(`${label}: inserisci un numero valido.`);
  return parsed;
}
export function estimatedFees(position: TaxPosition, quantity: number, price: number, fx: number) {
  const f = position.fees;
  const gross = quantity * price * fx * (position.instrument_type === "bond" ? .01 : 1);
  const variable = Math.max(gross * (f.fee_pct ?? 0) / 100, f.fee_min ?? 0);
  return Math.round(((f.fee_fixed ?? 0) + Math.min(variable, f.fee_max ?? Infinity)) * 100) / 100;
}
/** Un numero dell'API come lo scriverebbe l'utente: con la virgola. */
const typed = (value: number) => String(value).replace(".", ",");
export type SaleDraft = { key: string; quantity: string; price: string; fees: string; fx: string; accrued: string; fiscalDate: string; cost: string; result: string; capital: string; manualFees: boolean };
export function newSale(position: TaxPosition, day: string): SaleDraft {
  const fee = position.price != null && position.fx_rate != null ? estimatedFees(position, position.quantity, position.price, position.fx_rate) : 0;
  return { key: positionKey(position), quantity: typed(position.quantity), price: position.price == null ? "" : typed(position.price), fees: typed(fee), fx: position.fx_rate == null ? "" : typed(position.fx_rate), accrued: "0", fiscalDate: day, cost: "", result: "", capital: "0", manualFees: false };
}
export function salePayload(draft: SaleDraft, positions: TaxPosition[], sequence: number): SimulatedSale {
  const position = positions.find(p => positionKey(p) === draft.key);
  if (!position) throw new Error("Una posizione dello scenario non è più disponibile. Rimuovi o sostituisci la vendita.");
  const quantity = taxNumber(draft.quantity, "Quantità")!;
  const price = taxNumber(draft.price, "Prezzo")!;
  const fx = taxNumber(draft.fx, "Cambio")!;
  const fees = taxNumber(draft.fees, "Commissioni")!;
  if (quantity <= 0 || price <= 0 || fx <= 0 || fees < 0) throw new Error("Quantità, prezzo e cambio devono essere positivi; commissioni non negative.");
  return { portfolio_id: position.portfolio_id, card_id: position.card_id, quantity, price, fx_rate: fx, fees_eur: fees, accrued_interest: taxNumber(draft.accrued, "Rateo")!, fiscal_date: draft.fiscalDate, sequence, fiscal_cost_eur: taxNumber(draft.cost, "Costo fiscale", true), fiscal_result_eur: taxNumber(draft.result, "Risultato fiscale", true), capital_income_eur: taxNumber(draft.capital, "Reddito di capitale")! };
}
export function saleDraft(sale: SimulatedSale): SaleDraft {
  return { key: positionKey(sale), quantity: typed(Number(sale.quantity)), price: typed(Number(sale.price)), fees: typed(Number(sale.fees_eur)), fx: typed(Number(sale.fx_rate)), accrued: typed(Number(sale.accrued_interest)), fiscalDate: sale.fiscal_date, cost: sale.fiscal_cost_eur == null ? "" : typed(Number(sale.fiscal_cost_eur)), result: sale.fiscal_result_eur == null ? "" : typed(Number(sale.fiscal_result_eur)), capital: typed(Number(sale.capital_income_eur ?? 0)), manualFees: true };
}
