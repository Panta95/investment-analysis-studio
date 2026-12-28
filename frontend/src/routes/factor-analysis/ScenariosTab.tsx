import { useEffect, useRef, useState } from "react";

import { analyzeFactorScenarios } from "../../api/factors";
import { Card, MeasureStrip } from "../../components/ui/Layout";
import Icon from "../../components/ui/Icon";
import Switch from "../../components/ui/Switch";
import { errorMessage, formatDate, formatNumber, formatPercent, formatSignedPercent } from "../../lib/format";
import { parseDecimal } from "../../lib/transactionEntry";
import type { FactorAnalysisResult } from "../../types/factorAnalysis";
import type { FactorScenarioResult, HistoricalReplay, HistoricalSelection } from "../../types/factorScenarios";
import type { PortfolioSummary } from "../../types/portfolio";
import { monthYear, periodWord, pp, tone } from "./model";
import { Fold } from "./parts";

/** Gli episodi del backend (`factor_scenarios.WINDOWS`). */
const EPISODES = [
  { value: "covid", title: "Shock Covid", when: "febbraio–marzo 2020", start: "2020-02-01", end: "2020-03-31" },
  { value: "inflation_2022", title: "Azioni e tassi", when: "anno 2022", start: "2022-01-01", end: "2022-12-31" },
  { value: "financial_crisis", title: "Crisi finanziaria", when: "set 2008–mar 2009", start: "2008-09-01", end: "2009-03-31" },
] as const;

const shockUnit = (unit: string, kind: string) => unit === "basis_points" ? "pb" : kind === "macro_change" ? "pp" : "%";

function EpisodeBars({ rows }: { rows: { name: string; color: string; history: HistoricalReplay; observed: string }[] }) {
  const values = rows.flatMap((row) => [row.history.actual_compounded_return, row.history.reconstructed_compounded_return])
    .filter((value): value is number => value != null).map((value) => value * 100);
  const scale = Math.max(...values.map(Math.abs), 1) * 1.08;
  const bar = (label: string, value: number | null, color: string, hatched = false) => <div className="fa-hbar">
    <span>{label}</span>
    <span className="fa-hbar-track" aria-hidden="true">{value != null ? <span className={hatched ? "is-hatched" : undefined}
      style={{ width: `${Math.abs(value * 100) / scale * 100}%`, background: color }} /> : null}</span>
    <span className={`figure ${tone(value == null ? null : value * 100)}`}>{value == null ? "n.d." : formatSignedPercent(value * 100, 1)}</span>
  </div>;
  return <div className="fa-hbars">
    {rows.map((row) => <div className="fa-hbar-group" key={row.name}>
      <span className="fa-hbar-name"><i className="series-line" style={{ color: row.color }} />{row.name}</span>
      {bar(row.observed, row.history.actual_compounded_return, row.color)}
      {bar("ricostruito dai fattori", row.history.reconstructed_compounded_return, row.color, true)}
    </div>)}
  </div>;
}

/**
 * Scenari: il modulo a sinistra (episodio storico, confronto con un modello,
 * shock ipotetici) e a destra l'episodio, gli shock e il rischio rispetto al
 * modello. I risultati restano finché non si ricalcola, spenti se il modulo è
 * cambiato.
 */
