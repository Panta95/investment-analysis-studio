import type { ReactNode } from "react";

import { ChartRow, formatAxisDate } from "./chartUtils";

/**
 * Lo sfondo comune dei grafici a indice di data (LineChart, TradeMarkersChart):
 * area del grafico, griglia orizzontale con le etichette dei valori, i due assi e
 * le date in basso. Quel che il grafico disegna in piu' (linea dello zero, valore
 * di riferimento) va in `children`, sopra la griglia e sotto gli assi.
 */
export default function ChartAxes({
  width,
  height,
  margin,
  yTicks,
  yForValue,
  dateTicks,
  xForIndex,
  dateSpanDays,
  children
}: {
  width: number;
  height: number;
  margin: { top: number; right: number; bottom: number; left: number };
  yTicks: { value: number; label: string }[];
  yForValue: (value: number) => number;
  dateTicks: { row: ChartRow; index: number }[];
  xForIndex: (index: number) => number;
  dateSpanDays: number;
  children?: ReactNode;
}) {
  const baselineY = height - margin.bottom;
  return (
    <>
      <rect
        x={margin.left}
        y={margin.top}
        width={width - margin.left - margin.right}
        height={height - margin.top - margin.bottom}
        className="chart-plot"
      />
      {yTicks.map(({ value, label }) => {
        const y = yForValue(value);
        return (
          <g key={`grid-${value}`}>
            <line x1={margin.left} y1={y} x2={width - margin.right} y2={y} className="chart-grid" />
            <text x={margin.left - 10} y={y + 4} className="chart-axis-label" textAnchor="end">
              {label}
            </text>
          </g>
        );
      })}
      {children}
      <line x1={margin.left} y1={baselineY} x2={width - margin.right} y2={baselineY} className="chart-axis" />
      <line x1={margin.left} y1={margin.top} x2={margin.left} y2={baselineY} className="chart-axis" />
      {dateTicks.map(({ row, index }) => {
        const x = xForIndex(index);
        return (
          <g key={`tick-${index}`}>
            <line x1={x} y1={baselineY} x2={x} y2={baselineY + 5} className="chart-tick" />
            <text x={x} y={height - 16} className="chart-axis-label" textAnchor="middle">
              {formatAxisDate(String(row.date ?? ""), dateSpanDays)}
            </text>
          </g>
        );
      })}
    </>
  );
}
