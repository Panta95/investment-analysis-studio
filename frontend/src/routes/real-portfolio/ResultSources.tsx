import { useState } from "react";

import { getPortfolioAttribution, getPortfolioContribution } from "../../api/portfolios";
import SegmentedControl from "../../components/SegmentedControl";
import { SignedFigure } from "../../components/ui/Figure";
import { Card } from "../../components/ui/Layout";
import { useHistoryVersion } from "../../history/HistoryProvider";
import { useAsyncResource } from "../../hooks/useAsyncResource";
import { formatCurrency, formatPercent, formatSignedCurrency } from "../../lib/format";
import type { ContributionPeriod, PortfolioAttribution, PortfolioContribution } from "../../types/wealth";

const MONTHS = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"];
const monthLabel = (label: string) => {
  const [year, month] = label.split("-");
  return month ? `${MONTHS[Number(month) - 1] ?? month} ${year.slice(2)}` : label;
};

/**
 * Da dove viene il risultato: per strumento (barre divergenti, importo e quota)
 * o per mese (barre mensili verdi e rosse con il cumulato). Unisce "Contributo
 * al risultato" e "Come si è formato il risultato".
 */
export default function ResultSources({ portfolioId }: { portfolioId: string }) {
  const [mode, setMode] = useState<"who" | "when">("who");
  const version = useHistoryVersion();
  const attribution = useAsyncResource(() => getPortfolioAttribution(portfolioId), [portfolioId, version]);
  const contribution = useAsyncResource(() => mode === "when" ? getPortfolioContribution(portfolioId) : Promise.resolve(null),
    [portfolioId, version, mode]);
  return <Card title="Da dove viene il risultato" className="result-sources" aside={
    <SegmentedControl small ariaLabel="Vista del risultato" value={mode} onChange={(value) => setMode(value as "who" | "when")}
      options={[{ value: "who", label: "Per strumento" }, { value: "when", label: "Per mese" }]} />
  }>
    {mode === "who"
      ? <ByInstrument data={attribution.data} loading={attribution.loading} error={attribution.error} />
      : <ByMonth data={contribution.data} loading={contribution.loading} error={contribution.error} />}
  </Card>;
}

function ByInstrument({ data, loading, error }: { data: PortfolioAttribution | null; loading: boolean; error: string }) {
  if (error) return <div className="error-banner">{error}</div>;
  if (!data) return <p className="empty-state">{loading ? "Caricamento contributi…" : "Nessun contributo da mostrare."}</p>;
  if (!data.positions.length) return <p className="empty-state">Nessuna posizione: registra almeno un'operazione.</p>;
  const rows = [...data.positions].sort((a, b) => b.total_pnl - a.total_pnl);
  const max = Math.max(...rows.map((row) => Math.abs(row.total_pnl)), 0.01);
  return <>
    <div className="contrib-list">
      {rows.map((row) => {
        const width = Math.abs(row.total_pnl) / max * 50;
        return <div className="contrib-row" key={row.card_id}>
          <span className="contrib-name">{row.card_name ?? row.isin ?? row.card_id}
            <span className="sub">{[
              row.is_open ? `peso ${formatPercent(row.weight_pct, 1)}` : "posizione chiusa",
              `non realizzato ${formatSignedCurrency(row.unrealized_pnl)}`,
              row.realized_pnl ? `realizzato ${formatSignedCurrency(row.realized_pnl)}` : null,
              row.dividends ? `proventi ${formatCurrency(row.dividends)}` : null
            ].filter(Boolean).join(" · ")}</span>
          </span>
          <span className="contrib-bar" aria-hidden="true">
            <span className={row.total_pnl >= 0 ? "contrib-gain" : "contrib-loss"}
              style={row.total_pnl >= 0 ? { left: "50%", width: `${width}%` } : { left: `${50 - width}%`, width: `${width}%` }} />
          </span>
          <SignedFigure value={row.total_pnl} />
          <span className="figure muted contrib-share">{formatPercent(row.share_pct, 1)}</span>
        </div>;
      })}
      <div className="contrib-row contrib-total">
        <span className="contrib-name">Risultato del portafoglio</span><span />
        <SignedFigure value={data.total_pnl} /><span className="figure muted contrib-share">100 %</span>
      </div>
    </div>
    {data.notes.map((note) => <p className="small muted" key={note}>{note}</p>)}
  </>;
}

