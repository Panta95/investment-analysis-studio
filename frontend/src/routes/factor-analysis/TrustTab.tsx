import { Link } from "react-router-dom";

import { PeriodBars } from "../../components/charts/TimeChart";
import Icon from "../../components/ui/Icon";
import { HeatTable } from "../../components/ui/Heat";
import { Card } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { formatDate, formatNumber, formatPercent, formatSignedPercent, plural } from "../../lib/format";
import type { FactorAnalysisResult } from "../../types/factorAnalysis";
import { allWarnings, minimumFor, monthYear, periodWord, pValue } from "./model";
import { Fold } from "./parts";

/**
 * Affidabilità: se i fattori aggiungono qualcosa fuori campione, i periodi che
 * pesano sulla stima, i controlli sui residui con una frase e una pillola,
 * fonti e avvertenze in pannelli chiusi.
 */
export default function TrustTab({ result, long }: { result: FactorAnalysisResult; long: Record<string, string> }) {
  const { fit, diagnostics: diag, validation, comparison, configuration: config } = result;
  const words = periodWord(config.frequency);
  const count = result.factors.length;
  const factorsWord = count === 1 ? "il fattore" : `i ${count} fattori`;
  const many = comparison != null;
  const better = many ? validation.rmse_pct != null && comparison.validation.rmse_pct != null && validation.rmse_pct < comparison.validation.rmse_pct
    : validation.r_squared_vs_mean != null && validation.r_squared_vs_mean > 0;
  const flagged = new Set(diag.influential.map((item) => item.date));
  const residualDates = result.sample.map((row) => row.end_date);
  const residuals = result.sample.map((row) => (row.residual ?? 0) * 100);
  const vifs = result.factors.map((factor) => diag.vif[factor.key]).filter((value): value is number => value != null);
  const maxVif = vifs.length ? Math.max(...vifs) : null;
  const minimum = minimumFor(config.frequency, count);
  const labels = Object.fromEntries(result.factors.map((factor) => [factor.key, factor.name]));
  const warnings = allWarnings(result);
  const excluded = result.target.excluded ?? [];
  const marketMove = (date: string) => {
    const row = result.sample.find((item) => item.end_date === date);
    const first = result.factors[0] && row ? Math.abs(row.factors[result.factors[0].key] ?? 0) : 0;
    return result.factors[0]?.unit === "decimal_return" && first > (config.frequency === "monthly" ? 0.08 : 0.04);
  };

  return <>
    <Card title={count === 1 ? "Il fattore spiega fuori campione?" : `${count === 2 ? "I due" : `I ${count}`} fattori aggiungono qualcosa?`} aside="verifica fuori campione">
      {validation.status === "available" ? <>
        <div className={better ? "verdict ok" : "verdict warn"}><Icon name={better ? "ok" : "warn"} /><span>
          {many ? better
            ? <>Sì. Stimando con i periodi precedenti e provando sul successivo, {factorsWord} sbagliano in media <b>{formatPercent(validation.rmse_pct, 2)}</b> per {periodWord(config.frequency, 1)} contro <b>{formatPercent(comparison.validation.rmse_pct, 2)}</b> del solo {result.factors[0].name}.</>
            : <>No: fuori campione il solo {result.factors[0].name} sbaglia meno ({formatPercent(comparison.validation.rmse_pct, 2)} contro {formatPercent(validation.rmse_pct, 2)}). Gli altri fattori descrivono il passato ma non aiutano a leggere il periodo dopo.</>
            : better ? <>Sì: provando ogni {periodWord(config.frequency, 1)} con la stima dei precedenti, il fattore fa meglio della media storica.</>
              : <>No: fuori campione il fattore non fa meglio della media storica.</>}</span></div>
        <div className="table-wrap"><table className="data-table">
          <thead><tr><th>Modello</th><th className="num">R² corretto<span className="sub">nel campione</span></th>
            <th className="num">Errore fuori campione<span className="sub">medio, per {periodWord(config.frequency, 1)}</span></th>
            <th className="num">Meglio della media storica<span className="sub">R² fuori campione</span></th></tr></thead>
          <tbody>
            <tr><td><b>{count === 1 ? result.factors[0].name : `${count} fattori`}</b><span className="sub">la configurazione in uso</span></td>
              <td className="num">{formatPercent(fit.adjusted_r_squared * 100, 1)}</td>
              <td className={many && better ? "num best" : "num"}>{formatPercent(validation.rmse_pct, 2)}</td>
              <td className="num">{validation.r_squared_vs_mean == null ? "n.d." : formatPercent(validation.r_squared_vs_mean * 100, 1)}</td></tr>
            {comparison ? <tr><td><b>Solo {result.factors[0].name}</b><span className="sub">il primo fattore</span></td>
              <td className="num">{formatPercent(comparison.fit.adjusted_r_squared * 100, 1)}</td>
              <td className={!better ? "num best" : "num"}>{formatPercent(comparison.validation.rmse_pct, 2)}</td>
              <td className="num">{comparison.validation.r_squared_vs_mean == null ? "n.d." : formatPercent(comparison.validation.r_squared_vs_mean * 100, 1)}</td></tr> : null}
          </tbody>
        </table></div>
        <p className="note">Stima sui primi {validation.training_observations} {words}, poi {validation.observations} verifiche aggiungendo un periodo alla volta. I fattori del periodo verificato sono quelli osservati: verifica la relazione, non prevede i mercati.</p>
      </> : <div className="verdict neutral"><Icon name="help" /><span>{validation.reason ?? "Verifica fuori campione non disponibile."}</span></div>}
    </Card>

    <div className="grid-2 fa-trust-grid">
      <Card title={`${config.frequency === "monthly" ? "Mesi" : "Settimane"} che pesano sulla stima`} aside={`${diag.influential_count} su ${fit.observations}, nessuno escluso`}>
        <PeriodBars dates={residualDates} values={residuals} flagged={(index) => flagged.has(residualDates[index])} label="Residui per periodo"
          format={(value, decimals) => `${formatNumber(value, decimals)} %`}
          readout={(index) => <><span className="figure">{formatDate(residualDates[index])}</span>
            <span>residuo <b className="figure">{formatSignedPercent(residuals[index], 2)}</b></span>
            {flagged.has(residualDates[index]) ? <Pill tone="estimate">pesa sulla stima</Pill> : null}</>} />
        <p className="small muted">Se il periodo è un errore, controlla prezzi e operazioni; se è un evento vero, un fattore in più può descriverlo. Nessun periodo viene tolto da solo.</p>
        <div className="fa-influential">{diag.influential.slice(0, 3).map((item) => {
          const residual = result.sample.find((row) => row.end_date === item.date)?.residual;
          return <div key={item.date}><span className="figure">{monthYear(item.date)}</span>
            <span>{residual == null ? "Residuo n.d." : <><b>{formatSignedPercent(residual * 100, 2)}</b> rispetto a quanto dicono i fattori</>}, in un periodo {marketMove(item.date) ? "estremo" : "normale"} per i mercati.
              <span className="fa-tech">studentizzato {formatNumber(item.studentized_residual, 2)} · distanza di Cook {formatNumber(item.cooks_distance, 3)}</span></span></div>;
        })}</div>
      </Card>
      <Card title="Controlli sui residui" aside="indizi, non verdetti">
        <div className="fa-checks">
          {count > 1 ? <div><b>Fattori sovrapposti</b>
            <span>{maxVif == null ? "Non calcolabile: due fattori sono quasi la stessa serie." : maxVif < 2.5 ? "No: ogni fattore porta un'informazione sua, le sensibilità sono leggibili una per una."
              : maxVif < 5 ? "In parte: alcuni fattori si muovono insieme, leggi le sensibilità con cautela." : "Sì: due fattori si muovono insieme e le loro sensibilità sono instabili."}
              <span className="fa-tech">VIF {result.factors.map((factor) => `${factor.name} ${formatNumber(diag.vif[factor.key], 2)}`).join(" · ")}</span></span>
            {maxVif != null && maxVif < 2.5 ? <Pill tone="measured">bassa</Pill> : maxVif != null && maxVif < 5 ? <Pill tone="neutral">moderata</Pill> : <Pill tone="estimate">alta</Pill>}</div> : null}
          <div><b>Errori a catena</b>
            <span>{diag.autocorrelation_p_value != null && diag.autocorrelation_p_value < 0.05 ? "Gli errori di un periodo tendono a ripetersi nei successivi: l'incertezza è già calcolata con errori robusti." : "Gli errori di un periodo non sembrano trascinarsi nei successivi."}
              <span className="fa-tech">Ljung–Box, {diag.autocorrelation_lags} ritardi: p {pValue(diag.autocorrelation_p_value)}</span></span>
            {diag.autocorrelation_p_value != null && diag.autocorrelation_p_value < 0.05 ? <Pill tone="estimate">da notare</Pill> : <Pill tone="measured">nessun segnale</Pill>}</div>
          <div><b>Errori più ampi in certi periodi</b>
            <span>{diag.heteroskedasticity_p_value != null && diag.heteroskedasticity_p_value < 0.05 ? "Nei periodi agitati il modello sbaglia di più: anche questo è coperto dagli errori robusti." : "L'ampiezza degli errori non cambia in modo evidente con i fattori."}
              <span className="fa-tech">Koenker–Breusch–Pagan: p {pValue(diag.heteroskedasticity_p_value)}</span></span>
            {diag.heteroskedasticity_p_value != null && diag.heteroskedasticity_p_value < 0.05 ? <Pill tone="estimate">da notare</Pill> : <Pill tone="measured">nessun segnale</Pill>}</div>
          <div><b>Storia sufficiente</b>
            <span>{plural(fit.observations, periodWord(config.frequency, 1), words)}, ne servono almeno {minimum} con {plural(count, "fattore", "fattori")}. La finestra mobile di {config.rolling_window} dà {plural(result.rolling.length, "stima", "stime")}.
              {result.excluded_periods ? ` ${plural(result.excluded_periods, "periodo escluso", "periodi esclusi")} per dati mancanti.` : ""}</span>
            {fit.observations >= minimum * 1.5 ? <Pill tone="measured">ok</Pill> : <Pill tone="estimate">appena</Pill>}</div>
        </div>
        {count > 1 ? <div className="fa-heat"><div className="section-title">Quanto si muovono insieme i fattori</div>
          <HeatTable label="Correlazioni fra i fattori" keys={diag.keys} labels={labels}
            value={(row, column) => diag.correlation[diag.keys.indexOf(row)]?.[diag.keys.indexOf(column)] ?? null}
            cell={(row, column, value) => row === column ? "1" : value == null ? "" : formatNumber(value, 2)} /></div> : null}
      </Card>
    </div>

    <Fold title="Fonti, revisioni e unità" aside={plural(result.factors.length + (result.monetary ? 1 : 0), "SERIE", "SERIE")}>
      <div className="table-wrap"><table className="data-table">
        <thead><tr><th>Serie</th><th>Usata come</th><th>Trasformazione</th><th>Fonte e revisione</th></tr></thead>
        <tbody>
          {[...result.factors.map((factor) => ({ factor, use: factor.selection.role })), ...(result.monetary ? [{ factor: result.monetary, use: "monetary" as const }] : [])].map(({ factor, use }) =>
            <tr key={factor.key}><td><b>{factor.name}</b>{long[factor.key] && long[factor.key] !== factor.name ? <span className="sub">{long[factor.key]}</span> : null}</td><td>{use === "monetary" ? "Riferimento monetario" : "Fattore"}</td>
              <td className="small">{factor.transformation}</td>
              <td className="small">{factor.revision ? `${factor.metadata?.source ?? "catalogo"} · revisione ${factor.revision.version}` : "prezzi rettificati in cache al calcolo"}</td></tr>)}
        </tbody>
      </table></div>
      <p className="note">Le serie del catalogo stanno in <Link to="/analysis/factors">Dati e fonti</Link>; una configurazione salvata resta sulla revisione che ha usato.</p>
    </Fold>
    <Fold title="Metodo, limiti e avvertenze" aside={plural(warnings.length + excluded.length + 1, "NOTA", "NOTE")}>
      <ul className="fa-notes small">
        <li>Minimi quadrati con intercetta; errori robusti HAC (kernel di Bartlett, {plural(fit.hac_lags, "ritardo", "ritardi")}, scelti con la regola automatica), distribuzione t.</li>
        {excluded.length ? <li>{excluded.map((item) => `${item.name} (${formatPercent(item.weight_pct, 1)})`).join(", ")}: obbligazioni dirette o certificati, fuori dalla simulazione; gli altri pesi sono riproporzionati a 100 %.</li> : null}
        {warnings.map((warning) => <li key={warning}>{warning}</li>)}
      </ul>
    </Fold>
  </>;
}
