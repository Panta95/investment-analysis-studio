import { useState } from "react";

import { TimeChart } from "../../components/charts/TimeChart";
import Caveat from "../../components/Caveat";
import { Card, MeasureStrip } from "../../components/ui/Layout";
import { formatDate, formatNumber, formatPercent, formatSignedPercent } from "../../lib/format";
import type { FactorAnalysisResult } from "../../types/factorAnalysis";
import { pp, tone } from "./model";
import { DivergingRows, Fold } from "./parts";

const precise = (value: number) => value === 0 ? "0" : value.toExponential(3).replace(".", ",");
const COLORS = ["var(--chart-1)", "var(--chart-3)", "var(--chart-2)", "var(--chart-5)", "var(--chart-8)", "var(--chart-9)"];

/**
 * Contributi: da dove viene il rendimento (fascia, barre divergenti per
 * componente e tutte le componenti cumulate nello stesso grafico, la tabella
 * mese per mese chiusa) e da dove viene il rischio.
 */
export default function ContributionsTab({ result, targetName }: { result: FactorAnalysisResult; targetName: string }) {
  const { returns, risk } = result.attribution;
  const [periodIndex, setPeriodIndex] = useState(returns.periods.length - 1);
  const factorKeys = result.factors.map((factor) => factor.key);
  const names: Record<string, string> = {
    intercept: "Intercetta", risk_free: result.monetary ? result.monetary.name : "Riferimento monetario", residual: "Residuo",
    ...Object.fromEntries(result.factors.map((factor) => [factor.key, factor.name])),
  };
  const subs: Record<string, string> = {
    intercept: `ciò che resta in media, ${result.configuration.frequency === "monthly" ? "mese per mese" : "settimana per settimana"}`,
    risk_free: "quello che rendeva la liquidità", residual: "ciò che i fattori non vedono",
  };
  const color: Record<string, string> = {
    risk_free: "var(--chart-cash)", intercept: "var(--chart-7)", residual: "var(--axis)",
    ...Object.fromEntries(factorKeys.map((key, index) => [key, COLORS[index % COLORS.length]])),
  };
  const keys = ["risk_free", "intercept", ...factorKeys, "residual"].filter((key) => key in returns.linked_contributions);
  const last = (key: string) => (returns.linked_contributions[key] ?? 0) * 100;
  const total = returns.compounded_return * 100;
  const fromFactors = factorKeys.reduce((sum, key) => sum + last(key), 0);
  const period = returns.periods[periodIndex];
  const dates = [returns.periods[0]?.start_date, ...returns.periods.map((item) => item.end_date)].filter(Boolean) as string[];
  const cumulative = (key: string) => [0, ...returns.periods.map((item) => item.cumulative_contributions[key] * 100)];
  const totalLine = [0, ...returns.periods.map((item) => item.cumulative_return * 100)];
  const basis = risk.return_basis === "excess_returns" ? "dei rendimenti oltre il tasso monetario" : "dei rendimenti totali";
  const systematic = Math.sqrt(Math.max(0, risk.systematic_variance) * risk.periods_per_year) * 100;
  const own = Math.sqrt(Math.max(0, risk.residual_variance) * risk.periods_per_year) * 100;
  const shareSum = risk.contributions.reduce((sum, item) => sum + (item.share_pct ?? 0), 0);
  const varianceRows = [
    ["Sistematica (β′Σβ)", risk.systematic_variance],
    ["Residua", risk.residual_variance],
    ["2 × covarianza sistematica/residua", 2 * risk.systematic_residual_covariance],
    ["Totale della regressione", risk.variance],
  ] as const;
  const perspective = result.configuration.perspective === "actual_history" ? "storico effettivo" : "simulazione della composizione";

  return <>
    <Card title="Da dove viene il rendimento" aside={`${formatDate(result.fit.start_date)} – ${formatDate(result.fit.end_date)} · ${perspective}`}>
      <MeasureStrip boxed={false} items={[
        { label: "Rendimento composto", value: <span className={tone(total)}>{formatSignedPercent(total, 1)}</span>, detail: `in ${result.configuration.currency === "EUR" ? "euro" : "dollari"}, nel periodo` },
        { label: result.factors.length === 1 ? "Dal fattore" : `Dai ${result.factors.length} fattori`, value: pp(fromFactors), detail: result.factors.map((factor) => factor.name).join(", ") },
        ...(result.monetary ? [{ label: "Dalla liquidità", value: pp(last("risk_free")), detail: result.monetary.name }] : []),
        { label: "Intercetta e residuo", value: pp(last("intercept") + last("residual")), detail: "ciò che i fattori non spiegano" },
      ]} />
      <div className="fa-contrib-grid">
        <DivergingRows label="Contributi al rendimento composto" format={(value) => pp(value)} rows={[
          ...keys.map((key) => ({ key, label: names[key], sub: subs[key], value: last(key), color: key === "risk_free" ? "var(--chart-cash)" : undefined })),
          { key: "total", label: <b>{targetName}</b>, sub: "somma, uguale al rendimento composto", value: total, total: true },
        ]} />
        <TimeChart dates={dates} label="Contributi cumulati al rendimento" zero height={300} format={(value, decimals) => `${formatNumber(value, decimals)} pp`}
          series={[{ key: "total", values: totalLine, color: "var(--text)", dashed: true, width: 1.6 },
            ...keys.map((key) => ({ key, values: cumulative(key), color: color[key], width: factorKeys[0] === key ? 2 : 1.5 }))]}
          readout={(index) => <><span className="figure">{formatDate(dates[index])}</span>
            <span><i className="series-line series-line-dashed" style={{ color: "var(--text)" }} />totale <b className="figure">{formatSignedPercent(totalLine[index], 1)}</b></span>
            {keys.map((key) => <span key={key}><i className="series-line" style={{ color: color[key] }} />{names[key]} <b className="figure">{pp(cumulative(key)[index])}</b></span>)}</>} />
      </div>
      <p className="note">Ogni periodo il rendimento si divide in {result.monetary ? "liquidità, " : ""}intercetta, fattori e residuo; i pezzi si sommano sul capitale accumulato fino a quel momento, quindi la somma torna esattamente. È un'attribuzione statistica con sensibilità fisse: il contributo dei singoli strumenti sta nell'Andamento del portafoglio.</p>
    </Card>

    <Fold title={result.configuration.frequency === "monthly" ? "Contributi mese per mese" : "Contributi settimana per settimana"} aside="TABELLA E RICONCILIAZIONE">
      <label className="field-stack compact-field fa-period-pick"><span>Periodo da esaminare</span>
        <select aria-label="Periodo da esaminare" value={periodIndex} onChange={(event) => setPeriodIndex(Number(event.target.value))}>
          {returns.periods.map((item, index) => <option key={item.end_date} value={index}>{formatDate(item.start_date)} – {formatDate(item.end_date)}</option>)}
        </select></label>
      <div className="table-wrap"><table className="data-table">
        <thead><tr><th>Componente</th><th className="num">Nel periodo</th><th className="num">Cumulato<span className="sub">sul capitale accumulato</span></th></tr></thead>
        <tbody>{keys.map((key) => <tr key={key}><td>{names[key]}</td>
          <td className="num">{pp(period.contributions[key] * 100, 2)}</td><td className="num">{pp(period.cumulative_contributions[key] * 100, 2)}</td></tr>)}</tbody>
        <tfoot><tr><td>{targetName}</td><td className="num">{formatSignedPercent(period.portfolio_return * 100, 2)}</td><td className="num">{formatSignedPercent(period.cumulative_return * 100, 2)}</td></tr></tfoot>
      </table></div>
      <p className="note">Partendo da capitale 1, ogni contributo si moltiplica per il capitale accumulato prima del periodo e si somma: la somma torna al rendimento composto. Scarto finale {precise(returns.reconciliation_error * 100)} pp, massimo per periodo {precise(returns.max_period_reconciliation_error * 100)} pp. Il capitale è un indice ponderato per il tempo, non il saldo del conto.</p>
    </Fold>

    <Card title="Da dove viene il rischio" aside={`volatilità annua ${basis}`}>
      <MeasureStrip boxed={false} items={[
        { label: "Volatilità", value: formatPercent(risk.volatility_annualized_pct, 1), detail: "del portafoglio nel periodo" },
        { label: "Dai fattori", value: formatPercent(systematic, 1), detail: "quella che i fattori riproducono" },
        { label: "Propria", value: formatPercent(own, 1), detail: "residua; le due non si sommano" },
      ]} />
      {risk.status === "near_zero_variance" ? <Caveat kind="limit">Varianza quasi nulla: quote del rischio non disponibili. I contributi assoluti restano nell'export.</Caveat>
        : <div className="fa-risk-rows" role="list" aria-label="Quote della volatilità">
          {risk.contributions.map((item) => <div className="fa-risk-row" role="listitem" key={item.key}>
            <span>{names[item.key] ?? item.key}</span>
            <span className="fa-risk-track" aria-hidden="true"><span style={{ width: `${Math.max(0, Math.min(100, item.share_pct ?? 0))}%`, background: item.key === "residual" ? "var(--seq-1)" : "var(--measured)" }} /></span>
            <span className="figure small">{item.volatility_contribution_annualized_pct == null ? "n.d." : `${formatNumber(item.volatility_contribution_annualized_pct, 2)} pp`}</span>
            <span className="figure small"><b>{item.share_pct == null ? "n.d." : formatPercent(item.share_pct, 0)}</b></span>
          </div>)}
        </div>}
      <p className="note">Quota del rischio, non del guadagno: un fattore può portare quasi tutta l'oscillazione anche dove ha portato poco rendimento. Le quote si sommano a 100 % ({formatPercent(shareSum, 0)}); una quota negativa vuol dire che quel fattore compensa gli altri.</p>
    </Card>

    <Fold title="Covarianze e riconciliazione" aside="β′Σβ · covarianze fra fattori">
      <p className="small">Covarianze campionarie centrate, divisore n − 1 ({risk.observations} osservazioni), nelle unità dei fattori. Contributo del fattore j = Cov(βⱼfⱼ, rendimento della regressione); residuo = Cov(residuo, rendimento). Quota = contributo / varianza totale; annualizzazione × {risk.periods_per_year}, senza correzione per l'autocorrelazione.</p>
      <ul className="small">{varianceRows.map(([label, value]) => <li key={label}>{label}: {precise(value)}</li>)}</ul>
      <p className="small">Varianze in rendimenti decimali al quadrato per periodo. Scarto della decomposizione {precise(risk.reconciliation_error)}; della somma dei contributi {precise(risk.contribution_reconciliation_error)}.</p>
      {result.monetary ? <p className="small">Il rischio sopra riguarda i rendimenti in eccesso. Per ritrovare la varianza del rendimento totale ({precise(risk.total_return_variance)}) si aggiungono la varianza monetaria ({precise(risk.risk_free_variance)}) e due volte la sua covarianza con il rendimento in eccesso ({precise(2 * risk.risk_free_target_covariance)}). Scarto {precise(risk.total_reconciliation_error)}.</p> : null}
    </Fold>
  </>;
}
