import type { FiscalEvent, LossBucket, TaxLedgerData, TaxPosition, TaxSettlement, TaxWorkspace, TaxYear } from "../../types/tax";

export type TaxTab = "situation" | "register" | "taxes" | "simulator" | "wallet";

export const TAX_TABS: { value: TaxTab; label: string }[] = [
  { value: "situation", label: "Situazione" },
  { value: "register", label: "Registro" },
  { value: "taxes", label: "Imposte e addebiti" },
  { value: "simulator", label: "Simulatore" },
  { value: "wallet", label: "Zainetto" },
];

/** Le minus di origine Y scadono il 31/12 dell'anno Y+4. */
export const expiryYear = (origin: number) => origin + 4;
/** Una plus di titoli di Stato entra nello zainetto al 48,08 %: per usare X di
 *  minus ne serve X / 0,4808. */
export const GOVERNMENT_WEIGHT = 0.4808;
export const STANDARD_RATE = 0.26;

export const cents = (value: number) => Math.round(value * 100) / 100;
export const differs = (a: number, b: number) => Math.abs(a - b) >= 0.005;

export function daysBetween(from: string, to: string) {
  const day = (value: string) => Date.UTC(Number(value.slice(0, 4)), Number(value.slice(5, 7)) - 1, Number(value.slice(8, 10)));
  return Math.round((day(to) - day(from)) / 86_400_000);
}

export function monthsBetween(from: string, to: string) {
  return (Number(to.slice(0, 4)) - Number(from.slice(0, 4))) * 12 + Number(to.slice(5, 7)) - Number(from.slice(5, 7));
}

/** "fra 59 giorni", "1 anno", "3 anni": quanto manca a una scadenza. */
export function timeLeft(asOf: string, until: string) {
  const days = daysBetween(asOf, until);
  if (days < 0) return "scaduta";
  if (days <= 366) return days === 0 ? "oggi" : `fra ${days} ${days === 1 ? "giorno" : "giorni"}`;
  const years = Number(until.slice(0, 4)) - Number(asOf.slice(0, 4));
  return `${years} ${years === 1 ? "anno" : "anni"}`;
}

/** Il nome dell'evento come in un estratto conto: la vendita, il rimborso, la
 *  cedola di un'obbligazione, il dividendo o il provento di un fondo. */
export function eventLabel(event: Pick<FiscalEvent, "type" | "instrument_type">) {
  switch (event.type) {
    case "sell": return "Vendita";
    case "redemption": return "Rimborso";
    case "dividend": return event.instrument_type === "bond" ? "Cedola" : event.instrument_type === "etf" || event.instrument_type === "fund" ? "Provento" : "Dividendo";
    default: return "Operazione";
  }
}

export const EVENT_COLORS = { sale: "var(--chart-3)", income: "var(--seq-3)", expiry: "var(--estimate)" };

/** Una riga del registro: un evento fiscale o la scadenza di minus di un anno. */
export type RegisterRow =
  | { kind: "event"; id: string; date: string; event: FiscalEvent }
  | { kind: "expiry"; id: string; date: string; bucket: LossBucket & { expires_on: string; balance_after: number } };

/** Eventi e scadenze in ordine cronologico. Una scadenza chiude la sua
 *  giornata: viene dopo gli eventi del 31/12. */
export function registerRows(ledger: TaxLedgerData): RegisterRow[] {
  const rows: RegisterRow[] = ledger.state.events.map((event) => ({ kind: "event", id: event.id, date: event.fiscal_date, event }));
  for (const bucket of ledger.state.expired) {
    if (!bucket.expires_on || bucket.balance_after == null) continue;
    const expires = bucket.expires_on;
    const row: RegisterRow = { kind: "expiry", id: `expiry-${bucket.year}`, date: expires, bucket: { ...bucket, expires_on: expires, balance_after: bucket.balance_after } };
    const index = rows.findIndex((item) => item.date > expires);
    rows.splice(index < 0 ? rows.length : index, 0, row);
  }
  return rows;
}

/** Quanto la riga muove le minus: + nuove, − usate o scadute. */
export function lossMove(row: RegisterRow) {
  if (row.kind === "expiry") return -Number(row.bucket.amount);
  return cents(row.event.generated - row.event.used);
}

export function balanceAfter(row: RegisterRow) {
  return row.kind === "expiry" ? row.bucket.balance_after : row.event.balance_after;
}

const SETTLEMENT_STATES: Record<TaxSettlement["status"], string> = { booked: "Contabilizzata", pending: "Da addebitare", suspended: "Sospesa" };

export function settlementKind(settlement: TaxSettlement) {
  if (settlement.inline) return "Ritenuta nell'operazione";
  return settlement.kind === "diverse" ? "Capital gain" : "Redditi di capitale";
}

/** Lo stato di un'imposta come pillola: l'addebito nell'operazione è grigio. */
export function settlementTone(settlement: TaxSettlement) {
  if (settlement.inline) return "neutral" as const;
  return settlement.status === "booked" ? "measured" as const : settlement.status === "pending" ? "estimate" as const : "loss" as const;
}

export function settlementStateLabel(settlement: TaxSettlement) {
  return settlement.inline ? "Nell'operazione" : SETTLEMENT_STATES[settlement.status];
}

/** La riga dell'anno, anche quando nel registro non c'è nulla: tutto a zero. */
export function yearOf(ledger: TaxLedgerData, year: number): TaxYear {
  return ledger.years?.find((item) => item.year === year) ?? {
    year, withheld: 0, capital: 0, capital_gain: 0, suspended: 0, pending: 0, count: 0, used: 0, offsetting_gains: 0, total: 0, avoided: 0
  };
}

export function lastReading(workspace: TaxWorkspace) {
  const readings = workspace.wallet.snapshots.filter((item) => item.as_of <= workspace.state.as_of);
  return readings.length ? readings[readings.length - 1] : null;
}

export const readingTotal = (buckets: LossBucket[]) => cents(buckets.reduce((sum, bucket) => sum + Number(bucket.amount), 0));

/** Che cosa fa la plus o la minus di una posizione allo zainetto. */
export function positionEffect(position: TaxPosition, suggested: boolean): { label: string; tone: "measured" | "estimate" | "neutral" | "loss" } {
  const profile = position.profile;
  if (profile.kind === "unsupported") return { label: "Profilo da classificare", tone: "loss" };
  const latent = position.latent_result_eur ?? 0;
  if (profile.kind === "fund" && latent > 0) return { label: "Reddito di capitale: non compensa", tone: "neutral" };
  if (latent < 0) return suggested ? { label: "Crea minus · profilo da confermare", tone: "estimate" } : { label: "Crea minus", tone: "measured" };
  if (suggested) return { label: "Compensa · profilo da confermare", tone: "estimate" };
  if (Number(profile.rate) < 26) return { label: `Compensa al ${(GOVERNMENT_WEIGHT * 100).toLocaleString("it-IT", { maximumFractionDigits: 2 })} %`, tone: "measured" };
  return { label: "Compensa le minus", tone: "measured" };
}

export const instrumentTag = (type: string | null | undefined) => ({
  stock: "Azione", etf: "ETF", fund: "Fondo", bond: "Obbl.", certificate: "Cert.", etc: "ETC", commodity: "ETC"
} as Record<string, string>)[type ?? ""] ?? (type ? type.toUpperCase() : "");
