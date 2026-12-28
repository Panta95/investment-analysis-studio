import type { ImportOrderGroup, ImportPreview, ImportRow, ImportStatus } from "../../api/brokerImports";
import type { PillTone } from "../../components/ui/Pill";

/** Lo stato di una riga in una pillola: parola e colore. */
export const STATUS: Record<ImportStatus, { label: string; tone: PillTone }> = {
  ready: { label: "Pronta", tone: "measured" },
  integration: { label: "Da integrare", tone: "info" },
  incomplete: { label: "Da completare", tone: "estimate" },
  duplicate: { label: "Possibile duplicato", tone: "estimate" },
  missing_transaction: { label: "Operazione eliminata", tone: "loss" },
  imported: { label: "Già registrata", tone: "neutral" },
  already_recorded: { label: "Già registrata", tone: "neutral" },
  merged: { label: "Unita", tone: "neutral" },
  excluded: { label: "Esclusa", tone: "neutral" },
  ignored: { label: "Ignorata", tone: "neutral" },
};

/** Le righe che si possono registrare: le sole selezionabili. */
export const actionable = (row: ImportRow) => row.status === "ready" || row.status === "integration";
/** Le righe che chiedono ancora qualcosa prima di chiudere la bozza. */
export const needsWork = (row: ImportRow) => !["imported", "already_recorded", "merged", "excluded", "ignored"].includes(row.status);
/** Righe su cui non si torna: si leggono soltanto. */
export const closed = (row: ImportRow) => ["merged", "imported", "already_recorded", "excluded", "ignored", "missing_transaction"].includes(row.status);

export type FilterKey = "work" | "ready" | "integration" | "incomplete" | "duplicate" | "imported" | "merged" | "excluded" | "ignored" | "all";

/** I filtri a pillole, a gruppi: da lavorare, i quattro stati aperti, i tre chiusi, tutte. */
export const FILTER_GROUPS: { key: FilterKey; label: string }[][] = [
  [{ key: "work", label: "Da lavorare" }],
  [{ key: "ready", label: "Pronte" }, { key: "integration", label: "Da integrare" }, { key: "incomplete", label: "Da completare" }, { key: "duplicate", label: "Possibili duplicati" }],
  [{ key: "imported", label: "Già registrate" }, { key: "merged", label: "Unite" }, { key: "excluded", label: "Escluse" }, { key: "ignored", label: "Ignorate" }],
  [{ key: "all", label: "Tutte" }],
];

export function matchesFilter(row: ImportRow, filter: FilterKey): boolean {
  if (filter === "all") return true;
  if (filter === "work") return needsWork(row);
  if (filter === "imported") return row.status === "imported" || row.status === "already_recorded";
  return row.status === filter;
}

const executionNumber = new Intl.NumberFormat("it-IT", { maximumFractionDigits: 8 });
export const formatExecutionNumber = (value: number | null | undefined) => value == null ? "—" : executionNumber.format(value);

/**
 * Il movimento della liquidità di una riga, con il segno: quello calcolato se la
 * riga è valida, altrimenti il totale del documento (che non ha segno: lo dà il tipo).
 * Per un'integrazione conta solo la differenza con l'operazione registrata.
 */
export function rowCash(row: ImportRow): { value: number | null; estimated: boolean; currency: string } {
  // Regolata in valuta: il movimento è sulla sezione in quella valuta.
  const currency = row.cash_currency ?? row.payload.settlement_currency ?? "EUR";
  if (row.status === "integration" && row.cash_change != null) return { value: row.cash_change, estimated: false, currency };
  if (row.cash_amount != null) return { value: row.cash_amount, estimated: false, currency };
  if (row.source.total == null) return { value: null, estimated: true, currency };
  const type = row.payload.type ?? row.source.type;
  return { value: type === "buy" ? -row.source.total : row.source.total, estimated: true, currency };
}

