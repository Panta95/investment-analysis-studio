import type { ReactNode } from "react";

import { formatDate, formatNumber } from "../../lib/format";
import {
  CHART_COLORS,
  ChartRow,
  axisDecimalsForTicks,
  buildNiceScale,
  buildPath,
  chartDateSpanDays,
  dateTickCount,
  latestValue,
  pickTicks
} from "./chartUtils";
import ChartAxes from "./ChartAxes";
import TradeMarkersLayer from "./TradeMarkersLayer";
import { ChartMarker } from "./tradeMarkers";
import { tooltipLeftPercent, useIndexedPlot } from "./useChartHover";

/** Un punto da cerchiare sulla curva per attirare l'occhio (es. uno spike anomalo). */
export interface ChartHighlight {
  date: string;
  /** 'warn' = candidato/sospetto (ambra); 'excluded' = gia' escluso (spento). */
  tone?: "warn" | "excluded";
  title?: string;
  /** Dove cerchiare, se non sulla curva: un prezzo escluso che la linea scavalca.
   *  Fuori dalla scala il cerchio resta sul bordo del grafico. */
  value?: number;
}

export default function LineChart({
  data,
  symbols,
  labels,
  colors,
  dashedKeys,
  suffix = "",
  axisSuffix,
  yAnchor,
  forceMax,
  forceMin,
  zeroLine = false,
  markers,
  highlights,
  bridgeGaps = false,
  legendKeys,
  onToggleKey,
  legendValue,
  readout = false,
  bands,
  ariaLabel = "Grafico serie temporali",
  height = 360
}: {
  data: ChartRow[];
  symbols: string[];
  /** Etichette di legenda per chiave serie; la chiave resta l'accessore dei dati. */
  labels?: Record<string, string>;
  /** Colore per chiave serie. Senza, si ricade sull'ordine di `symbols` — che va
   *  bene solo dove l'elenco non si filtra: altrimenti spegnere una serie ne
   *  ripinge un'altra. Vedi `colorMapForKeys`. */
  colors?: Record<string, string>;
  /** Serie da tracciare col tratto spezzato: subordinate a un'altra (le posizioni
   *  di un portafoglio ne condividono il colore, e il tratto dice la parentela). */
  dashedKeys?: Set<string>;
  suffix?: string;
  /** Unità delle tacche Y; se omessa usa suffix. Può essere vuota per unità descrittive. */
  axisSuffix?: string;
  yAnchor?: number;
  forceMax?: number;
  forceMin?: number;
  zeroLine?: boolean;
  /** Pallini sopra la curva (es. i versamenti): area proporzionale all'importo. */
  markers?: ChartMarker[];
  /** Cerchietti che marcano punti da verificare sulla prima serie. */
  highlights?: ChartHighlight[];
  /** I valori mancanti non spezzano la linea: la curva li scavalca. */
  bridgeGaps?: boolean;
  /** Le voci della legenda, anche quelle nascoste (che non stanno in `symbols`). */
  legendKeys?: string[];
  /** Con questo la legenda diventa una fila di interruttori: una voce si
   *  nasconde e si riaccende col clic. */
  onToggleKey?: (key: string) => void;
  /** Come scrivere il valore di una voce in legenda (es. "164,0 +64,0 %"). */
  legendValue?: (key: string, value: number) => ReactNode;
  /** La legenda legge il giorno sotto il mouse, al posto del riquadro mobile. */
  readout?: boolean;
  /** Fasce colorate fra due serie, nei giorni in cui ci sono entrambe: la parte
   *  che la seconda aggiunge alla prima (le cripto sopra il patrimonio). */
  bands?: { from: string; to: string; color: string }[];
  ariaLabel?: string;
  height?: number;
}) {
  const width = 960;
  const values: number[] = [];
  data.forEach((row) => {
    symbols.forEach((symbol) => {
      const value = row[symbol];
      if (value != null && Number.isFinite(Number(value))) {
        values.push(Number(value));
      }
    });
  });

  const scale = buildNiceScale({
    values,
    targetTickCount: 8,
    anchor: yAnchor ?? (zeroLine || forceMax === 0 || forceMin === 0 ? 0 : undefined),
    forceMax,
    forceMin
  });

  const gridTicks = scale.ticks;
  const yAxisDecimals = axisDecimalsForTicks(gridTicks);
  const renderedAxisSuffix = axisSuffix ?? suffix;
  const axisLabels = gridTicks.map(tick =>
    formatAxisNumber(tick, renderedAxisSuffix, yAxisDecimals)
  );
  // Reserve space for the whole label, including sign, separators and unit.
  // At the axis font size (12px), 8 units per character leaves breathing room.
  const axisWidth = Math.max(58, ...axisLabels.map(label => label.length * 8 + 20));
  const margin = { top: 18, right: 24, bottom: 44, left: axisWidth };
  // Prima di ogni uscita anticipata: gli hook non possono essere condizionali.
  const { plotHeight, xForIndex, svgRef, hoveredIndex, hoveredX, handlers } =
    useIndexedPlot({ width, height, margin, pointCount: data.length });

  if (!data.length || !symbols.length) {
    return <div className="empty-chart">Nessuna serie disponibile.</div>;
  }
  if (!values.length) {
    return <div className="empty-chart">Nessun valore disponibile.</div>;
  }

  const yForValue = (value: number) =>
    margin.top + ((scale.max - value) / (scale.max - scale.min)) * plotHeight;
  const hoveredRow = hoveredIndex == null ? null : data[hoveredIndex];
  const dateSpanDays = chartDateSpanDays(data);
  const dateTicks = pickTicks(data, dateTickCount(dateSpanDays, data.length));
  const showZeroLine = zeroLine && scale.min < 0 && scale.max > 0;
  const colorFor = (symbol: string, index: number) =>
    colors?.[symbol] ?? CHART_COLORS[index % CHART_COLORS.length];
  const highlightSymbol = symbols[0];
  const dateIndex = new Map(data.map((row, index) => [String(row.date ?? ""), index]));
  const placedHighlights = (highlights ?? []).flatMap((highlight) => {
    const index = dateIndex.get(highlight.date);
    if (index == null) return [];
    const raw = highlight.value ?? data[index]?.[highlightSymbol];
    if (raw == null || !Number.isFinite(Number(raw))) return [];
    const cy = Math.min(Math.max(yForValue(Number(raw)), margin.top), height - margin.bottom);
    return [{ highlight, cx: xForIndex(index), cy }];
  });

  return (
    <div className="svg-chart">
      <div className={onToggleKey ? "chart-legend series-keys" : "chart-legend"}>
        {(legendKeys ?? symbols).map((symbol, index) => {
          const shown = symbols.includes(symbol);
          const raw = readout && hoveredRow ? hoveredRow[symbol] : latestValue(data, symbol);
          const latest = raw == null || !Number.isFinite(Number(raw)) ? null : Number(raw);
          const colorIndex = symbols.indexOf(symbol) >= 0 ? symbols.indexOf(symbol) : index;
          const dot = <span
            // Il pallino spezzato ripete in legenda cio' che sul grafico
            // distingue una curva subordinata: col pallino pieno, due serie
            // dello stesso colore in legenda sembravano un errore.
            className={
              onToggleKey ? (dashedKeys?.has(symbol) ? "series-line series-line-dashed" : "series-line")
                : dashedKeys?.has(symbol) ? "legend-dot legend-dot-dashed" : "legend-dot"
            }
            style={onToggleKey ? { color: colorFor(symbol, colorIndex) } : { background: colorFor(symbol, colorIndex) }}
          />;
          const value = latest == null ? null : legendValue ? legendValue(symbol, latest)
            : <strong>{formatNumber(latest)}{suffix}</strong>;
          if (onToggleKey) {
            return <button type="button" className="series-key" key={symbol} aria-pressed={shown}
              title={shown ? "Nascondi questa voce" : "Mostra questa voce"} onClick={() => onToggleKey(symbol)}>
              {dot}<b>{labels?.[symbol] ?? symbol}</b>{shown && value != null ? <span className="figure">{value}</span> : null}
            </button>;
          }
          return (
            <span className="legend-item" key={symbol}>
              {dot}
              {labels?.[symbol] ?? symbol}{" "}
              {value}
            </span>
          );
        })}
        {readout ? <span className="chart-legend-when figure">{formatDate(hoveredRow?.date ?? data[data.length - 1]?.date)}</span> : null}
      </div>
      <svg
        ref={svgRef}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={ariaLabel}
        {...handlers}
      >
        <ChartAxes
          width={width}
          height={height}
          margin={margin}
          yTicks={gridTicks.map((tick, index) => ({ value: tick, label: axisLabels[index] }))}
          yForValue={yForValue}
          dateTicks={dateTicks}
          xForIndex={xForIndex}
          dateSpanDays={dateSpanDays}
        >
          {showZeroLine ? (
            <line
              x1={margin.left}
              y1={yForValue(0)}
              x2={width - margin.right}
              y2={yForValue(0)}
              className="chart-zero"
            />
          ) : null}
        </ChartAxes>
        {(bands ?? []).flatMap((band) => bandPaths(data, band.from, band.to, xForIndex, yForValue).map((d, index) => (
          <path key={`band-${band.to}-${index}`} d={d} className="chart-band" style={{ fill: band.color }} />
        )))}
        {symbols.map((symbol, symbolIndex) => {
          const path = buildPath(data, symbol, xForIndex, yForValue, bridgeGaps);
          if (!path) return null;
          const dashed = dashedKeys?.has(symbol) ?? false;
          return (
            <path
              key={symbol}
              d={path}
              fill="none"
              strokeDasharray={dashed ? "7 5" : undefined}
              // Via `style` e non come attributo: l'attributo di presentazione SVG non
              // conosce var(), la proprieta' CSS si' -- ed e' cosi' che il tema cambia
              // i colori delle serie senza che questo componente ne sappia niente.
              style={{ stroke: colorFor(symbol, symbolIndex) }}
              // Le serie subordinate sono anche piu' sottili: col solo tratteggio,
              // a spessore pieno, competevano con la curva principale invece di
              // stare sotto di lei.
              strokeWidth={dashed ? 1.8 : 2.6}
              strokeLinecap={dashed ? "butt" : "round"}
              strokeLinejoin="round"
            />
          );
        })}
        {placedHighlights.map(({ highlight, cx, cy }) => (
          <circle
            key={`highlight-${highlight.date}`}
            cx={cx}
            cy={cy}
            r={6}
            className={`chart-highlight chart-highlight-${highlight.tone ?? "warn"}`}
          >
            {highlight.title ? <title>{highlight.title}</title> : null}
          </circle>
        ))}
        {markers?.length ? (
          <TradeMarkersLayer
            markers={markers}
            dates={data.map((row) => String(row.date ?? ""))}
            xForIndex={xForIndex}
            yForValue={yForValue}
            topY={margin.top}
            baselineY={height - margin.bottom}
          />
        ) : null}
        {hoveredX == null ? null : (
          <g className="chart-hover">
            <line
              x1={hoveredX}
              y1={margin.top}
              x2={hoveredX}
              y2={height - margin.bottom}
              className="chart-crosshair"
            />
            {symbols.map((symbol, symbolIndex) => {
              const value = hoveredRow?.[symbol];
              if (value == null || !Number.isFinite(Number(value))) return null;
              return (
                <circle
                  key={symbol}
                  cx={hoveredX}
                  cy={yForValue(Number(value))}
                  r={4}
                  // Il bordo e' del colore del pannello, non bianco: staccava il pallino
                  // dallo sfondo, e su fondo scuro sarebbe diventato un alone chiaro.
                  style={{
                    fill: colorFor(symbol, symbolIndex),
                    stroke: "var(--panel)"
                  }}
                  strokeWidth={1.5}
                />
              );
            })}
          </g>
        )}
      </svg>
      {readout || hoveredRow == null || hoveredX == null ? null : (
        <div
          className="chart-tooltip"
          style={{ left: `${tooltipLeftPercent(hoveredX, width)}%` }}
        >
          <strong>{formatDate(hoveredRow.date)}</strong>
          {symbols.map((symbol, symbolIndex) => {
            const value = hoveredRow[symbol];
            if (value == null || !Number.isFinite(Number(value))) return null;
            return (
              <span key={symbol}>
                <span
                  className="legend-dot"
                  style={{ background: colorFor(symbol, symbolIndex) }}
                />
                {labels?.[symbol] ?? symbol}{" "}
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

export function formatAxisNumber(value: unknown, suffix = "", decimals = 0) {
  const formatted = formatNumber(value, decimals);
  return suffix && formatted !== "n.d." ? `${formatted}${suffix}` : formatted;
}

/** I poligoni fra due serie, uno per tratto in cui ci sono entrambe. */
function bandPaths(
  data: ChartRow[],
  from: string,
  to: string,
  xForIndex: (index: number) => number,
  yForValue: (value: number) => number
): string[] {
  const paths: string[] = [];
  let run: { x: number; low: number; high: number }[] = [];
  const flush = () => {
    if (run.length > 1) {
      const top = run.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(2)},${p.high.toFixed(2)}`);
      const bottom = [...run].reverse().map((p) => `L${p.x.toFixed(2)},${p.low.toFixed(2)}`);
      paths.push(`${top.join(" ")} ${bottom.join(" ")} Z`);
    }
    run = [];
  };
  data.forEach((row, index) => {
    const low = row[from], high = row[to];
    if (low == null || high == null || !Number.isFinite(Number(low)) || !Number.isFinite(Number(high))) {
      flush();
      return;
    }
    run.push({ x: xForIndex(index), low: yForValue(Number(low)), high: yForValue(Number(high)) });
  });
  flush();
  return paths;
}
