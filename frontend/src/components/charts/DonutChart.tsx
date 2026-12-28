import { useState } from "react";

import { formatWeight } from "../../lib/format";
import type { ExposureItem } from "../ExposureList";
import { buildSlices, coveredWeight, HOLDINGS_UNIT } from "./donutSlices";
import type { CountUnit } from "./donutSlices";

export default function DonutChart({
  title,
  items,
  coveragePct,
  maxSlices = 6,
  colorByLabel,
  unit = HOLDINGS_UNIT,
  centerLabel = "coperto",
  emptyMessage = "Nessun dato classificabile."
}: {
  title: string;
  items: ExposureItem[];
  coveragePct?: number | null;
  maxSlices?: number;
  colorByLabel?: Record<string, string>;
  /** Cosa conta il numero accanto al peso: titoli, oppure fondi. */
  unit?: CountUnit;
  /** Cosa dice la percentuale al centro. Il donut e' nato per il look-through dei fondi,
   *  dove quella parola e' "coperto" (la quota di portafoglio che si riesce a guardare
   *  dentro). Su una torta di spese "coperto" non significa niente, e chi legge si chiede
   *  cosa non sia coperto. */
  centerLabel?: string;
  /** Cosa dire quando non c'e' niente da disegnare. Il default parla di
   *  classificazione (giusto per le holdings); una torta di spese vuota deve
   *  invece dire che non ci sono uscite, e cosa fare per vederle. */
  emptyMessage?: string;
}) {
  const [hovered, setHovered] = useState<number | null>(null);
  const slices = buildSlices(items, coveragePct, maxSlices, colorByLabel, unit);
  const total = slices.reduce((sum, slice) => sum + slice.weight, 0);

  if (!slices.length || total <= 0) {
    return (
      <div className="snapshot-exposure-block">
        <h3>{title}</h3>
        <p className="muted-paragraph">{emptyMessage}</p>
      </div>
    );
  }

  const size = 220;
  const center = size / 2;
  const outerRadius = 96;
  const innerRadius = 60;
  const active = hovered == null ? null : slices[hovered];

  let angle = -90;
  const arcs = slices.map((slice) => {
    const sweep = (slice.weight / total) * 360;
    const arc = { slice, startAngle: angle, endAngle: angle + sweep };
    angle += sweep;
    return arc;
  });

  return (
    <div className="snapshot-exposure-block">
      <h3>{title}</h3>
      <div className="donut-chart">
        <svg viewBox={`0 0 ${size} ${size}`} role="img" aria-label={title}>
          {arcs.map(({ slice, startAngle, endAngle }, index) => (
            <path
              key={slice.label}
              className="donut-slice"
              d={arcPath(center, center, outerRadius, innerRadius, startAngle, endAngle)}
              style={{ fill: slice.color }}
              opacity={hovered == null || hovered === index ? 1 : 0.35}
              onMouseEnter={() => setHovered(index)}
              onMouseLeave={() => setHovered(null)}
            />
          ))}
          <text className="donut-center" x={center} y={center - 2} textAnchor="middle">
            {formatWeight(active ? active.weight : coveredWeight(slices))}
          </text>
          <text className="donut-center-label" x={center} y={center + 16} textAnchor="middle">
            {active ? truncate(active.label) : centerLabel}
          </text>
        </svg>
        <div className="chart-legend donut-legend">
          {slices.map((slice, index) => (
            <span
              className="legend-item"
              key={slice.label}
              onMouseEnter={() => setHovered(index)}
              onMouseLeave={() => setHovered(null)}
            >
              <span className="legend-dot" style={{ background: slice.color }} />
              {slice.label} <strong>{formatWeight(slice.weight)}</strong>
              {slice.detail ? <em className="legend-detail">{slice.detail}</em> : null}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}

/** Corona circolare fra due angoli, in gradi, con lo zero alle ore 12. */
function arcPath(
  cx: number,
  cy: number,
  outerRadius: number,
  innerRadius: number,
  startAngle: number,
  endAngle: number
) {
  const sweep = endAngle - startAngle;
  // Un solo spicchio al 100%: due archi da 180 gradi, perche' un arco che torna
  // al punto di partenza e' degenere e non verrebbe disegnato.
  if (sweep >= 359.99) {
    const half = startAngle + 180;
    return [
      ring(cx, cy, outerRadius, innerRadius, startAngle, half),
      ring(cx, cy, outerRadius, innerRadius, half, startAngle + 359.999)
    ].join(" ");
  }
  return ring(cx, cy, outerRadius, innerRadius, startAngle, endAngle);
}

function ring(
  cx: number,
  cy: number,
  outerRadius: number,
  innerRadius: number,
  startAngle: number,
  endAngle: number
) {
  const largeArc = endAngle - startAngle > 180 ? 1 : 0;
  const outerStart = polar(cx, cy, outerRadius, startAngle);
  const outerEnd = polar(cx, cy, outerRadius, endAngle);
  const innerEnd = polar(cx, cy, innerRadius, endAngle);
  const innerStart = polar(cx, cy, innerRadius, startAngle);

  return [
    `M${outerStart.x},${outerStart.y}`,
    `A${outerRadius},${outerRadius} 0 ${largeArc} 1 ${outerEnd.x},${outerEnd.y}`,
    `L${innerEnd.x},${innerEnd.y}`,
    `A${innerRadius},${innerRadius} 0 ${largeArc} 0 ${innerStart.x},${innerStart.y}`,
    "Z"
  ].join(" ");
}

function polar(cx: number, cy: number, radius: number, degrees: number) {
  const radians = (degrees * Math.PI) / 180;
  return {
    x: Number((cx + radius * Math.cos(radians)).toFixed(2)),
    y: Number((cy + radius * Math.sin(radians)).toFixed(2))
  };
}

function truncate(label: string) {
  return label.length > 18 ? `${label.slice(0, 17)}…` : label;
}
