import type { ReactNode } from "react";
import { useState } from "react";

import { formatDate, formatNumber } from "../../lib/format";
import ChartAxes from "./ChartAxes";
import TradeMarkersLayer from "./TradeMarkersLayer";
import {
  ChartRow,
  axisDecimalsForTicks,
  buildNiceScale,
  buildPath,
  chartDateSpanDays,
  dateTickCount,
  pickTicks
} from "./chartUtils";
import { formatAxisNumber } from "./LineChart";
import { ChartMarker } from "./tradeMarkers";
import { tooltipLeftPercent, useIndexedPlot } from "./useChartHover";

/**
 * La quotazione di uno strumento con sopra, marcate, le proprie operazioni.
 *
 * Due linee e un pugno di pallini. La linea piena e' il prezzo; quella tratteggiata
 * e' il prezzo medio di carico, che si muove solo quando si compra e resta ferma in
 * mezzo. Dove il prezzo sta sopra il carico la posizione e' in guadagno: e' l'intero
 * senso del grafico, e si legge senza fare un conto.
 *
 * Il crosshair serve le linee; i pallini hanno un tooltip proprio, perche' la
 * domanda che si fa a un pallino ("quanto avevo messo, e come e' andata?") non e'
 * la stessa che si fa a un giorno qualsiasi.
 */
export default function TradeMarkersChart({
  data,
  priceSeries,
  avgCostSeries,
  markers,
  suffix = "",
  legend,
  reference
}: {
  data: ChartRow[];
  priceSeries: string;
  avgCostSeries: string;
  markers: ChartMarker[];
  suffix?: string;
  /** Una legenda propria al posto di quella standard (null: nessuna). */
  legend?: ReactNode;
  /** Una linea orizzontale di riferimento: il rimborso a 100 di un'obbligazione. */
  reference?: { value: number; label: string };
}) {
  const width = 960;
  const height = 360;
  const margin = { top: 18, right: 24, bottom: 44, left: 58 };
  // Prima di ogni uscita anticipata: gli hook non possono essere condizionali.
  const { plotHeight, xForIndex, svgRef, hoveredIndex, hoveredX, handlers } =
    useIndexedPlot({ width, height, margin, pointCount: data.length });
  const [hoveredMarker, setHoveredMarker] = useState<{
    marker: ChartMarker;
    x: number;
  } | null>(null);

  if (!data.length) {
    return <div className="empty-chart">Nessuna quotazione disponibile.</div>;
  }

  const values: number[] = [];
  if (reference) values.push(reference.value);
  data.forEach((row) => {
    [priceSeries, avgCostSeries].forEach((series) => {
      const value = row[series];
      if (value != null && Number.isFinite(Number(value))) {
        values.push(Number(value));
      }
    });
  });

  if (!values.length) {
    return <div className="empty-chart">Nessun valore disponibile.</div>;
  }

  const scale = buildNiceScale({ values, targetTickCount: 8 });
  const yAxisDecimals = axisDecimalsForTicks(scale.ticks);
  const yForValue = (value: number) =>
    margin.top + ((scale.max - value) / (scale.max - scale.min)) * plotHeight;
  const dates = data.map((row) => String(row.date ?? ""));
  const dateSpanDays = chartDateSpanDays(data);
  const dateTicks = pickTicks(data, dateTickCount(dateSpanDays, data.length));
  const hoveredRow = hoveredIndex == null ? null : data[hoveredIndex];
  const baselineY = height - margin.bottom;

  return (
    <div className="svg-chart">
      {legend !== undefined ? legend : <div className="chart-legend">
        <span className="legend-item">
          <span className="legend-dot legend-dot-price" /> {priceSeries}
        </span>
        <span className="legend-item">
          <span className="legend-dot legend-dot-avg-cost" /> {avgCostSeries}
        </span>
        <span className="legend-item">
          <span className="legend-dot legend-dot-buy" /> Acquisto
        </span>
        <span className="legend-item">
          <span className="legend-dot legend-dot-sell" /> Vendita
        </span>
      </div>}
      <svg
        ref={svgRef}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="Quotazione con le operazioni marcate"
        {...handlers}
      >
        <ChartAxes
          width={width}
          height={height}
          margin={margin}
          yTicks={scale.ticks.map((tick) => ({ value: tick, label: formatAxisNumber(tick, suffix, yAxisDecimals) }))}
          yForValue={yForValue}
          dateTicks={dateTicks}
          xForIndex={xForIndex}
          dateSpanDays={dateSpanDays}
        >
          {reference ? <g className="chart-reference">
            <line x1={margin.left} y1={yForValue(reference.value)} x2={width - margin.right} y2={yForValue(reference.value)}
              stroke="var(--muted)" strokeDasharray="2 4" strokeWidth={1} />
            <text x={margin.left + 8} y={yForValue(reference.value) - 6} className="chart-axis-label" textAnchor="start">{reference.label}</text>
          </g> : null}
        </ChartAxes>
        <path
          d={buildPath(data, avgCostSeries, xForIndex, yForValue)}
          fill="none"
          className="chart-line-avg-cost"
        />
        <path
          d={buildPath(data, priceSeries, xForIndex, yForValue)}
          fill="none"
          className="chart-line-price"
        />
        <TradeMarkersLayer
          markers={markers}
          dates={dates}
          xForIndex={xForIndex}
          yForValue={yForValue}
          topY={margin.top}
          baselineY={baselineY}
          onHover={(marker: ChartMarker, x: number) => setHoveredMarker({ marker, x })}
          onLeave={() => setHoveredMarker(null)}
        />
        {hoveredX == null || hoveredMarker != null ? null : (
          <g className="chart-hover">
            <line
              x1={hoveredX}
              y1={margin.top}
              x2={hoveredX}
              y2={baselineY}
              className="chart-crosshair"
            />
          </g>
        )}
      </svg>
      {hoveredMarker != null ? (
        <div
          className="chart-tooltip"
          style={{ left: `${tooltipLeftPercent(hoveredMarker.x, width)}%` }}
        >
          <strong>{hoveredMarker.marker.title}</strong>
          {hoveredMarker.marker.rows.map((row) => (
            <span key={row.label}>
              {row.label} <strong>{row.value}</strong>
            </span>
          ))}
        </div>
      ) : hoveredRow == null || hoveredX == null ? null : (
        <div
          className="chart-tooltip"
          style={{ left: `${tooltipLeftPercent(hoveredX, width)}%` }}
        >
          <strong>{formatDate(hoveredRow.date)}</strong>
          {[priceSeries, avgCostSeries].map((series) => {
            const value = hoveredRow[series];
            if (value == null || !Number.isFinite(Number(value))) return null;
            return (
              <span key={series}>
                {series}{" "}
                <strong>
                  {formatNumber(Number(value))}
                  {suffix}
                </strong>
              </span>
            );
          })}
        </div>
      )}
    </div>
  );
}
