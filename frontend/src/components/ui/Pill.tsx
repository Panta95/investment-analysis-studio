import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { priceStatusRows } from "../../lib/priceTime";
import type { PricesAsOf } from "../../types/wealth";
import { usePopover } from "./usePopover";

export type PillTone = "measured" | "estimate" | "loss" | "neutral" | "info";

/** Una pillola di stato: un pallino e due o tre parole, col colore che dice il tipo. */
export function Pill({ tone = "neutral", children, plain = false, title }: {
  tone?: PillTone;
  children: ReactNode;
  /** Senza pallino: un'etichetta (es. "Intermediario") più che uno stato. */
  plain?: boolean;
  title?: string;
}) {
  return <span className={`pill pill-${tone}${plain ? " pill-plain" : ""}`} title={title}>{children}</span>;
}

/**
 * A che prezzi è valorizzato quello che vedi, in una pillola: verde se è tutto
 * allineato, ambra se qualcosa resta indietro. Il dettaglio (data, tipo, fonti,
 * ultimo controllo, cambi, prezzi fermi) si apre al clic.
 */
export function PricesPill({ asOf }: { asOf?: PricesAsOf | null }) {
  const { open, toggle, rootRef } = usePopover<HTMLDivElement>();
  if (!asOf) return null;
  const rows = priceStatusRows(asOf);
  const warn = rows.some((row) => row.tone === "warn");
  const head = rows[0]?.value ?? "";
  return <div className="popover-root" ref={rootRef}>
    <button type="button" className={`pill pill-button pill-${warn ? "estimate" : "measured"}`}
      aria-haspopup="true" aria-expanded={open} onClick={toggle}
      aria-label={`Aggiornamento dei prezzi: ${head}${warn ? ", qualcosa resta indietro" : ""}`}>
      Prezzi {head.replace(/^chiusura del /, "al ")}
    </button>
    {open ? <div className="popover prices-popover">
      <dl className="prices-status" aria-label="Aggiornamento dei prezzi">
        {rows.map((row) => <div key={row.label} className={row.tone === "warn" ? "prices-status-warn" : undefined}>
          <dt>{row.label}</dt>
          <dd>{row.links?.length
            ? row.links.map((link, index) => <span key={link.to}>{index ? " · " : ""}<Link to={link.to}>{link.label}</Link></span>)
            : row.value}</dd>
        </div>)}
      </dl>
    </div> : null}
  </div>;
}