/** La variazione di liquidità di più righe, una somma per valuta: «-1.200,00 € · +120,31 USD». */
export function cashByCurrency(rows: ImportRow[]): { currency: string; value: number }[] {
  const totals = new Map<string, number>();
  for (const row of rows) {
    const currency = row.cash_currency ?? "EUR";
    totals.set(currency, (totals.get(currency) ?? 0) + (row.cash_change ?? 0));
  }
  if (!totals.size) totals.set("EUR", 0);
  return [...totals].map(([currency, value]) => ({ currency, value })).sort((a, b) => a.currency === "EUR" ? -1 : b.currency === "EUR" ? 1 : a.currency.localeCompare(b.currency));
}

/** Da dove viene la riga, in breve: "Excel · riga 12", "PDF · nome.pdf", "PDF + Excel · riga 15". */
export function rowSource(row: ImportRow): string {
  if (row.source.order_executions?.length) {
    return `${row.source.order_executions.length} contabili PDF · ordine ${row.source.broker_order ?? "—"}`;
  }
  const kinds = new Set(row.origins.map((origin) => origin.filename.toLowerCase().endsWith(".pdf") ? "PDF" : "Excel"));
  const excel = row.origins.find((origin) => !origin.filename.toLowerCase().endsWith(".pdf"));
  const pdf = row.origins.find((origin) => origin.filename.toLowerCase().endsWith(".pdf"));
  if (kinds.size > 1) return `PDF + Excel · ${excel?.locator ?? ""}`;
  if (excel) return `Excel · ${excel.locator}`;
  if (pdf) return `PDF · ${pdf.filename}`;
  return row.source.source_kind === "pdf" ? "PDF" : "Excel";
}

/** Perché la riga è nel suo stato, in una riga sotto la pillola. */
export function rowReason(row: ImportRow, batchId: string): string | null {
  switch (row.status) {
    case "incomplete": return row.errors[0] ?? null;
    case "duplicate":
      if (row.candidates.length) return "Simile a un'operazione già registrata";
      return row.draft_matches.some((match) => match.batch_id === batchId) ? "Simile a un'altra riga di questa bozza" : "Simile a una riga di un'altra bozza";
    case "integration": return "Aggiorna un'operazione registrata";
    case "missing_transaction": return "L'operazione collegata non c'è più";
    case "excluded": return row.source.excluded ?? null;
    case "ignored": return "Giro interno fra depositi, ignorato per scelta del portafoglio";
    default: return null;
  }
}

/** Il gruppo d'ordine di ogni riga che ne fa parte. */
export function groupsByRow(preview: ImportPreview): Map<string, ImportOrderGroup> {
  const result = new Map<string, ImportOrderGroup>();
  for (const group of preview.orders) for (const id of group.row_ids) result.set(id, group);
  return result;
}

/** Quante righe ha letto ogni documento: tante quante ne citano l'origine. */
export function rowsPerDocument(preview: ImportPreview): Map<string, number> {
  const result = new Map<string, number>();
  for (const row of preview.rows) {
    if (row.merged_into) continue;
    for (const id of new Set(row.origins.map((origin) => origin.document_id))) result.set(id, (result.get(id) ?? 0) + 1);
  }
  return result;
}

/** Un ISIN della bozza senza scheda nella valuta del documento. */
export interface MissingCard { isin: string; currency: string; name: string; rows: number }

/**
 * Gli ISIN che tengono righe «Da completare» perché manca la scheda: uno per
 * ISIN e valuta (la scheda è per valuta), nell'ordine della prima riga.
 * Le righe chiuse e quelle Zurich (scelte per denominazione) non contano.
 */
export function missingCards(rows: ImportRow[]): MissingCard[] {
  const result = new Map<string, MissingCard>();
  for (const row of rows) {
    const isin = row.source.isin?.trim().toUpperCase();
    if (!isin || row.source.instrument_key || row.cards.length || closed(row)) continue;
    const currency = (row.source.currency || "EUR").toUpperCase();
    const key = `${isin}:${currency}`;
    const found = result.get(key);
    if (found) { found.rows += 1; if (!found.name && row.source.name) found.name = row.source.name; }
    else result.set(key, { isin, currency, name: row.source.name || "", rows: 1 });
  }
  return [...result.values()];
}
