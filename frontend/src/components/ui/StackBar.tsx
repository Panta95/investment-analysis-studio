import { formatCurrency, formatWeight } from "../../lib/format";

export interface StackPart {
  key: string;
  label: string;
  value: number;
  /** Un colore CSS: un token (var(--chart-1), var(--chart-cash), var(--seq-3)). */
  color: string;
}

/**
 * Due o tre parti di un totale in una barra sola, con la legenda sotto:
 * liquidità e investimenti, vendite, cedole e dividendi. Oltre le tre parti si
 * usano le barre di ShareBars. Le parti negative non si disegnano (una barra a
 * pila non sa dire "meno"): restano nella legenda con il loro importo.
 */
export default function StackBar({ parts, label, legend = "value", thin = false }: {
  parts: StackPart[];
  label: string;
  /** Cosa scrive la legenda accanto al nome: importo, quota o niente. */
  legend?: "value" | "share" | "both" | "none";
  thin?: boolean;
}) {
  const total = parts.reduce((sum, part) => sum + Math.max(part.value, 0), 0);
  return <div className="stack-bar-block">
    <div className={`stack-bar${thin ? " stack-bar-thin" : ""}`} role="img"
      aria-label={`${label}: ${parts.map((part) => `${part.label} ${formatCurrency(part.value)}`).join(", ")}`}>
      {total > 0 ? parts.filter((part) => part.value > 0).map((part) =>
        <span key={part.key} style={{ width: `${(part.value / total) * 100}%`, background: part.color }} />) : null}
    </div>
    {legend !== "none" ? <div className="legend">
      {parts.map((part) => <span key={part.key}>
        <i className="legend-dot" style={{ background: part.color }} />{part.label}
        {legend === "value" || legend === "both" ? <b className="figure">{formatCurrency(part.value)}</b> : null}
        {(legend === "share" || legend === "both") && total > 0 ? <b className="figure">{formatWeight((Math.max(part.value, 0) / total) * 100)}</b> : null}
      </span>)}
    </div> : null}
  </div>;
}
