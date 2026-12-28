import { useState } from "react";

import { formatWeight } from "../../lib/format";

interface BarItem {
  label: string;
  weight_pct: number;
}

/**
 * Barre orizzontali di una distribuzione (settori, paesi, aree), le prime
 * `shown` e poi tutte a richiesta. La barra più lunga è la voce più pesante.
 */
export default function Bars({ items, empty, shown = 10, label }: {
  items: BarItem[];
  empty: string;
  shown?: number;
  label?: string;
}) {
  const [all, setAll] = useState(false);
  const visible = all ? items : items.slice(0, shown);
  const max = Math.max(...items.map((item) => item.weight_pct), 1);
  if (!items.length) return <p className="empty-state">{empty}</p>;
  return <>
    <div className="bar-list" role="list" aria-label={label}>
      {visible.map((item) => <div key={item.label} className="bar-row" role="listitem">
        <span>{item.label}</span><span className="figure">{formatWeight(item.weight_pct)}</span>
        <span className="track"><span style={{ width: `${Math.min(item.weight_pct / max * 100, 100)}%` }} /></span>
      </div>)}
    </div>
    {items.length > shown ? <button type="button" className="link-action bars-more" onClick={() => setAll((value) => !value)}>
      {all ? `Mostra i primi ${shown}` : `Mostra tutti (${items.length})`}
    </button> : null}
  </>;
}
