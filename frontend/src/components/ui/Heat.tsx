import type { ReactNode } from "react";

/** Verde quando due voci si muovono insieme, rosso quando vanno in senso opposto. */
export function heatStyle(value: number): { background: string; color?: string } {
  if (value >= 0.999) return { background: "var(--neutral-soft)" };
  if (value >= 0) return { background: `color-mix(in srgb, var(--measured) ${Math.round(8 + value * 62)}%, transparent)`, color: value > 0.6 ? "#fff" : undefined };
  return { background: `color-mix(in srgb, var(--loss) ${Math.round(Math.min(70, 10 - value * 160))}%, transparent)`, color: value < -0.37 ? "#fff" : undefined };
}

/**
 * Una matrice come mappa di colore: correlazioni, quota in comune fra ETF.
 * `cell` scrive il valore; la diagonale la decide chi chiama.
 */
export function HeatTable({ keys, labels, value, cell, label, onCell, cellLabel, isActive }: {
  keys: string[];
  labels: Record<string, ReactNode>;
  /** Il valore fra 0 e 1 (o fra -1 e 1) che dà il colore; null = cella vuota. */
  value: (row: string, column: string) => number | null;
  cell: (row: string, column: string, value: number | null) => ReactNode;
  label: string;
  /** Se c'è, le celle fuori diagonale diventano pulsanti. */
  onCell?: (row: string, column: string) => void;
  /** Il nome accessibile del pulsante di una cella. */
  cellLabel?: (row: string, column: string) => string;
  isActive?: (row: string, column: string) => boolean;
}) {
  return <div className="table-wrap">
    <table className="heat-table" aria-label={label}>
      <thead><tr><th />{keys.map((key) => <th key={key} scope="col">{labels[key]}</th>)}</tr></thead>
      <tbody>{keys.map((row) => <tr key={row}>
        <th scope="row">{labels[row]}</th>
        {keys.map((column) => {
          const current = value(row, column);
          const content = cell(row, column, current);
          const active = isActive?.(row, column) ?? false;
          return <td key={column} className={active ? "heat-active" : undefined} style={current == null ? undefined : heatStyle(row === column ? 1 : current)}>
            {onCell && row !== column
              ? <button type="button" className="heat-cell-button" aria-pressed={active} aria-label={cellLabel?.(row, column)}
                onClick={() => onCell(row, column)}>{content}</button>
              : content}
          </td>;
        })}
      </tr>)}</tbody>
    </table>
  </div>;
}
