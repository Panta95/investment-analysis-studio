import { formatCurrency, formatWeight } from "../../lib/format";
import type { StackPart } from "./StackBar";

/**
 * Una ciambella con l'elenco accanto: dove sta un totale (liquidità e
 * portafogli). Al centro il totale; le parti negative o nulle non si disegnano.
 */
export default function Donut({ parts, label, center, amounts = true }: {
  parts: StackPart[];
  label: string;
  center?: { value: string; caption: string };
  /** Senza importi (un modello a percentuali): solo la quota di ogni parte. */
  amounts?: boolean;
}) {
  const shown = parts.filter((part) => part.value > 0);
  const total = shown.reduce((sum, part) => sum + part.value, 0);
  const radius = 54;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;
  return <div className="donut-wrap">
    <svg viewBox="0 0 150 150" width="150" height="150" role="img"
      aria-label={`${label}: ${shown.map((part) => `${part.label} ${formatWeight((part.value / total) * 100)}`).join(", ")}`}>
      <circle cx="75" cy="75" r={radius} fill="none" stroke="var(--track)" strokeWidth="18" />
      {total > 0 ? shown.map((part) => {
        const length = (part.value / total) * circumference;
        const gap = shown.length > 1 ? Math.min(2, length / 3) : 0;
        const segment = <circle key={part.key} cx="75" cy="75" r={radius} fill="none" stroke={part.color} strokeWidth="18"
          strokeDasharray={`${Math.max(length - gap, 0)} ${circumference}`} strokeDashoffset={-offset}
          transform="rotate(-90 75 75)" />;
        offset += length;
        return segment;
      }) : null}
      {center ? <>
        <text x="75" y="72" textAnchor="middle" className="donut-center-value">{center.value}</text>
        <text x="75" y="90" textAnchor="middle" className="donut-center-caption">{center.caption}</text>
      </> : null}
    </svg>
    <ul className="alloc-list">
      {parts.map((part) => <li key={part.key}>
        <i className="legend-dot" style={{ background: part.color }} />
        <span>{part.label}</span>
        <span className="figure">{total > 0 ? formatWeight((Math.max(part.value, 0) / total) * 100) : "n.d."}</span>
        {amounts ? <span className="figure muted">{formatCurrency(part.value)}</span> : null}
      </li>)}
    </ul>
  </div>;
}
