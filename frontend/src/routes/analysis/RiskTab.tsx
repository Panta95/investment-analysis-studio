import LineChart from "../../components/charts/LineChart";
import { HeatTable } from "../../components/ui/Heat";
import { Card } from "../../components/ui/Layout";
import { formatDate, formatNumber, formatSignedPercent } from "../../lib/format";
import type { AnalysisResponse } from "../../types/market";
import { SeriesLine } from "./ComparisonHead";
import { deepestDrawdown, monthsBetween } from "./model";
import type { AnalysisWorkspace } from "./useAnalysisWorkspace";

/**
 * Rischio: le cadute dal massimo di tutte le voci, la caduta più profonda di
 * ognuna con il recupero, le correlazioni come mappa di colore. Le voci
 * nascoste in Rendimenti restano nascoste anche qui.
 */
export default function RiskTab({ ws, analysis }: { ws: AnalysisWorkspace; analysis: AnalysisResponse }) {
  const { allSeriesKeys, visibleKeys, seriesLabels, seriesColors, dashedKeys } = ws;
  const correlation = new Map(analysis.correlation_matrix.map((row) => [String(row.symbol), row]));
  const pair = (row: string, column: string) => {
    const raw = correlation.get(row)?.[column];
    return typeof raw === "number" ? raw : null;
  };
  const labels = Object.fromEntries(visibleKeys.map((key) => [key, seriesLabels[key]]));
  return <>
    <Card title="Cadute dal massimo">
      <LineChart data={analysis.drawdown_series} symbols={visibleKeys} legendKeys={allSeriesKeys} onToggleKey={ws.toggleSeries}
        labels={seriesLabels} colors={seriesColors} dashedKeys={dashedKeys} suffix=" %" forceMax={0} readout height={300}
        ariaLabel="Cadute dal massimo"
        legendValue={(_, current) => <span className={current < -0.05 ? "loss" : undefined}>{formatSignedPercent(current, 1)}</span>} />
      <p className="small muted">Quanto ogni voce era sotto il suo massimo precedente, giorno per giorno.</p>
    </Card>
    <div className="grid-2 cmp-risk">
      <Card title="Cadute più profonde" aside="una per voce">
        <div className="table-wrap">
          <table className="data-table">
            <thead><tr><th>Voce</th><th className="num">Ribasso</th><th>Dal massimo</th><th>Al minimo</th><th>Recupero</th></tr></thead>
            <tbody>{visibleKeys.map((key) => {
              const episode = deepestDrawdown(analysis.drawdown_series, key);
              return <tr key={key}>
                <td><span className="cmp-name"><SeriesLine color={seriesColors[key]} dashed={dashedKeys.has(key)} /><b>{seriesLabels[key]}</b></span></td>
                {episode ? <>
                  <td className="num loss">{formatSignedPercent(episode.depth, 1)}</td>
                  <td className="small">{formatDate(episode.peak)}</td>
                  <td className="small">{formatDate(episode.trough)}<span className="sub">{monthsBetween(episode.peak, episode.trough)} {monthsBetween(episode.peak, episode.trough) === 1 ? "mese" : "mesi"} di discesa</span></td>
                  <td className="small">{episode.recovery
                    ? <>{formatDate(episode.recovery)}<span className="sub">dopo {monthsBetween(episode.trough, episode.recovery)} {monthsBetween(episode.trough, episode.recovery) === 1 ? "mese" : "mesi"}</span></>
                    : <span className="warn-text">non ancora</span>}</td>
                </> : <td colSpan={4} className="small muted">nessuna caduta nel periodo</td>}
              </tr>;
            })}</tbody>
          </table>
        </div>
      </Card>
      <Card title="Correlazioni" aside="rendimenti giornalieri del periodo">
        {visibleKeys.length > 1 ? <>
          <HeatTable label="Correlazioni fra le voci" keys={visibleKeys} labels={labels} value={pair}
            cell={(row, column, current) => row === column ? "1" : current == null ? "n.d." : formatNumber(current, 2)} />
          <p className="small muted">Più è verde, più due voci salgono e scendono insieme: tenerle entrambe diversifica poco.</p>
        </> : <p className="empty-state">Servono almeno due voci a schermo.</p>}
      </Card>
    </div>
  </>;
}
