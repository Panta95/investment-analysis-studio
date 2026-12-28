import { useMemo, useState, type ReactNode } from "react";

import LineChart from "../../components/charts/LineChart";
import SegmentedControl from "../../components/SegmentedControl";
import { Card } from "../../components/ui/Layout";
import { formatDate, formatNumber, formatPercent, formatSignedPercent, signOf } from "../../lib/format";
import type { AnalysisResponse } from "../../types/market";
import { SeriesLine } from "./ComparisonHead";
import {
  annualizeRolling,
  bestKey,
  CARD_WINDOWS,
  type Direction,
  rollingLabel,
  rollingPresetKey,
  ROLLING_PRESETS,
  rollingWindowYears,
  windowSpread,
  type WindowSpread
} from "./model";
import type { AnalysisWorkspace } from "./useAnalysisWorkspace";

type Measure = "total" | "annualized";
type Metric = Record<string, number | string | null>;

const signed = (value: number | null | undefined, decimals = 1) =>
  <span className={value == null ? undefined : signOf(value) === "neutral" ? undefined : signOf(value)}>{formatSignedPercent(value, decimals)}</span>;

/** Il rendimento delle finestre di una voce, dalla peggiore alla migliore: linea, metà centrale, mediana. */
function SpreadRow({ label, color, dashed, spread, low, high }: {
  label: string; color: string; dashed: boolean; spread: WindowSpread; low: number; high: number;
}) {
  const x = (value: number) => ((value - low) / (high - low || 1)) * 100;
  return <div className="range-row">
    <div className="range-row-top"><SeriesLine color={color} dashed={dashed} /><b>{label}</b>
      <span className="figure small muted">positive {formatPercent(spread.positive, 0)}</span></div>
    <svg viewBox="0 0 100 22" preserveAspectRatio="none" role="img"
      aria-label={`${label}: finestre da ${formatSignedPercent(spread.worst, 1)} a ${formatSignedPercent(spread.best, 1)}, mediana ${formatSignedPercent(spread.median, 1)}`}>
      <line x1={x(0)} x2={x(0)} y1={0} y2={22} className="range-zero" vectorEffect="non-scaling-stroke" />
      <line x1={x(spread.worst)} x2={x(spread.best)} y1={11} y2={11} style={{ stroke: color }} strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
      <rect x={x(spread.q1)} width={Math.max(0.5, x(spread.q3) - x(spread.q1))} y={4} height={14} style={{ fill: color }} opacity={0.25} />
      <line x1={x(spread.median)} x2={x(spread.median)} y1={3} y2={19} style={{ stroke: color }} strokeWidth={2.5} vectorEffect="non-scaling-stroke" />
    </svg>
    <div className="range-row-values figure"><span>{formatSignedPercent(spread.worst, 0)}</span><span>mediana {formatSignedPercent(spread.median, 1)}</span><span>{formatSignedPercent(spread.best, 0)}</span></div>
  </div>;
}

/**
 * Rendimenti: l'andamento in base 100 (le voci si nascondono dalla legenda),
 * le misure del periodo con il migliore di ogni colonna in evidenza, i
 * rendimenti su finestre mobili con accanto come si distribuiscono.
 */
/** Cosa sottrae lo Sharpe: l'€STR del periodo, se importato, altrimenti zero. */
function sharpeNote(analysis: Pick<AnalysisResponse, "risk_free" | "analysis_period">): string {
  const source = analysis.risk_free;
  if (source?.source === "estr") {
    const since = source.since ?? "";
    const start = analysis.analysis_period?.start_date ?? "";
    const before = start && since && start < since ? `; prima del ${formatDate(since)}, quando l’€STR non c’era, il tasso è zero` : "";
    return `Lo Sharpe sottrae il rendimento dell’€STR (BCE) nello stesso periodo di ogni voce${before}.`;
  }
  if (source?.source === "fixed") return `Lo Sharpe sottrae un tasso privo di rischio del ${formatNumber(source.rate_pct ?? 0, 2)} % annuo.`;
  return "Lo Sharpe sottrae un tasso privo di rischio dello 0 %: l’€STR non è ancora stato importato (Dati e fonti, Aggiorna BCE).";
}

