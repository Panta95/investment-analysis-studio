import { formatCurrency, formatWeight } from "../lib/format";

/** Una voce di una composizione: quanto pesa sul totale, ed eventualmente quanto vale. */
export interface ShareItem {
  key: string; label: string;
  /** Percentuale sul totale; null se la voce non si puo' pesare (manca il prezzo). */
  pct: number | null;
  value?: number | null; detail?: string;
  /** Una voce che ne raccoglie altre, come una categoria; `depth` dice quanto e' dentro. */
  group?: boolean; depth?: number;
  /** La percentuale nella voce che la contiene, con la sua etichetta ("della categoria"). */
  share?: number | null; shareLabel?: string;
  tone?: "cash" | "free";
}

/**
 * Le barre di una composizione, lunghe quanto il peso sul totale: come in ExposureList,
 * non rapportate alla voce piu' grande, cosi' il 40% sembra il 40% e non "tutto".
 * Una voce interna rientra a sinistra e a destra; la barra resta sulla scala del totale.
 */
export default function ShareBars({ items, label }: { items: ShareItem[]; label: string }) {
  return <div className="exposure-list share-bars" role="list" aria-label={label}>
    {items.map(item => {
      const width = item.pct == null || item.pct <= 0 ? "0%" : `${Math.min(Math.max(item.pct, 0.6), 100).toFixed(2)}%`;
      const indent = item.depth ? `${item.depth * 1.1}rem` : undefined;
      return <div role="listitem" key={item.key} className={`exposure-item share-bar${item.group ? " is-group" : ""}${item.depth ? " is-nested" : ""}${item.tone ? ` is-${item.tone}` : ""}`}>
        <div style={indent ? { paddingLeft: indent, paddingRight: indent } : undefined}>
          <span>{item.label}{item.detail ? <small> · {item.detail}</small> : null}</span>
          <span>
            {item.value !== undefined ? <>{item.value == null ? "n.d." : formatCurrency(item.value)} · </> : null}
            {item.share !== undefined ? <span className="share-relative">{item.share == null ? "n.d." : formatWeight(item.share)}{item.shareLabel ? ` ${item.shareLabel}` : ""} · </span> : null}
            <strong title="Sul totale">{item.pct == null ? "n.d." : formatWeight(item.pct)}</strong>
          </span>
        </div>
        <div className="exposure-bar" aria-hidden="true"><span style={{ width }} /></div>
      </div>;
    })}
  </div>;
}
