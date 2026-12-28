import type { ReactNode } from "react";

/**
 * L'unica griglia per le tessere-statistica (StatTile). Erano quattro wrapper
 * CSS — summary-grid, data-summary-grid, price-readout-grid,
 * snapshot-stats-grid — con quattro respiri diversi per lo stesso concetto:
 * ora il respiro è uno, e le differenze legittime si dicono con le prop.
 */
interface StatGridProps {
  children: ReactNode;
  /** Colonne fisse (le letture di prezzo vanno in coppia); senza, le tessere
   *  si adattano allo spazio disponibile. */
  columns?: 2;
  /** Tessere larghe (le card elevate di analisi/cassa): minimo 210px, non 150px. */
  wide?: boolean;
}

export default function StatGrid({ children, columns, wide }: StatGridProps) {
  const classes = ["stat-grid"];
  if (columns) classes.push(`stat-grid-cols-${columns}`);
  if (wide) classes.push("stat-grid-wide");
  return <div className={classes.join(" ")}>{children}</div>;
}
