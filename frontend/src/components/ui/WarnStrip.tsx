import { useState, type ReactNode } from "react";

import Icon from "./Icon";

/**
 * La striscia degli avvisi: una riga sola, il primo avviso in chiaro e gli
 * altri dietro "Vedi". Prende il posto dei paragrafi ambra ripetuti in testa a
 * ogni scheda. Senza avvisi non c'è.
 */
export default function WarnStrip({ items, action, tone = "estimate" }: {
  items: ReactNode[];
  /** Un comando accanto al primo avviso ("Controlla", "Attiva gli addebiti"). */
  action?: ReactNode;
  tone?: "estimate" | "info" | "loss";
}) {
  const [open, setOpen] = useState(false);
  const shown = items.filter((item) => item != null && item !== false && item !== "");
  if (!shown.length) return null;
  const rest = shown.length - 1;
  return <div className={`warn-strip warn-strip-${tone}`} role={tone === "loss" ? "alert" : "status"}>
    <div className="warn-strip-line">
      <Icon name="warn" />
      <div className="warn-strip-text">{shown[0]}</div>
      {action}
      {rest > 0 ? <button type="button" className="link-action" aria-expanded={open} onClick={() => setOpen((current) => !current)}>
        {open ? "Nascondi" : `Vedi ${rest === 1 ? "l'altro avviso" : `altri ${rest} avvisi`}`}
      </button> : null}
    </div>
    {open && rest > 0 ? <ul className="warn-strip-more">{shown.slice(1).map((item, index) => <li key={index}>{item}</li>)}</ul> : null}
  </div>;
}
