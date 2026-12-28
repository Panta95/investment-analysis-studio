import type { ReactNode } from "react";

import { Pill } from "../../components/ui/Pill";
import { distinct, tone } from "./model";

/** Un pannello chiuso: il dettaglio tecnico sotto la lettura in chiaro. */
export function Fold({ title, aside, children, label }: { title: ReactNode; aside?: ReactNode; children: ReactNode; label?: string }) {
  return <details className="card fold" aria-label={label}>
    <summary><h2>{title}</h2>{aside ? <span className="fold-aside">{aside}</span> : null}</summary>
    <div className="fold-body">{children}</div>
  </details>;
}

/** Diversa da zero se l'intervallo al 95 % non comprende lo zero. */
export function Certainty({ low, high }: { low: number | null | undefined; high: number | null | undefined }) {
  if (low == null || high == null) return <Pill tone="neutral">n.d.</Pill>;
  return distinct(low, high) ? <Pill tone="measured">diversa da zero</Pill> : <Pill tone="estimate">compatibile con zero</Pill>;
}

interface DivergingRow {
  key: string;
  label: ReactNode;
  sub?: ReactNode;
  value: number;
  color?: string;
  total?: boolean;
}

/** Barre centrate sullo zero, una per voce, con la riga della somma. */
export function DivergingRows({ rows, format, label }: { rows: DivergingRow[]; format: (value: number) => string; label: string }) {
  const scale = Math.max(...rows.map((row) => Math.abs(row.value)), 1e-9) * 1.05;
  return <div className="contrib-list fa-diverging" role="list" aria-label={label}>
    {rows.map((row) => {
      const width = Math.abs(row.value) / scale * 50;
      return <div className={row.total ? "contrib-row contrib-total" : "contrib-row"} role="listitem" key={row.key}>
        <span className="contrib-name">{row.label}{row.sub ? <span className="sub">{row.sub}</span> : null}</span>
        {row.total ? <span /> : <span className="contrib-bar" aria-hidden="true"><span className={row.value >= 0 ? "contrib-gain" : "contrib-loss"}
          style={{ left: row.value >= 0 ? "50%" : `${50 - width}%`, width: `${width}%`, ...(row.color ? { background: row.color } : {}) }} /></span>}
        <span className={`figure ${tone(row.value)}`}>{format(row.value)}</span>
      </div>;
    })}
  </div>;
}