export default function ReturnsTab({ ws, analysis }: { ws: AnalysisWorkspace; analysis: AnalysisResponse }) {
  const [measure, setMeasure] = useState<Measure>("total");
  const { allSeriesKeys, visibleKeys, seriesLabels, seriesColors, dashedKeys, seriesInfo, config } = ws;
  const annual = measure === "annualized";
  const rolling = useMemo(() => annual ? annualizeRolling(analysis.rolling_returns, analysis.rolling_window) : analysis.rolling_returns,
    [analysis, annual]);
  const metrics = useMemo(() => new Map(analysis.metrics.map((row) => [String(row.symbol), row])), [analysis]);
  const rows = visibleKeys.map((key) => ({ key, metric: metrics.get(key) as Metric | undefined, spread: windowSpread(rolling, key) }));
  const value = (row: { metric?: Metric }, field: string) => {
    const raw = row.metric?.[field];
    return typeof raw === "number" ? raw : null;
  };
  const columns: Array<[string, Direction]> = [["total_return_pct", "high"], ["cagr_pct", "high"], ["annualized_volatility_pct", "low"], ["max_drawdown_pct", "high"], ["sharpe_ratio", "high"]];
  const best = Object.fromEntries(columns.map(([field, direction]) => [field, bestKey(rows.map((row) => [row.key, value(row, field)]), direction)]));
  const bestPositive = bestKey(rows.map((row) => [row.key, row.spread?.positive]), "high");
  const windowName = rollingLabel(analysis.rolling_window.value, analysis.rolling_window.unit as never);
  const windowKey = rollingPresetKey(config.rollingWindowValue, config.rollingWindowUnit);
  const spreads = rows.filter((row) => row.spread);
  const extremes = spreads.flatMap((row) => [row.spread!.worst, row.spread!.best]);
  const low = Math.min(0, ...extremes);
  const high = Math.max(0, ...extremes);
  const cell = (key: string, field: string, text: ReactNode, className = "") =>
    <td className={`num${best[field] === key ? " best" : ""}${className ? ` ${className}` : ""}`}>{text}</td>;

  return <>
    <Card title="Andamento in base 100" className="cmp-chart-card">
      <LineChart data={analysis.normalized_series} symbols={visibleKeys} legendKeys={allSeriesKeys} onToggleKey={ws.toggleSeries}
        labels={seriesLabels} colors={seriesColors} dashedKeys={dashedKeys} yAnchor={100} axisSuffix="" readout
        ariaLabel="Andamento in base 100"
        legendValue={(_, current) => <>{formatNumber(current, 1)} <span className={signOf(current - 100)}>{formatSignedPercent(current - 100, 1)}</span></>} />
      <p className="small muted">Clicca una voce per nasconderla. Al passaggio del mouse le voci mostrano il valore di quel giorno.
        {Object.values(seriesInfo).some((item) => (item.leverage ?? 1) !== 1) ? " La leva moltiplica il rendimento di ogni giorno, senza il costo del finanziamento." : ""}</p>
    </Card>

    <Card title="Misure del periodo" aside={rows.length > 1 ? "in evidenza il valore migliore di ogni colonna" : undefined}>
      <div className="table-wrap">
        <table className="data-table cmp-measures">
          <thead><tr>
            <th>Voce</th>
            <th className="num">Rendimento totale</th>
            <th className="num">Annuo<span className="sub">composto</span></th>
            <th className="num">Volatilità<span className="sub">annua</span></th>
            <th className="num">Massimo ribasso</th>
            <th className="num">Sharpe</th>
            <th className="num">Finestre di {windowName}<span className="sub">peggiore · migliore</span></th>
            <th className="num">Positive<span className="sub">quota delle finestre</span></th>
          </tr></thead>
          <tbody>{rows.map((row) => {
            const info = seriesInfo[row.key];
            return <tr key={row.key}>
              <td><span className="cmp-name"><SeriesLine color={seriesColors[row.key]} dashed={dashedKeys.has(row.key)} /><b>{seriesLabels[row.key]}</b></span>
                {info?.display_name && info.display_name !== seriesLabels[row.key] ? <span className="sub">{info.display_name}</span> : null}</td>
              {cell(row.key, "total_return_pct", signed(value(row, "total_return_pct")))}
              {cell(row.key, "cagr_pct", signed(value(row, "cagr_pct")))}
              {cell(row.key, "annualized_volatility_pct", formatPercent(value(row, "annualized_volatility_pct"), 1))}
              {cell(row.key, "max_drawdown_pct", formatSignedPercent(value(row, "max_drawdown_pct"), 1), "loss")}
              {cell(row.key, "sharpe_ratio", formatNumber(value(row, "sharpe_ratio"), 2))}
              <td className="num">{row.spread ? `${formatSignedPercent(row.spread.worst, 1)} · ${formatSignedPercent(row.spread.best, 1)}` : "n.d."}</td>
              <td className={`num${bestPositive === row.key ? " best" : ""}`}>{row.spread ? formatPercent(row.spread.positive, 0) : "n.d."}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
      <p className="small muted">{sharpeNote(analysis)}</p>
    </Card>

    <Card title="Rendimenti su finestre mobili" aside={<>
      <SegmentedControl small ariaLabel="Finestra mobile" value={CARD_WINDOWS.includes(windowKey) ? windowKey : ""}
        onChange={(key) => { const preset = ROLLING_PRESETS.find((item) => rollingPresetKey(item.value, item.unit) === key); if (preset) ws.chooseWindow(preset.value, preset.unit); }}
        options={CARD_WINDOWS.map((key) => ({ value: key, label: ROLLING_PRESETS.find((item) => rollingPresetKey(item.value, item.unit) === key)!.label, disabled: ws.loading }))} />
      <SegmentedControl small ariaLabel="Misura delle finestre" value={measure} onChange={(next) => setMeasure(next as Measure)}
        options={[{ value: "total", label: "Totale" }, { value: "annualized", label: "Annuo" }]} />
    </>}>
      {spreads.length ? <div className="roll-grid">
        <div>
          <LineChart data={rolling} symbols={visibleKeys} labels={seriesLabels} colors={seriesColors} dashedKeys={dashedKeys}
            suffix=" %" zeroLine readout height={300} ariaLabel="Rendimenti su finestre mobili"
            legendValue={(_, current) => <span className={signOf(current)}>{formatSignedPercent(current, 1)}</span>} />
          <p className="small muted">Ogni punto è il rendimento {annual ? "annuo " : ""}della finestra di {windowName} che {analysis.rolling_window.position === "start" ? "comincia" : "si chiude"} in quella data.
            {annual && rollingWindowYears(analysis.rolling_window) < 1 ? " Su una finestra più corta di un anno, renderlo annuo ne amplifica le oscillazioni." : ""}</p>
        </div>
        <div>
          <h3 className="section-title">Come si distribuiscono</h3>
          <div className="range-rows">
            {spreads.map((row) => <SpreadRow key={row.key} label={seriesLabels[row.key]} color={seriesColors[row.key]} dashed={dashedKeys.has(row.key)}
              spread={row.spread!} low={low} high={high} />)}
          </div>
          <p className="small muted">Linea: dalla finestra peggiore alla migliore. Riquadro: metà centrale delle finestre. Tacca: mediana.</p>
        </div>
      </div> : <p className="empty-state">Il periodo è troppo corto per finestre di {windowName}: scegli un periodo più lungo o una finestra più corta.</p>}
    </Card>
  </>;
}
