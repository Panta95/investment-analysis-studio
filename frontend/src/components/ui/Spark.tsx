import { useId } from "react";

/**
 * Una serie disegnata senza assi: l'andamento sotto una cifra (area) o in una
 * riga di tabella (linea). Non si legge al giorno: per quello c'è il grafico
 * dell'andamento. Il colore segue il segno della variazione nel periodo.
 */
export default function Spark({ values, height = 40, area = false, label }: {
  values: number[];
  height?: number;
  area?: boolean;
  label?: string;
}) {
  const gradient = useId();
  const clean = values.filter((value) => Number.isFinite(value));
  if (clean.length < 2) return <div className="spark spark-empty" style={{ height }} aria-hidden="true" />;
  const width = 300;
  const min = Math.min(...clean);
  const max = Math.max(...clean);
  const span = max - min || Math.abs(max) || 1;
  const pad = area ? 6 : 2;
  const points = clean.map((value, index) => [
    (index / (clean.length - 1)) * width,
    pad + (1 - (value - min) / span) * (height - pad * 2)
  ]);
  const line = points.map(([x, y], index) => `${index ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join(" ");
  const color = clean[clean.length - 1] >= clean[0] ? "var(--gain)" : "var(--loss)";
  return <svg className={area ? "spark spark-area" : "spark"} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none"
    width="100%" height={height} role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
    {area ? <>
      <defs>
        <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.22" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={`${line} L${width} ${height} L0 ${height} Z`} fill={`url(#${gradient})`} />
    </> : null}
    <path d={line} fill="none" stroke={color} strokeWidth={area ? 2 : 1.5} vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
  </svg>;
}