function ByMonth({ data, loading, error }: { data: PortfolioContribution | null; loading: boolean; error: string }) {
  if (error) return <div className="error-banner">{error}</div>;
  if (!data?.periods.length) return <p className="empty-state">{loading ? "Caricamento contributi…"
    : data?.warnings[0] ?? "Serve almeno un mese intero di storia per vedere come è andata nel tempo."}</p>;
  const recent = [...data.periods].reverse().slice(0, 12);
  return <>
    <div className="legend">
      <span><i className="legend-dot" style={{ background: "var(--measured)" }} />Mese positivo</span>
      <span><i className="legend-dot" style={{ background: "var(--loss)" }} />Mese negativo</span>
      <span><i className="legend-line" />Cumulato <b className="figure">{formatSignedCurrency(data.total_pnl)}</b></span>
    </div>
    <MonthChart periods={data.periods} />
    <details className="fold">
      <summary><h3>Dettaglio mensile</h3><span className="fold-aside">ultimi {recent.length} mesi</span></summary>
      <div className="fold-body table-wrap">
        <table className="data-table data-table-compact">
          <thead><tr><th>Mese</th><th className="num">Risultato del mese</th><th className="num">Cumulato</th><th>Chi ha spinto</th><th>Chi ha frenato</th></tr></thead>
          <tbody>{recent.map((period) => {
            const best = period.positions[0];
            const worst = period.positions.at(-1);
            return <tr key={period.label}>
              <td>{monthLabel(period.label)}</td>
              <td className="num"><SignedFigure value={period.total_pnl} /></td>
              <td className="num">{formatSignedCurrency(period.cumulative_pnl)}</td>
              <td>{best && best.pnl > 0 ? <>{best.card_name}<span className="sub">{formatSignedCurrency(best.pnl)}</span></> : "—"}</td>
              <td>{worst && worst.pnl < 0 ? <>{worst.card_name}<span className="sub">{formatSignedCurrency(worst.pnl)}</span></> : "—"}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>
    </details>
    {data.notes.map((note) => <p className="small muted" key={note}>{note}</p>)}
  </>;
}

/** Barre mensili e linea del cumulato sulla stessa scala in euro. */
function MonthChart({ periods }: { periods: ContributionPeriod[] }) {
  const values = periods.flatMap((period) => [period.total_pnl, period.cumulative_pnl]);
  const hi = Math.max(0, ...values), lo = Math.min(0, ...values);
  const span = hi - lo || 1;
  const y = (value: number) => (hi - value) / span * 100;
  const n = periods.length;
  const step = Math.max(1, Math.ceil(n / 12));
  const line = periods.map((period, index) => `${index ? "L" : "M"}${((index + 0.5) / n * 100).toFixed(2)},${y(period.cumulative_pnl).toFixed(2)}`).join("");
  return <div className="month-chart" role="img" aria-label={`Risultato mese per mese, cumulato ${formatSignedCurrency(periods.at(-1)?.cumulative_pnl)}`}>
    <div className="month-chart-axis"><span className="figure">{formatCurrency(hi)}</span><span className="figure">{formatCurrency(lo)}</span></div>
    <div className="month-chart-plot">
      <div className="month-chart-zero" style={{ top: `${y(0)}%` }} />
      {periods.map((period, index) => {
        const top = y(Math.max(period.total_pnl, 0)), bottom = y(Math.min(period.total_pnl, 0));
        return <div key={period.label} className="month-chart-col" style={{ left: `${index / n * 100}%`, width: `${100 / n}%` }}
          title={`${monthLabel(period.label)}: ${formatSignedCurrency(period.total_pnl)} · cumulato ${formatSignedCurrency(period.cumulative_pnl)}`}>
          <span className={period.total_pnl >= 0 ? "contrib-gain" : "contrib-loss"} style={{ top: `${top}%`, height: `${Math.max(bottom - top, 0.4)}%` }} />
        </div>;
      })}
      <svg className="month-chart-line" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <path d={line} fill="none" stroke="var(--text)" strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
      </svg>
    </div>
    <div className="month-chart-labels">
      {periods.map((period, index) => <span key={period.label} style={{ left: `${(index + 0.5) / n * 100}%` }}>
        {index % step === 0 ? monthLabel(period.label) : ""}
      </span>)}
    </div>
  </div>;
}
