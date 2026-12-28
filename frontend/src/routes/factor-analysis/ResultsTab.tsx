import { useState } from "react";

import { TimeChart } from "../../components/charts/TimeChart";
import SegmentedControl from "../../components/SegmentedControl";
import { Card } from "../../components/ui/Layout";
import { formatDate, formatNumber, formatPercent, formatSignedPercent, plural } from "../../lib/format";
import type { FactorAnalysisResult } from "../../types/factorAnalysis";
import { distinct, periodWord, pValue, sensitivityPhrase, tone } from "./model";
import { Certainty, Fold } from "./parts";

function Forest({ result, long }: { result: FactorAnalysisResult; long: Record<string, string> }) {
  const rows = result.factors.map((factor) => ({ factor, coefficient: result.fit.coefficients.find((item) => item.name === factor.key) }));
  const comparable = rows.filter((row) => row.factor.unit === "decimal_return" && row.coefficient);
  const bounds = comparable.flatMap((row) => [row.coefficient!.ci_low ?? row.coefficient!.estimate, row.coefficient!.ci_high ?? row.coefficient!.estimate]);
  const lo = Math.min(-0.2, ...bounds) - 0.05, hi = Math.max(1, ...bounds) + 0.05;
  const sx = (value: number) => (value - lo) / (hi - lo) * 100;
  const step = hi - lo > 2.5 ? 0.5 : 0.25;
  const ticks: number[] = [];
  for (let tick = Math.ceil(lo / step) * step; tick <= hi; tick += step) ticks.push(Math.round(tick * 100) / 100);
  return <div className="fa-forest" role="list" aria-label="Sensibilità ai fattori con l'intervallo al 95 %">
    {rows.map(({ factor, coefficient }) => {
      const estimate = coefficient?.estimate ?? 0;
      const low = coefficient?.ci_low, high = coefficient?.ci_high;
      const own = factor.unit !== "decimal_return";
      return <div className="fa-forest-row" role="listitem" key={factor.key}>
        <span className="fa-forest-label"><b>{factor.name}</b><small>{long[factor.key] && long[factor.key] !== factor.name ? long[factor.key] : factor.selection.source === "card" ? "strumento" : "serie del catalogo"}</small></span>
        {own ? <span className="small muted">scala propria: vedi i coefficienti</span>
          : <svg viewBox="0 0 100 24" preserveAspectRatio="none" height="24" aria-hidden="true">
            <rect x="0" y="0" width="100" height="24" className="fa-forest-plot" />
            <line x1={sx(0)} x2={sx(0)} y1="0" y2="24" className="fa-forest-zero" vectorEffect="non-scaling-stroke" />
            <line x1={sx(1)} x2={sx(1)} y1="0" y2="24" className="fa-forest-one" vectorEffect="non-scaling-stroke" />
            {low != null && high != null ? <rect x={sx(low)} width={Math.max(0.6, sx(high) - sx(low))} y="9" height="6" rx="1" className="fa-forest-ci" /> : null}
            <line x1={sx(estimate)} x2={sx(estimate)} y1="4" y2="20" className="fa-forest-point" vectorEffect="non-scaling-stroke" />
          </svg>}
        <span className="fa-forest-values"><b className="figure">{formatNumber(estimate, own ? 5 : 2)}</b>
          <small>{low != null && high != null ? `${formatNumber(low, own ? 5 : 2)} – ${formatNumber(high, own ? 5 : 2)}` : "intervallo n.d."}</small></span>
      </div>;
    })}
    {comparable.length ? <div className="fa-forest-scale" aria-hidden="true"><span /><div>
      {ticks.map((tick) => <span key={tick} style={{ left: `${sx(tick)}%` }}>{tick === 0 ? "0" : formatNumber(tick, 2).replace(/,?0+$/, "")}</span>)}
    </div><span /></div> : null}
  </div>;
}

/**
 * Risultati: in breve a parole (quota spiegata, una frase per fattore,
 * intercetta e oscillazione propria), le sensibilità con l'intervallo, le
 * esposizioni nel tempo e i coefficienti in un pannello chiuso.
 */
