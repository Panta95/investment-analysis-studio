import type { ReactNode } from "react";

// Tile riepilogo ricorrente: label piccola + valore grande + dettaglio muted.
// Va dentro una StatGrid. `elevated` usa la card con ombra (metric-card),
// altrimenti un div nudo: la tessera piatta la disegna la griglia via `> div`.
interface StatTileProps {
  label: ReactNode;
  value: ReactNode;
  detail?: ReactNode;
  elevated?: boolean;
  /** Solo con `elevated`: evidenzia la card (metric-card-highlight). */
  highlight?: boolean;
}

export default function StatTile({ label, value, detail, elevated, highlight }: StatTileProps) {
  const body = (
    <>
      <span className="metric-label">{label}</span>
      <strong>{value}</strong>
      {detail != null ? <p>{detail}</p> : null}
    </>
  );
  return elevated ? (
    <article className={highlight ? "metric-card metric-card-highlight" : "metric-card"}>
      {body}
    </article>
  ) : (
    <div>{body}</div>
  );
}
