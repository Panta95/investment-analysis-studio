import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { listFactorSeries } from "../../api/factors";
import { getPortfolioRegression } from "../../api/portfolios";
import { TimeChart } from "../../components/charts/TimeChart";
import type { BenchmarkOption } from "../../components/ValueHistoryPanel";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { useHistoryRefresh } from "../../history/HistoryProvider";
import { decodeBenchmark } from "../../lib/benchmarks";
import { downloadJson } from "../../lib/downloads";
import { eligibleRiskFree } from "../../lib/factors";
import { errorMessage, formatDate, formatNumber, formatPercent, formatSignedPercent, plural } from "../../lib/format";
import type { PortfolioRegression, RegressionCoefficient, RegressionFrequency, RegressionRequest } from "../../types/regression";
import { pValue } from "../factor-analysis/model";
import { Certainty } from "../factor-analysis/parts";
import "../../styles/regression.css";
import { useAsyncResource } from "../../hooks/useAsyncResource";

const WINDOWS: Record<RegressionFrequency, number[]> = { weekly: [52, 104], monthly: [36, 60] };
const PERIODS: Record<RegressionFrequency, number> = { weekly: 52, monthly: 12 };
const word = (frequency: RegressionFrequency, count = 2) => frequency === "monthly" ? (count === 1 ? "mese" : "mesi") : (count === 1 ? "settimana" : "settimane");

/** Come segue il benchmark, a parole: il beta letto con una soglia larga. */
function betaReading(beta: number): string {
  if (beta < 0) return "si è mosso in senso opposto al benchmark";
  if (beta < 0.9) return "segue il benchmark ma con meno slancio";
  if (beta <= 1.1) return "si muove all'incirca come il benchmark";
  return "amplifica i movimenti del benchmark";
}

/** Il benchmark del grafico non si sceglie qui: il comando porta al selettore dell'andamento. */
function focusBenchmarkPicker() {
  const select = document.querySelector<HTMLSelectElement>('select[aria-label="Confronta con"]');
  select?.scrollIntoView({ block: "center", behavior: "smooth" });
  select?.focus({ preventScroll: true });
}

/**
 * La regressione del portafoglio sul suo benchmark, in fondo ad Andamento: il
 * benchmark è quello del grafico, salvato sul portafoglio. Prima la lettura in
 * chiaro e il beta nel tempo, poi i coefficienti in un pannello chiuso. Un
 * calcolo superato dai controlli resta visibile, spento, finché non si ricalcola.
 */
