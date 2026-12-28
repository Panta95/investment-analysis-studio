import type { ImportRow } from "../api/brokerImports";

// Oldest first, as the commit records them: rows without a date come first,
// because they still need one; same-day rows follow the execution time.
const sortKey = (row: ImportRow) => [
  row.payload.trade_date ?? row.source.trade_date ?? "",
  row.source.execution_time ?? "",
  row.payload.type === "buy" ? "0" : "1",
];

export function chronological(rows: ImportRow[]): ImportRow[] {
  const keys = new Map(rows.map(row => [row, sortKey(row)]));
  return [...rows].sort((a, b) => {
    const [x, y] = [keys.get(a)!, keys.get(b)!];
    for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return x[i] < y[i] ? -1 : 1;
    return 0;
  });
}

const clock = (time?: string) => time?.slice(0, 8) ?? "";

// What tells two fills apart, readable without opening the row: the fill
// reference and its time, or for an aggregated order its reference and span.
export function executionLabel(row: ImportRow): string {
  const parts = row.source.order_executions;
  if (parts?.length) {
    const times = parts.map(p => clock(p.execution_time)).filter(Boolean).sort();
    const span = times.length ? ` ore ${times[0]}${times.at(-1) !== times[0] ? `–${times.at(-1)}` : ""}` : "";
    return `Ordine ${row.source.broker_order ?? "—"} · ${parts.length} eseguiti${span}`;
  }
  const time = clock(row.source.execution_time);
  return [row.source.broker_id ? `Eseguito ${row.source.broker_id}` : "", time ? `ore ${time}` : ""].filter(Boolean).join(" · ");
}
