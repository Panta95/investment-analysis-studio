/** Registro delle operazioni cripto: tipi, ora italiana e formati condivisi (giro C5). */

import type { CryptoOperation, LegRole, OperationKind } from "../../types/crypto";
import { formatQuantity } from "./format";

export const KIND_INFO: Record<OperationKind, { label: string; color: string; help: string }> = {
  buy: { label: "Acquisto", color: "var(--measured)", help: "euro → cripto" },
  sell: { label: "Vendita", color: "var(--chart-3)", help: "cripto → euro, anche un pagamento in cripto" },
  swap: { label: "Scambio", color: "var(--chart-5)", help: "cripto → cripto, anche a più gambe" },
  transfer: { label: "Trasferimento", color: "var(--chart-cash)", help: "fra venue tue, o euro da e verso l'esterno" },
  reward: { label: "Provento", color: "var(--seq-1)", help: "staking, interessi, airdrop, cashback, pool" },
  spend: { label: "Uscita", color: "var(--loss)", help: "senza contropartita: truffa, furto, regalo" },
  fee: { label: "Commissione", color: "#7b8794", help: "in cripto, a sé: gas di un'approvazione, invio fallito" },
  adjustment: { label: "Rettifica", color: "var(--estimate)", help: "quantità in più o in meno, con un motivo" },
  opening: { label: "Apertura", color: "var(--seq-5)", help: "le quantità di partenza, per chi comincia senza storia" },
};

/** Gli otto tipi del modulo, in quest'ordine; l'apertura solo a registro vuoto. */
export const FORM_KINDS: OperationKind[] = ["buy", "sell", "swap", "transfer", "reward", "spend", "fee", "adjustment"];

export const SUBTYPE_LABELS: Record<string, string> = {
  interest: "interessi",
  staking: "staking",
  airdrop: "airdrop",
  cashback: "cashback",
  pool: "pool",
  payment: "pagamento",
  withdrawal: "prelievo",
  deposit: "versamento",
  convert: "conversione",
  dust: "polvere",
  pool_deposit: "deposito in pool",
  pool_withdrawal: "prelievo dalla pool",
  loan_open: "apertura prestito",
  loan_close: "chiusura prestito",
  compound_adjustment: "rettifica composta",
};

const SOURCE_LABELS: Record<string, string> = {
  manual: "A mano",
  excel: "Excel",
  binance: "Binance",
  nexo: "Nexo",
  bybit: "Bybit",
  okx: "OKX",
};

export function sourceLabel(source: string): string {
  return SOURCE_LABELS[source] ?? source.charAt(0).toUpperCase() + source.slice(1);
}

export const ROLE_LABELS: Record<LegRole, string> = { in: "entra", out: "esce", fee: "commissione" };

export const VALUE_SOURCE_LABELS: Record<string, string> = {
  file: "dal file",
  manual: "scritto a mano",
  daily_close: "chiusura del giorno",
  month_average: "media del mese",
};

const ROME = "Europe/Rome";
const MONTHS = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"];

export function monthLabel(yearMonth: string): string {
  const [year, month] = yearMonth.split("-");
  return `${MONTHS[Number(month) - 1]} ${year}`;
}

function parts(date: Date, timeZone: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const part of new Intl.DateTimeFormat("en-GB", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
  }).formatToParts(date)) out[part.type] = part.value;
  return out;
}

/** «10/11/2026», «09:14» nell'ora indicata (italiana per predefinito). */
export function dayAndTime(iso: string, timeZone = ROME): { day: string; time: string } {
  const p = parts(new Date(iso), timeZone);
  return { day: `${p.day}/${p.month}/${p.year}`, time: `${p.hour}:${p.minute}` };
}

/** Il mese italiano dell'istante, «2026-11»: raggruppa le righe del registro. */
export function romeMonth(iso: string): string {
  const p = parts(new Date(iso), ROME);
  return `${p.year}-${p.month}`;
}

/** Il valore di un <input type="datetime-local"> in ora italiana. */
export function toRomeInput(iso: string): string {
  const p = parts(new Date(iso), ROME);
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}

/** Da «2026-11-10T09:14» in ora italiana all'istante UTC, «2026-11-10T08:14:00Z». */
/** L'anno di un istante in ora italiana: quello della dichiarazione. */
export function romeYear(iso: string): number {
  return Number(parts(new Date(iso), ROME).year);
}

export function fromRomeInput(value: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(value);
  if (!match) return null;
  const [, y, mo, d, h, mi] = match.map(Number);
  const wanted = Date.UTC(y, mo - 1, d, h, mi);
  let guess = wanted;
  for (let step = 0; step < 2; step += 1) {
    const p = parts(new Date(guess), ROME);
    const shown = Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), Number(p.hour), Number(p.minute));
    guess += wanted - shown;
  }
  return new Date(guess).toISOString().replace(/\.\d{3}Z$/, "Z");
}

export function nowRomeInput(): string {
  return toRomeInput(new Date().toISOString());
}

/** Una quantità con il segno tipografico e il simbolo: «+0,0063 BTC», «−500 €». */
export function signedQuantity(quantity: string, symbol: string): string {
  const negative = quantity.startsWith("-");
  const shown = formatQuantity(quantity.replace("-", ""));
  const sign = negative ? "−" : Number(quantity) > 0 ? "+" : "";
  return `${sign}${shown} ${symbol === "EUR" ? "€" : symbol}`;
}

/** Le venue di un'operazione in una riga: «Bybit EU» o «Bybit EU → Ledger». */
export function whereOf(operation: CryptoOperation): { from: string | null; to: string | null; single: string; network: string | null } {
  const outs = operation.legs.filter((leg) => leg.role !== "in");
  const ins = operation.legs.filter((leg) => leg.role === "in");
  const from = [...new Set(outs.map((leg) => leg.venue_name))];
  const to = [...new Set(ins.map((leg) => leg.venue_name))];
  const networks = [...new Set(operation.legs.map((leg) => leg.network).filter(Boolean))] as string[];
  const all = [...new Set([...from, ...to])];
  return {
    from: from.length === 1 && to.length === 1 && from[0] !== to[0] ? from[0] : null,
    to: from.length === 1 && to.length === 1 && from[0] !== to[0] ? to[0] : null,
    single: all.join(", "),
    network: networks.length ? networks.join(", ") : null,
  };
}

/** Un numero scritto all'italiana («1.234,5») in testo decimale col punto. */
export function normalizeDecimal(value: string): string {
  const text = value.trim().replace(/\s/g, "");
  if (!text) return "";
  if (text.includes(",") && text.includes(".")) {
    const decimal = text.lastIndexOf(",") > text.lastIndexOf(".") ? "," : ".";
    const thousands = decimal === "," ? "." : ",";
    return text.split(thousands).join("").replace(decimal, ".");
  }
  return text.replace(",", ".");
}

export function decimalOrNull(value: string): number | null {
  const normalized = normalizeDecimal(value);
  if (!normalized) return null;
  const number = Number(normalized);
  return Number.isFinite(number) ? number : null;
}