export default function ResultsTab({ result, targetName, long }: { result: FactorAnalysisResult; targetName: string; long: Record<string, string> }) {
  const { fit, configuration: config } = result;
  const perYear = config.frequency === "monthly" ? 12 : 52;
  const [rollKey, setRollKey] = useState(result.factors[0]?.key ?? "r2");
  const intercept = fit.coefficients.find((item) => item.name === "intercept");
  const iLow = intercept?.ci_low == null ? null : intercept.ci_low * perYear * 100;
  const iHigh = intercept?.ci_high == null ? null : intercept.ci_high * perYear * 100;
  const factorsWord = result.factors.length === 1 ? "il fattore" : `i ${result.factors.length} fattori`;
  const firstBeta = fit.coefficients.find((item) => item.name === result.factors[0]?.key)?.estimate;
  const returns = result.attribution.returns.compounded_return * 100;
  const volatility = result.attribution.risk.volatility_annualized_pct;
  const simple = result.comparison;
  const added = simple ? Math.round((fit.r_squared - simple.fit.r_squared) * 100) : 0;
  const words = periodWord(config.frequency);

  const rolling = result.rolling;
  const dates = rolling.map((point) => point.date);
  const isR2 = rollKey === "r2";
  const rollFactor = result.factors.find((item) => item.key === rollKey);
  const beta = rolling.map((point) => point.fit?.coefficients.find((item) => item.name === rollKey)?.estimate ?? null);
  const low = rolling.map((point) => point.fit?.coefficients.find((item) => item.name === rollKey)?.ci_low ?? null);
  const high = rolling.map((point) => point.fit?.coefficients.find((item) => item.name === rollKey)?.ci_high ?? null);
  const r2 = rolling.map((point) => point.fit ? point.fit.r_squared * 100 : null);
  const full = fit.coefficients.find((item) => item.name === rollKey)?.estimate;
  const nearZero = Math.min(...low.filter((value): value is number => value != null), 1) < 0.15;
  const own = rollFactor && rollFactor.unit !== "decimal_return";

  return <>
    <div className="fa-brief">
      <Card title="In breve" aside={`${plural(fit.observations, periodWord(config.frequency, 1), words)} · ${formatDate(fit.start_date)} – ${formatDate(fit.end_date)}`} className="fa-brief-card">
        <div className="fa-r2">
          <div><span className="figure figure-hero">{formatPercent(fit.r_squared * 100, 0)}</span>
            <span className="small muted">delle oscillazioni {config.frequency === "monthly" ? "mensili" : "settimanali"} si spiega con {factorsWord}</span></div>
          <div className="fa-r2-bar" aria-hidden="true"><span style={{ width: `${Math.max(0, Math.min(100, fit.r_squared * 100))}%` }} /></div>
        </div>
        <div className="fa-says">
          {result.factors.map((factor) => {
            const coefficient = fit.coefficients.find((item) => item.name === factor.key);
            if (!coefficient) return null;
            const phrase = sensitivityPhrase(factor, coefficient.estimate);
            return <div key={factor.key}><span>Per ogni <b>{phrase.per}</b> di <b>{factor.name}</b>, {targetName} si è mosso in media
              di <b className="figure">{phrase.effect}</b>{result.factors.length > 1 ? ", a parità degli altri" : ""}.</span>
              <Certainty low={coefficient.ci_low} high={coefficient.ci_high} /></div>;
          })}
          <div><span>Al netto dei fattori resta <b className={`figure ${tone(fit.intercept_annualized_pct)}`}>
            {formatSignedPercent(fit.intercept_annualized_pct, 1)}</b> <b>l'anno</b>
            {iLow != null && iHigh != null ? <>, fra {formatSignedPercent(iLow, 1)} e {formatSignedPercent(iHigh, 1)}</> : null}
            {distinct(iLow, iHigh) ? (fit.intercept_annualized_pct > 0
              ? ": un rendimento che i fattori scelti non spiegano, non per forza abilità."
              : ": costi o un rendimento che i fattori scelti non spiegano.")
              : ": non distinguibile da zero, quindi né abilità né costi nascosti."}</span>
            <Certainty low={iLow} high={iHigh} /></div>
          <div><span>Il resto, <b className="figure">{formatPercent(fit.residual_volatility_pct, 1)}</b> <b>l'anno</b> di oscillazione, è propria del portafoglio: {factorsWord} non la descrivono.</span><span /></div>
        </div>
        <p className="note">Sono associazioni nel periodo, non cause e non previsioni. I numeri sono sensibilità, non pesi
          {firstBeta != null && result.factors[0]?.unit === "decimal_return" ? `: ${formatNumber(firstBeta, 2)} su ${result.factors[0].name} non vuol dire ${formatPercent(firstBeta * 100, 0)} investito lì` : ""}.</p>
      </Card>
      <Card title="Sensibilità ai fattori" aside="punto: stima · barra: intervallo al 95 %" className="fa-brief-card">
        <Forest result={result} long={long} />
        <dl className="fa-facts">
          <div><dt>Rendimento nel periodo</dt><dd>{formatSignedPercent(returns, 1)} composto, in {config.currency === "EUR" ? "euro" : "dollari"}
            <small>volatilità annua {formatPercent(volatility, 1)}{result.return_basis === "excess_returns" ? " oltre il tasso monetario" : ""}</small></dd></div>
          {simple ? <div><dt>Modello semplice di confronto</dt><dd>solo {result.factors[0].name}
            <small>R² {formatPercent(simple.fit.r_squared * 100, 0)}: {added < 1 ? "gli altri fattori aggiungono meno di un punto" : `gli altri fattori aggiungono ${plural(added, "punto", "punti")}`}</small></dd></div> : null}
        </dl>
      </Card>
    </div>

    <Card title="Esposizioni nel tempo" aside={<SegmentedControl small ariaLabel="Esposizione da mostrare" value={rollKey} onChange={setRollKey}
      options={[...result.factors.map((factor) => ({ value: factor.key, label: factor.name })), { value: "r2", label: "R²" }]} />}>
      {rolling.length ? <>
        {isR2 ? <TimeChart dates={dates} label="R² della finestra mobile" format={(value, decimals) => `${formatNumber(value, decimals)} %`}
          series={[{ key: "r2", values: r2, color: "var(--measured)", width: 2 }]}
          refs={[{ value: fit.r_squared * 100, label: `intero periodo ${formatPercent(fit.r_squared * 100, 0)}` }]}
          readout={(index) => <><span className="figure">{formatDate(dates[index])}</span><span>R² della finestra <b className="figure">{r2[index] == null ? "n.d." : formatPercent(r2[index], 1)}</b></span></>} />
          : <TimeChart dates={dates} label={`Sensibilità a ${rollFactor?.name ?? ""} nel tempo`} format={(value, decimals) => formatNumber(value, decimals)}
            series={[{ key: "beta", values: beta, color: "var(--measured)", width: 2 }]}
            band={{ lo: low, hi: high, color: "color-mix(in srgb, var(--measured) 22%, transparent)" }}
            refs={full != null ? [{ value: full, label: `intero periodo ${formatNumber(full, own ? 4 : 2)}` }] : []}
            zero={nearZero}
            readout={(index) => <><span className="figure">{formatDate(dates[index])}</span>
              <span><i className="series-line" style={{ color: "var(--measured)" }} />{rollFactor?.name} <b className="figure">{beta[index] == null ? "n.d." : formatNumber(beta[index], own ? 4 : 2)}</b></span>
              <span><i className="fa-band-key" />intervallo al 95 % <b className="figure">{low[index] == null || high[index] == null ? "n.d." : `${formatNumber(low[index], own ? 4 : 2)} – ${formatNumber(high[index], own ? 4 : 2)}`}</b></span></>} />}
        <p className="note">Finestre di {plural(config.rolling_window, periodWord(config.frequency, 1), words)}: ogni punto usa solo i dati fino a quella data. Le finestre si sovrappongono, quindi due punti vicini non sono due prove indipendenti.</p>
      </> : <p className="empty-state">La finestra mobile di {config.rolling_window} periodi è più lunga del campione ({fit.observations}): accorciala in Modifica per vedere le esposizioni nel tempo.</p>}
    </Card>

    <Fold title="Coefficienti in dettaglio" aside="STIMA · ERRORE · IC 95 % · P-VALUE">
        <div className="table-wrap"><table className="data-table">
          <thead><tr><th>Coefficiente</th><th className="num">Stima</th><th className="num">Errore standard<span className="sub">robusto HAC, {plural(fit.hac_lags, "ritardo", "ritardi")}</span></th>
            <th className="num">IC 95 %</th><th className="num">t</th><th className="num">p-value</th></tr></thead>
          <tbody>{fit.coefficients.map((coefficient) => {
            const isIntercept = coefficient.name === "intercept";
            const factor = result.factors.find((item) => item.key === coefficient.name);
            const show = (value: number | null | undefined) => value == null ? "n.d." : isIntercept ? formatSignedPercent(value * 100, 3) : formatNumber(value, 4);
            const t = coefficient.standard_error ? coefficient.estimate / coefficient.standard_error : null;
            return <tr key={coefficient.name}>
              <td><b>{isIntercept ? "Intercetta" : factor?.name ?? coefficient.name}</b>
                <span className="sub">{isIntercept ? `per ${periodWord(config.frequency, 1)}; annua ${formatSignedPercent(fit.intercept_annualized_pct, 2)}, aritmetica`
                  : factor ? `${factor.transformation} · per ${sensitivityPhrase(factor, coefficient.estimate).per} del fattore, ${sensitivityPhrase(factor, coefficient.estimate).effect} sul portafoglio` : ""}</span></td>
              <td className="num">{show(coefficient.estimate)}</td>
              <td className="num">{coefficient.standard_error == null ? "n.d." : isIntercept ? formatPercent(coefficient.standard_error * 100, 3) : formatNumber(coefficient.standard_error, 4)}</td>
              <td className="num">{show(coefficient.ci_low)} / {show(coefficient.ci_high)}</td>
              <td className="num">{t == null ? "n.d." : formatNumber(t, 2)}</td>
              <td className="num">{pValue(coefficient.p_value)}</td>
            </tr>;
          })}</tbody>
        </table></div>
        <p className="note">R² {formatPercent(fit.r_squared * 100, 2)}, corretto {formatPercent(fit.adjusted_r_squared * 100, 2)}. Un p-value basso dice che il dato è poco compatibile con un coefficiente nullo; non è la probabilità che l'esposizione esista.</p>
    </Fold>
  </>;
}
