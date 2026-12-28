import { useEffect, useRef, useState, type ReactNode } from "react";

import { axisDecimalsForTicks, buildNiceScale, chartDateSpanDays, dateTickCount, formatAxisDate, pickTicks } from "./chartUtils";

interface TimeSeries {
  key: string;
  values: (number | null)[];
  color: string;
  dashed?: boolean;
  width?: number;
}

interface TimeReference {
  value: number;
  label: string;
}

const M = { l: 58, r: 14, t: 12, b: 26 };

/** Larghezza del contenitore, per disegnare l'SVG ai pixel veri (testi leggibili). */
function useWidth(initial = 880) {
  const host = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(initial);
  useEffect(() => {
    if (!host.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => setWidth(Math.max(280, entries[0].contentRect.width)));
    observer.observe(host.current);
    return () => observer.disconnect();
  }, []);
  return { host, width };
}

function nearestIndex(event: React.PointerEvent<SVGSVGElement>, width: number, count: number) {
  const rect = event.currentTarget.getBoundingClientRect();
  const px = (event.clientX - rect.left) * width / rect.width;
  const ratio = (px - M.l) / (width - M.l - M.r);
  return Math.max(0, Math.min(count - 1, Math.round(ratio * (count - 1))));
}

function DateAxis({ dates, x, height }: { dates: string[]; x: (index: number) => number; height: number }) {
  const span = chartDateSpanDays(dates.map((date) => ({ date })));
  const ticks = pickTicks(dates, Math.min(dateTickCount(span, dates.length), 8));
  return <>{ticks.map(({ row, index }, i) => <text key={row} x={x(index)} y={height - 6}
    textAnchor={i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle"}>{formatAxisDate(row, span)}</text>)}</>;
}

/** Contenitore, riga di lettura, area del disegno e griglia orizzontale: comuni ai due grafici. */
function PlotFrame({ host, width, height, label, readout, shown, ticks, y, format, onPointerMove, onPointerLeave, children }: {
  host: React.RefObject<HTMLDivElement | null>;
  width: number;
  height: number;
  label: string;
  readout?: (index: number) => ReactNode;
  shown: number;
  ticks: number[];
  y: (value: number) => number;
  format: (value: number, decimals: number) => string;
  onPointerMove: (event: React.PointerEvent<SVGSVGElement>) => void;
  onPointerLeave: () => void;
  children: ReactNode;
}) {
  const decimals = axisDecimalsForTicks(ticks);
  return <div className="time-chart" ref={host}>
    {readout ? <div className="time-chart-readout" aria-live="polite">{readout(shown)}</div> : null}
    <svg viewBox={`0 0 ${width} ${height}`} height={height} role="img" aria-label={label}
      onPointerMove={onPointerMove} onPointerLeave={onPointerLeave}>
      <rect x={M.l} y={M.t} width={width - M.l - M.r} height={height - M.t - M.b} className="time-chart-plot" />
      {ticks.map((tick) => <g key={tick}>
        <line x1={M.l} x2={width - M.r} y1={y(tick)} y2={y(tick)} className="time-chart-grid" />
        <text x={M.l - 8} y={y(tick) + 4} textAnchor="end">{format(tick, decimals)}</text>
      </g>)}
      {children}
    </svg>
  </div>;
}

/**
 * Linee nel tempo con, se serve, l'intervallo come fascia e i valori di
 * riferimento (la stima dell'intero periodo, "come il benchmark"). Sopra il
 * grafico la riga di lettura del giorno sotto il mouse (o dell'ultimo).
 */
export function TimeChart({ dates, series, band, refs = [], zero = false, include = [], format, readout, height = 260, label }: {
  dates: string[];
  series: TimeSeries[];
  band?: { lo: (number | null)[]; hi: (number | null)[]; color: string };
  refs?: TimeReference[];
  zero?: boolean;
  /** Valori che la scala deve comprendere anche se nessuna serie li tocca. */
  include?: number[];
  /** Le tacche dell'asse; `decimals` è quanto basta a distinguerle. */
  format: (value: number, decimals: number) => string;
  readout?: (index: number) => ReactNode;
  height?: number;
  label: string;
}) {
  const { host, width } = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const finite = (values: (number | null)[]) => values.filter((value): value is number => value != null && Number.isFinite(value));
  const values = [
    ...series.flatMap((item) => finite(item.values)),
    ...(band ? [...finite(band.lo), ...finite(band.hi)] : []),
    ...refs.map((item) => item.value), ...include, ...(zero ? [0] : []),
  ];
  if (!dates.length || !values.length) return <div className="empty-chart">Nessun valore disponibile.</div>;
  const scale = buildNiceScale({ values, targetTickCount: 5, anchor: zero ? 0 : undefined });
  const lo = scale.min, hi = scale.max === scale.min ? scale.min + 1 : scale.max;
  const x = (index: number) => M.l + (dates.length <= 1 ? 0 : index / (dates.length - 1)) * (width - M.l - M.r);
  const y = (value: number) => M.t + (1 - (value - lo) / (hi - lo)) * (height - M.t - M.b);
  const path = (list: (number | null)[]) => {
    let out = "", pen = false;
    list.forEach((value, index) => {
      if (value == null || !Number.isFinite(value)) { pen = false; return; }
      out += `${pen ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`;
      pen = true;
    });
    return out;
  };
  const area = band ? (() => {
    const points = band.lo.map((value, index) => value != null && band.hi[index] != null ? index : -1).filter((index) => index >= 0);
    if (points.length < 2) return "";
    return points.map((index, i) => `${i ? "L" : "M"}${x(index).toFixed(1)},${y(band.hi[index]!).toFixed(1)}`).join("")
      + [...points].reverse().map((index) => `L${x(index).toFixed(1)},${y(band.lo[index]!).toFixed(1)}`).join("") + "Z";
  })() : "";
  const shown = hover ?? dates.length - 1;
  return <PlotFrame host={host} width={width} height={height} label={label} readout={readout} shown={shown}
    ticks={scale.ticks} y={y} format={format}
    onPointerMove={(event) => setHover(nearestIndex(event, width, dates.length))} onPointerLeave={() => setHover(null)}>
      <DateAxis dates={dates} x={x} height={height} />
      {area ? <path d={area} className="time-chart-band" style={{ fill: band!.color }} /> : null}
      {zero ? <line x1={M.l} x2={width - M.r} y1={y(0)} y2={y(0)} className="time-chart-zero" /> : null}
      {refs.map((item) => <g key={item.label}>
        <line x1={M.l} x2={width - M.r} y1={y(item.value)} y2={y(item.value)} className="time-chart-ref" />
        <text x={width - M.r - 4} y={y(item.value) - 5} textAnchor="end" className="time-chart-ref-label">{item.label}</text>
      </g>)}
      {series.map((item) => <path key={item.key} d={path(item.values)} fill="none" stroke={item.color}
        strokeWidth={item.width ?? 1.8} strokeDasharray={item.dashed ? "5 4" : undefined} strokeLinejoin="round" />)}
      {hover != null ? <line x1={x(hover)} x2={x(hover)} y1={M.t} y2={height - M.b} className="time-chart-guide" /> : null}
  </PlotFrame>;
}

/** Una barra per periodo, centrata sullo zero; quelle segnalate in ambra (es. i mesi influenti). */
export function PeriodBars({ dates, values, flagged, format, readout, height = 200, label }: {
  dates: string[];
  values: number[];
  flagged?: (index: number) => boolean;
  format: (value: number, decimals: number) => string;
  readout?: (index: number) => ReactNode;
  height?: number;
  label: string;
}) {
  const { host, width } = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  if (!dates.length) return <div className="empty-chart">Nessun valore disponibile.</div>;
  const scale = buildNiceScale({ values: [...values, 0], targetTickCount: 5, anchor: 0 });
  const lo = scale.min, hi = scale.max === scale.min ? scale.min + 1 : scale.max;
  const step = (width - M.l - M.r) / dates.length;
  const x = (index: number) => M.l + index * step;
  const y = (value: number) => M.t + (1 - (value - lo) / (hi - lo)) * (height - M.t - M.b);
  const shown = hover ?? dates.length - 1;
  return <PlotFrame host={host} width={width} height={height} label={label} readout={readout} shown={shown}
    ticks={scale.ticks} y={y} format={format}
    onPointerMove={(event) => {
      const rect = event.currentTarget.getBoundingClientRect();
      const px = (event.clientX - rect.left) * width / rect.width;
      setHover(Math.max(0, Math.min(dates.length - 1, Math.floor((px - M.l) / step))));
    }} onPointerLeave={() => setHover(null)}>
      <DateAxis dates={dates} x={(index) => x(index) + step / 2} height={height} />
      {values.map((value, index) => <rect key={dates[index]} x={x(index) + step * 0.15} width={Math.max(1, step * 0.7)}
        y={Math.min(y(value), y(0))} height={Math.max(1, Math.abs(y(value) - y(0)))}
        className={flagged?.(index) ? "time-chart-bar is-flagged" : index === hover ? "time-chart-bar is-hover" : "time-chart-bar"} />)}
      <line x1={M.l} x2={width - M.r} y1={y(0)} y2={y(0)} className="time-chart-zero" />
  </PlotFrame>;
}