export default function ScenariosTab({ analysis, portfolios, defaultObjective, disabledReason, onReport }: {
  analysis: FactorAnalysisResult;
  portfolios: PortfolioSummary[];
  defaultObjective?: string | null;
  /** Il calcolo dell'analisi non vale più: prima va rifatto quello. */
  disabledReason?: string | null;
  onReport: (report: FactorScenarioResult | null) => void;
}) {
  const models = portfolios.filter((item) => item.kind !== "real" && item.id !== analysis.configuration.portfolio_id);
  const [compare, setCompare] = useState(models.some((item) => item.id === defaultObjective));
  const [objective, setObjective] = useState(models.some((item) => item.id === defaultObjective) ? defaultObjective! : models[0]?.id ?? "");
  const [rebalancing, setRebalancing] = useState<"monthly" | "none">("monthly");
  const sampleStart = analysis.fit.start_date, sampleEnd = analysis.fit.end_date;
  const covered = (episode: (typeof EPISODES)[number]) => sampleStart <= episode.start && sampleEnd >= episode.end;
  const [historical, setHistorical] = useState<HistoricalSelection>(() => ({ episode: EPISODES.find(covered)?.value ?? "custom" }));
  const [withShock, setWithShock] = useState(false);
  const [shocks, setShocks] = useState<Record<string, string>>(Object.fromEntries(analysis.factors.map((factor) => [factor.key, "0"])));
  const [report, setReport] = useState<FactorScenarioResult | null>(null);
  const [formKey, setFormKey] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  const key = JSON.stringify([compare, objective, rebalancing, historical, withShock, withShock ? shocks : null]);
  const stale = Boolean(report) && key !== formKey;
  const frequency = analysis.configuration.frequency;

  async function calculate() {
    if (disabledReason) return;
    const values = Object.fromEntries(analysis.factors.map((factor) => [factor.key, parseDecimal(shocks[factor.key]) / (factor.unit === "basis_points" ? 1 : 100)]));
    if (withShock && Object.values(values).some((value) => !Number.isFinite(value))) { setError("Scrivi uno shock numerico per ogni fattore, anche zero."); return; }
    if (historical.episode === "custom" && (!historical.start || !historical.end)) { setError("Scegli le date del periodo personalizzato."); return; }
    active.current?.abort();
    const controller = new AbortController(); active.current = controller;
    setBusy(true); setError("");
    try {
      const value = await analyzeFactorScenarios({
        configuration: analysis.configuration, objective_portfolio_id: compare && objective ? objective : null,
        objective_rebalancing: rebalancing, historical, shock: withShock ? { values } : null,
      }, controller.signal);
      if (controller.signal.aborted) return;
      setReport(value); setFormKey(key); onReport(value);
    } catch (cause) { if (!controller.signal.aborted) setError(errorMessage(cause)); }
    finally { if (!controller.signal.aborted) setBusy(false); }
  }

  const primary = report?.primary, other = report?.objective;
  const history = report?.primary_history;
  const observed = (replay: HistoricalReplay) => replay.actual_kind === "observed_twr" ? "osservato" : "simulato";
  const episodeRows = report && history ? [
    { name: primary!.target.name, color: "var(--measured)", history, observed: observed(history) },
    ...(other && report.objective_history ? [{ name: other.target.name, color: "var(--chart-5)", history: report.objective_history, observed: observed(report.objective_history) }] : []),
  ] : [];
  const shockValue = (factorKey: string) => report?.configuration.shock?.values[factorKey] ?? 0;
  const shockScale = report?.primary_shock ? Math.max(...analysis.factors.flatMap((factor) => [
    Math.abs(report.primary_shock!.factor_contributions[factor.key] ?? 0), Math.abs(report.objective_shock?.factor_contributions[factor.key] ?? 0)]), 1e-9) * 1.1 : 1;

  return <div className="fa-scen-layout">
    <section className="card fa-scen-form" aria-label="Scenario">
      <div className="card-head"><h2>Scenario</h2></div>
      <fieldset className="fa-plain" disabled={busy}>
        <legend className="field-label">Episodio storico</legend>
        <div className="fa-options">
          {EPISODES.map((episode) => {
            const ok = covered(episode);
            return <label key={episode.value} className={ok ? "fa-option" : "fa-option is-off"}>
              <input type="radio" name="episode" value={episode.value} disabled={!ok} checked={historical.episode === episode.value}
                onChange={() => setHistorical({ episode: episode.value })} />
              <span><b>{episode.title}</b> · {episode.when}</span>
              <small>{ok ? "coperto dal campione" : sampleStart > episode.start ? `fuori dal campione, che inizia a ${monthYear(sampleStart)}` : `fuori dal campione, che finisce a ${monthYear(sampleEnd)}`}</small>
            </label>;
          })}
          <label className="fa-option">
            <input type="radio" name="episode" value="custom" checked={historical.episode === "custom"} onChange={() => setHistorical({ episode: "custom", start: sampleStart, end: sampleEnd })} />
            <span><b>Periodo personalizzato</b></span><small>{periodWord(frequency)} interi dentro il campione</small>
          </label>
        </div>
        {historical.episode === "custom" ? <div className="grid-2">
          <label className="field-stack compact-field"><span>Dal</span><input type="date" aria-label="Scenario dal" min={sampleStart} max={sampleEnd} value={historical.start ?? ""}
            onChange={(event) => setHistorical({ ...historical, start: event.target.value })} /></label>
          <label className="field-stack compact-field"><span>Al</span><input type="date" aria-label="Scenario al" min={historical.start ?? sampleStart} max={sampleEnd} value={historical.end ?? ""}
            onChange={(event) => setHistorical({ ...historical, end: event.target.value })} /></label>
        </div> : null}
        <div className="fa-scen-block">
          <Switch checked={compare} disabled={!models.length} onChange={setCompare}>Confronta con un modello</Switch>
          {!models.length ? <small className="field-note">Non hai modelli da confrontare.</small> : null}
          {compare ? <div className="grid-2">
            <label className="field-stack compact-field"><span>Modello</span><select aria-label="Modello da confrontare" value={objective} onChange={(event) => setObjective(event.target.value)}>
              {models.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
            <label className="field-stack compact-field"><span>Ribilanciamento</span><select aria-label="Ribilanciamento del modello" value={rebalancing} onChange={(event) => setRebalancing(event.target.value as "monthly" | "none")}>
              <option value="monthly">Mensile</option><option value="none">Nessuno</option></select></label>
          </div> : null}
        </div>
        <div className="fa-scen-block">
          <Switch checked={withShock} onChange={setWithShock}>Shock ipotetici in {frequency === "monthly" ? "un mese" : "una settimana"}</Switch>
          {withShock ? <>
            <div className="fa-shock-rows">{analysis.factors.map((factor) => <label className="fa-shock-row" key={factor.key}>
              <span>{factor.name}<small>{factor.unit === "basis_points" ? "variazione in punti base" : factor.kind === "macro_change" ? "variazione in punti" : "rendimento del fattore"}</small></span>
              <input inputMode="decimal" aria-label={`Shock ${factor.name}`} value={shocks[factor.key]} onChange={(event) => setShocks({ ...shocks, [factor.key]: event.target.value })} />
              <span className="muted small">{shockUnit(factor.unit, factor.kind)}</span>
            </label>)}</div>
            <p className="note">Tutti insieme, nello stesso periodo. Zero vuol dire fattore fermo. Per un ETF obbligazionario conta il suo prezzo, non i tassi: +100 pb sui tassi non si scrive in un campo in %.</p>
          </> : null}
        </div>
        {error ? <div className="error-banner" role="alert">{error}</div> : null}
        {disabledReason ? <p className="small warn-text">{disabledReason}</p> : null}
        <button type="button" className="button button-primary" disabled={busy || Boolean(disabledReason)} onClick={() => void calculate()}>
          <Icon name="play" size={12} />{busy ? "Calcolo in corso…" : "Calcola gli scenari"}</button>
      </fieldset>
    </section>

    <div className={stale ? "fa-scen-results is-stale" : "fa-scen-results"} aria-busy={busy}>
      {!report ? <Card title="Risultati degli scenari"><p className="empty-state">Scegli un episodio, se vuoi un modello da confrontare e degli shock, poi premi Calcola gli scenari. Nessuna posizione viene modificata.</p></Card> : <>
        {stale ? <p className="small warn-text">Hai cambiato lo scenario: sotto vedi ancora il calcolo di prima.</p> : null}
        <Card title={report.historical_window.name} aside={`${formatDate(report.historical_window.start)} – ${formatDate(report.historical_window.end)}`}>
          {history?.status === "available" ? <EpisodeBars rows={episodeRows} /> : null}
          {episodeRows.map((row) => row.history.reason ? <p key={row.name} className="small warn-text">{row.name}: {row.history.reason}</p> : null)}
          <p className="note">{history?.actual_kind === "observed_twr" ? "Osservato: il rendimento che il portafoglio ha avuto davvero." : "Simulato: come sarebbe andata la composizione in quel periodo."} Ricostruito: intercetta + sensibilità × fattori di allora{primary?.monetary ? " + tasso monetario" : ""}, senza il residuo; usa sensibilità stimate anche su anni successivi, quindi non è ciò che si poteva prevedere allora.</p>
          {history?.points.length ? <details className="fold fa-inner-fold"><summary><h3>{frequency === "monthly" ? "Mese per mese" : "Settimana per settimana"}</h3></summary>
            <div className="table-wrap"><table className="data-table">
              <thead><tr><th>Periodo</th><th className="num">{primary!.target.name}</th><th className="num">ricostruito</th>
                {other && report.objective_history ? <><th className="num">{other.target.name}</th><th className="num">ricostruito</th></> : null}
                {primary!.monetary ? <th className="num">Monetario</th> : null}</tr></thead>
              <tbody>{history.points.map((point, index) => {
                const twin = report.objective_history?.points[index];
                return <tr key={point.end_date}><td>{formatDate(point.start_date)} – {formatDate(point.end_date)}</td>
                  <td className="num">{formatSignedPercent(point.actual_return * 100, 2)}</td><td className="num">{formatSignedPercent(point.reconstructed_return * 100, 2)}</td>
                  {other && twin ? <><td className="num">{formatSignedPercent(twin.actual_return * 100, 2)}</td><td className="num">{formatSignedPercent(twin.reconstructed_return * 100, 2)}</td></> : null}
                  {primary!.monetary ? <td className="num">{point.risk_free_return == null ? "n.d." : formatSignedPercent(point.risk_free_return * 100, 3)}</td> : null}</tr>;
              })}</tbody>
            </table></div></details> : null}
        </Card>

        {report.primary_shock ? <section className="card" aria-label="Impatto degli shock ipotetici">
          <div className="card-head"><h2>Shock ipotetici · {frequency === "monthly" ? "un mese" : "una settimana"}</h2><div className="card-aside">solo sensibilità × shock</div></div>
          <div className="fa-versus">
            <div><span className="label">{primary!.target.name}</span><span className={`figure figure-xl ${tone(report.primary_shock.total_impact * 100)}`}>{formatSignedPercent(report.primary_shock.total_impact * 100, 1)}</span>
              <span className="small muted">effetto lineare degli shock</span></div>
            {other && report.objective_shock ? <div><span className="label">{other.target.name}</span><span className={`figure figure-xl ${tone(report.objective_shock.total_impact * 100)}`}>{formatSignedPercent(report.objective_shock.total_impact * 100, 1)}</span>
              <span className="small muted">{pp((report.primary_shock.total_impact - report.objective_shock.total_impact) * 100)} per {primary!.target.name} rispetto al modello</span></div> : null}
          </div>
          <div className="table-wrap"><table className="data-table">
            <thead><tr><th>Fattore</th><th className="num">Shock</th><th>Effetto su {primary!.target.name}</th><th className="num" aria-label="Contributo" />{other ? <th className="num">Su {other.target.name}</th> : null}</tr></thead>
            <tbody>{analysis.factors.map((factor) => {
              const contribution = report.primary_shock!.factor_contributions[factor.key] ?? 0;
              const width = Math.abs(contribution) / shockScale * 50;
              const shown = factor.unit === "basis_points" ? shockValue(factor.key) : shockValue(factor.key) * 100;
              const beta = primary!.fit.coefficients.find((item) => item.name === factor.key)?.estimate;
              return <tr key={factor.key}><td><b>{factor.name}</b><span className="sub">sensibilità {formatNumber(beta, 2)}</span></td>
                <td className="num">{formatNumber(shown, 1)} {shockUnit(factor.unit, factor.kind)}</td>
                <td className="fa-shock-bar"><span className="contrib-bar" aria-hidden="true"><span className={contribution >= 0 ? "contrib-gain" : "contrib-loss"}
                  style={{ left: contribution >= 0 ? "50%" : `${50 - width}%`, width: `${width}%` }} /></span></td>
                <td className={`num ${tone(contribution * 100, 2)}`}>{pp(contribution * 100, 2)}</td>
                {other && report.objective_shock ? <td className="num">{pp((report.objective_shock.factor_contributions[factor.key] ?? 0) * 100, 2)}</td> : null}</tr>;
            })}</tbody>
          </table></div>
          <p className="note">Non è una perdita massima né una previsione e non ha una probabilità: dice solo quanto pesano gli shock con le sensibilità stimate.
            {report.primary_shock.outside_sample_keys.length ? ` Lo shock su ${report.primary_shock.outside_sample_keys.map((item) => analysis.factors.find((factor) => factor.key === item)?.name ?? item).join(", ")} è fuori da quanto osservato nel campione: è un'estrapolazione.` : " Gli shock rientrano in quanto osservato nel campione."}
            {report.primary_shock.outside_linear_range ? " Un effetto lineare di −100 % o peggio esce dal significato di un rendimento: non è una perdita realizzabile." : ""}</p>
        </section> : null}

        {other && report.active_risk ? <section className="card" aria-label="Rischio rispetto al modello">
          <div className="card-head"><h2>Rischio rispetto a {other.target.name}</h2><div className="card-aside">stesso campione, stessi fattori</div></div>
          <MeasureStrip boxed={false} items={[
            { label: primary!.target.name, value: formatPercent(primary!.attribution.risk.volatility_annualized_pct, 1), detail: "volatilità annua" },
            { label: other.target.name, value: formatPercent(other.attribution.risk.volatility_annualized_pct, 1), detail: "volatilità annua" },
            { label: "Scostamento", value: formatPercent(report.active_risk.tracking_error_annualized_pct, 1), detail: "quanto si allontanano l'uno dall'altro in un anno" },
          ]} />
          <div className="table-wrap"><table className="data-table">
            <thead><tr><th>Fattore</th><th className="num">{primary!.target.name}</th><th className="num">{other.target.name}</th><th className="num">Differenza</th></tr></thead>
            <tbody>{analysis.factors.map((factor) => <tr key={factor.key}><td><b>{factor.name}</b></td>
              <td className="num">{formatNumber(primary!.fit.coefficients.find((item) => item.name === factor.key)?.estimate, 2)}</td>
              <td className="num">{formatNumber(other.fit.coefficients.find((item) => item.name === factor.key)?.estimate, 2)}</td>
              <td className="num"><b>{formatNumber(report.active_risk!.beta_differences[factor.key], 2)}</b></td></tr>)}</tbody>
          </table></div>
          <p className="note">Lo scostamento (tracking error) è la volatilità della differenza dei rendimenti, non la differenza fra le due volatilità. Le sensibilità sono ristimate sul campione comune ai due, quindi possono differire dall'analisi di sopra. Nessuna operazione viene proposta.</p>
        </section> : null}

        <Fold title="Fonti e campioni degli scenari" aside="TECNICO">
          <ul className="small">{[primary!, ...(other ? [other] : [])].map((item) => <li key={item.target.name}><b>{item.target.name}</b>: {item.fit.observations} osservazioni, {formatDate(item.fit.start_date)} – {formatDate(item.fit.end_date)}.
            {item.target.weights.length ? ` Composizione del ${formatDate(item.target.snapshot_date)}: ${item.target.weights.map((weight) => `${weight.name} ${formatPercent(weight.weight_pct, 1)}`).join(", ")}.` : ""}</li>)}</ul>
          {report.active_risk ? <p className="small">Varianza della differenza: sistematica {report.active_risk.systematic_variance.toExponential(3)} + residua {report.active_risk.residual_variance.toExponential(3)} + 2 × covarianza {(2 * report.active_risk.systematic_residual_covariance).toExponential(3)}; scarto {report.active_risk.reconciliation_error.toExponential(3)}.</p> : null}
          {[...new Set(report.warnings)].map((warning) => <p key={warning} className="small muted">{warning}</p>)}
        </Fold>
      </>}
    </div>
  </div>;
}