export default function RegressionPanel({ portfolioId, benchmarks, benchmark }: {
  portfolioId: string;
  benchmarks: BenchmarkOption[];
  benchmark: string;
}) {
  const [frequency, setFrequency] = useState<RegressionFrequency>("weekly");
  const [window, setWindow] = useState(52);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [riskFreeId, setRiskFreeId] = useState("");
  // Senza catalogo resta "Nessuno": la regressione funziona lo stesso.
  const catalog = useAsyncResource(listFactorSeries, []);
  const monetary = (catalog.data ?? []).filter((item) => item.current_revision && eligibleRiskFree(item.metadata));
  const [result, setResult] = useState<PortfolioRegression | null>(null);
  const [sent, setSent] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [changed, setChanged] = useState(false);
  const active = useRef<AbortController | null>(null);

  const choice = decodeBenchmark(benchmark);
  const benchmarkName = benchmarks.find((item) => item.value === benchmark)?.label;
  const request: RegressionRequest = {
    benchmark_card_id: choice?.kind === "card" ? choice.id : null,
    benchmark_portfolio_id: choice?.kind === "portfolio" ? choice.id : null,
    frequency, rolling_window: window, start: start || null, end: end || null,
    risk_free_series_id: riskFreeId || null,
    risk_free_revision_id: monetary.find((item) => item.id === riskFreeId)?.current_revision?.id ?? null,
  };
  const key = JSON.stringify(request);
  const stale = Boolean(result) && (changed || key !== sent);

  useHistoryRefresh(() => { active.current?.abort(); setLoading(false); setChanged(true); });
  useEffect(() => () => active.current?.abort(), []);

  async function calculate() {
    if (!choice) return;
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    setLoading(true);
    setError("");
    try {
      const data = await getPortfolioRegression(portfolioId, request, controller.signal);
      if (controller.signal.aborted) return;
      setResult(data); setSent(key); setChanged(false);
    } catch (cause) {
      if (!controller.signal.aborted) setError(errorMessage(cause));
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  function pickFrequency(next: RegressionFrequency) {
    setFrequency(next);
    setWindow(WINDOWS[next][0]);
    setError("");
  }

  const fit = result?.fit;
  const beta = fit?.coefficients.find((item) => item.name === "benchmark");
  const intercept = fit?.coefficients.find((item) => item.name === "intercept");
  const resultFrequency = result?.configuration.frequency ?? frequency;
  const periods = PERIODS[resultFrequency];
  const annual = (value: number | null | undefined) => value == null ? null : value * periods * 100;
  const alpha = Boolean(result?.risk_free);
  const shortHistory = /^Servono almeno/.test(error);
  const factorLink = `/analysis/factor-models?portfolio=${encodeURIComponent(portfolioId)}${choice?.kind === "card" ? `&benchmark=${encodeURIComponent(choice.id)}&frequency=${resultFrequency}` : ""}`;
  const warnings = result ? [...new Set([...result.fit.warnings, ...result.warnings])] : [];
  const unestimable = result?.rolling.filter((point) => point.reason).length ?? 0;
  const rolling = (result?.rolling ?? []).filter((point) => point.fit);
  const rollingBeta = rolling.map((point) => point.fit!.coefficients.find((item) => item.name === "benchmark"));

  const aside = [benchmarkName ? `contro ${benchmarkName}` : "nessun benchmark scelto",
    ...(fit && beta ? [`beta ${formatNumber(beta.estimate, 2)}`, `R² ${formatPercent(fit.r_squared * 100, 0)}`] : [])].join(" · ");

  return <details className="card fold regression-panel">
    <summary><h2>Regressione sul benchmark</h2><span className="fold-aside">{aside}</span></summary>
    <div className="fold-body reg-body">
      <p className="reg-benchmark">Benchmark <b>{benchmarkName ?? "nessuno"}</b>, quello del grafico qui sopra
        <button type="button" className="link-action" onClick={focusBenchmarkPicker}>Cambia nell'andamento</button></p>
      <form className="reg-controls" aria-label="Parametri della regressione" onSubmit={(event) => { event.preventDefault(); void calculate(); }}>
        <div className="field-stack compact-field"><span>Rendimenti</span>
          <SegmentedControl ariaLabel="Rendimenti" value={frequency} onChange={(value) => pickFrequency(value as RegressionFrequency)}
            options={[{ value: "weekly", label: "Settimanali" }, { value: "monthly", label: "Mensili" }]} /></div>
        <label className="field-stack compact-field"><span>Finestra mobile</span>
          <select value={window} onChange={(event) => setWindow(Number(event.target.value))}>
            {WINDOWS[frequency].map((size) => <option key={size} value={size}>{size} {word(frequency)}</option>)}
          </select></label>
        <label className="field-stack compact-field"><span>Riferimento monetario</span>
          <select aria-label="Riferimento monetario EUR" value={riskFreeId} onChange={(event) => setRiskFreeId(event.target.value)}>
            <option value="">Nessuno · rendimenti totali</option>
            {monetary.map((item) => <option key={item.id} value={item.id}>{item.metadata.name}</option>)}
          </select></label>
        <label className="field-stack compact-field reg-date"><span>Dal</span>
          <input type="date" value={start} max={end || undefined} onChange={(event) => setStart(event.target.value)} /></label>
        <label className="field-stack compact-field reg-date"><span>Al</span>
          <input type="date" value={end} min={start || undefined} onChange={(event) => setEnd(event.target.value)} /></label>
        <button type="submit" className="button button-primary reg-run" disabled={loading || !choice}>
          <Icon name="play" size={12} />{loading ? "Calcolo…" : "Calcola"}</button>
      </form>

      {!benchmarks.length ? <div className="verdict neutral"><Icon name="help" size={16} /><span>Aggiungi una scheda benchmark o un modello con prezzi storici per confrontare il portafoglio.</span></div>
        : !choice ? <div className="verdict neutral"><Icon name="help" size={16} /><span>Scegli un benchmark nel grafico dell'andamento qui sopra: la regressione usa quello.</span></div> : null}
      {error ? <div className={shortHistory ? "verdict warn" : "verdict warn reg-error"} role="alert"><Icon name="warn" size={16} />
        <span>{error}{shortHistory && frequency === "monthly" ? <> Con i rendimenti settimanali ne bastano 52: <button type="button" className="link-action" onClick={() => pickFrequency("weekly")}>usa i settimanali</button>.</> : null}</span></div> : null}
      {stale ? <div className="verdict neutral reg-stale-note"><Icon name="refresh" size={16} /><span>{changed ? "I dati del portafoglio sono cambiati" : "I parametri sono cambiati"}: il risultato qui sotto è del calcolo precedente. Premi Calcola per aggiornarlo.</span></div> : null}

      {result && fit && beta ? <div className={stale ? "reg-result is-stale" : "reg-result"}>
        <div className="reg-brief">
          <section className="card reg-card">
            <div className="card-head"><h2>In breve</h2><div className="card-aside figure">{plural(fit.observations, word(resultFrequency, 1), word(resultFrequency))} · {formatDate(fit.start_date)} – {formatDate(fit.end_date)}</div></div>
            <div className="reg-says">
              <div><span>Per ogni <b>+1 %</b> di {result.benchmark_name}, {result.portfolio_name} si è mosso in media di <b className="figure">{formatSignedPercent(beta.estimate, 2)}</b>: {betaReading(beta.estimate)}.</span>
                <Certainty low={beta.ci_low} high={beta.ci_high} /></div>
              <div><span>Il benchmark spiega il <b className="figure">{formatPercent(fit.r_squared * 100, 0)}</b> delle oscillazioni {resultFrequency === "monthly" ? "mensili" : "settimanali"}.</span><span /></div>
              {intercept ? <div><span>{alpha ? "Oltre il riferimento monetario e il benchmark (alfa)" : "Al netto del benchmark"} resta <b className={`figure ${fit.intercept_annualized_pct < 0 ? "loss" : fit.intercept_annualized_pct > 0 ? "gain" : ""}`}>{formatSignedPercent(fit.intercept_annualized_pct, 1)}</b> <b>l'anno</b>
                {annual(intercept.ci_low) != null && annual(intercept.ci_high) != null ? <>, fra {formatSignedPercent(annual(intercept.ci_low), 1)} e {formatSignedPercent(annual(intercept.ci_high), 1)}</> : null}.</span>
                <Certainty low={intercept.ci_low} high={intercept.ci_high} /></div> : null}
              <div><span>Oscillazione propria, non spiegata dal benchmark: <b className="figure">{formatPercent(fit.residual_volatility_pct, 1)}</b> <b>l'anno</b>.</span><span /></div>
            </div>
          </section>
          <section className="card reg-card" aria-label="Beta nel tempo">
            <div className="card-head"><h2>Beta nel tempo</h2><div className="card-aside">finestre di {plural(result.configuration.rolling_window, word(resultFrequency, 1), word(resultFrequency))}</div></div>
            {rolling.length > 1 ? <TimeChart dates={rolling.map((point) => point.date)} label={`Beta di ${result.portfolio_name} su ${result.benchmark_name} nel tempo`} height={200}
              format={(value, decimals) => formatNumber(value, Math.max(1, decimals))}
              series={[{ key: "beta", values: rollingBeta.map((item) => item?.estimate ?? null), color: "var(--measured)", width: 2 }]}
              band={{ lo: rollingBeta.map((item) => item?.ci_low ?? null), hi: rollingBeta.map((item) => item?.ci_high ?? null), color: "color-mix(in srgb, var(--measured) 22%, transparent)" }}
              refs={[{ value: 1, label: "come il benchmark" }]} include={[0.5, 1]}
              readout={(index) => <><span className="figure">{formatDate(rolling[index].date)}</span>
                <span>beta <b className="figure">{formatNumber(rollingBeta[index]?.estimate, 2)}</b></span>
                <span>intervallo <b className="figure">{rollingBeta[index]?.ci_low == null ? "n.d." : `${formatNumber(rollingBeta[index]!.ci_low, 2)} – ${formatNumber(rollingBeta[index]!.ci_high, 2)}`}</b></span></>} />
              : <p className="small muted">La finestra di {plural(result.configuration.rolling_window, word(resultFrequency, 1), word(resultFrequency))} è più lunga del campione: niente beta nel tempo. Accorcia la finestra o allarga il periodo.</p>}
            {unestimable ? <p className="note">{plural(unestimable, "finestra non stimabile", "finestre non stimabili")}: i motivi sono nell'esportazione.</p> : null}
          </section>
        </div>

        <details className="fold reg-fold">
          <summary><h3>Coefficienti in dettaglio</h3><span className="fold-aside">{warnings.length ? `errori robusti HAC · ${plural(warnings.length, "avvertenza", "avvertenze")}` : "errori robusti HAC"}</span></summary>
          <div className="table-scroll"><table className="data-table" aria-label="Coefficienti della regressione">
            <thead><tr><th>Coefficiente</th><th className="num">Stima</th><th className="num">IC 95 %</th><th className="num">p-value</th></tr></thead>
            <tbody>{fit.coefficients.map((coefficient: RegressionCoefficient) => {
              const isIntercept = coefficient.name === "intercept";
              const show = (value: number | null) => value == null ? "n.d." : isIntercept ? formatSignedPercent(value * 100, 3) : formatNumber(value, 3);
              return <tr key={coefficient.name}>
                <td><b>{isIntercept ? (alpha ? "Alfa" : "Intercetta") : `Beta ${result.benchmark_name}`}</b>
                  {isIntercept ? <span className="sub">per {word(resultFrequency, 1)}; annua {formatSignedPercent(fit.intercept_annualized_pct, 2)}, aritmetica</span> : null}</td>
                <td className="num">{show(coefficient.estimate)}</td>
                <td className="num">{show(coefficient.ci_low)} / {show(coefficient.ci_high)}</td>
                <td className="num">{pValue(coefficient.p_value)}</td>
              </tr>;
            })}</tbody>
          </table></div>
          <p className="note">R² corretto {formatPercent(fit.adjusted_r_squared * 100, 1)}. Minimi quadrati con intercetta; covarianza Newey–West (kernel di Bartlett, {plural(fit.hac_lags, "ritardo", "ritardi")}), correzione campionaria e distribuzione t. Rendimenti TWR ricostruiti dalle operazioni registrate, in euro, su periodi completi e un calendario comune, senza riempire i mancanti: dividendi, cedole e costi contano come nell'archivio. Un p-value basso non è la probabilità che l'esposizione esista; R² riguarda le oscillazioni, non la quota del guadagno.</p>
          {result.risk_free ? <p className="note">Riferimento monetario: {result.risk_free.metadata.name}, revisione {result.risk_free.revision.version} del {formatDate(result.risk_free.revision.created_at.slice(0, 10))}; il suo rendimento è tolto al portafoglio e al benchmark sulle stesse date. L'alfa dipende dal benchmark e non dimostra abilità di gestione.</p> : null}
          {warnings.length ? <ul className="reg-warnings">{warnings.map((message) => <li key={message}>{message}</li>)}</ul> : null}
        </details>

        <div className="reg-foot">
          <span className="small muted">Più fattori, contributi e scenari stanno nell'analisi fattoriale.</span>
          <span className="reg-foot-actions">
            <button type="button" className="button button-small" disabled={stale} onClick={() => downloadJson(result, `regressione-${portfolioId}.json`)}><Icon name="download" size={12} />Esporta JSON</button>
            <Link className="button button-small" to={factorLink}>Apri nell'analisi fattoriale<Icon name="right" size={12} /></Link>
          </span>
        </div>
      </div> : null}
      {!result ? <p className="small muted reg-intro">Come si sono mossi i rendimenti del portafoglio rispetto al benchmark del grafico. Il beta misura una sensibilità, non la quota investita. Servono almeno 52 settimane o 36 mesi di dati comuni; per sottrarre il rendimento monetario aggiorna l'€STR in <Link to="/analysis/factors">Dati e fonti</Link>.</p> : null}
    </div>
  </details>;
}
