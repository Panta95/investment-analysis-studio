import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import SegmentedControl from "../../components/SegmentedControl";
import { Card, MeasureStrip } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import Switch from "../../components/ui/Switch";
import { formatDate, formatInteger, formatNumber } from "../../lib/format";
import type { BandPoint, ConstructionResult, ConstructionRun } from "../../types/construction";
import { deflate, percentText, REBALANCING_LABELS } from "./model";

type BandKey = Exclude<keyof BandPoint, "month">;

const euro0 = (value: number) => `${formatInteger(Math.round(value))} €`;
const signedLoss = (value: number) => value > 0 ? `−${percentText(value)}` : `+${percentText(-value)}`;

/** Il ventaglio dei percentili nel tempo, con la lettura al passaggio del mouse. */
function FanChart({ result, capital, real }: { result: ConstructionResult; capital: number; real: boolean }) {
  const host = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(880);
  const [hover, setHover] = useState<number | null>(null);
  useEffect(() => {
    if (!host.current) return;
    const observer = new ResizeObserver((entries) => setWidth(Math.max(320, entries[0].contentRect.width)));
    observer.observe(host.current);
    return () => observer.disconnect();
  }, []);
  const points = result.bands;
  const value = (point: BandPoint, key: BandKey) => deflate(point[key], point.month, result.inflation_pct, real);
  const H = 280, m = { l: 64, r: 14, t: 10, b: 26 };
  const last = points[points.length - 1]?.month || 1;
  const hi = Math.max(...points.map((point) => value(point, "p95"))) * 1.04;
  const lo = Math.min(...points.map((point) => value(point, "p05")), capital) * 0.92;
  const x = (month: number) => m.l + month / last * (width - m.l - m.r);
  const y = (amount: number) => m.t + (1 - (amount - lo) / (hi - lo)) * (H - m.t - m.b);
  const line = (key: BandKey) => points.map((point, i) => `${i ? "L" : "M"}${x(point.month).toFixed(1)},${y(value(point, key)).toFixed(1)}`).join("");
  const area = (upper: BandKey, lower: BandKey) => line(upper) + [...points].reverse().map((point) => `L${x(point.month).toFixed(1)},${y(value(point, lower)).toFixed(1)}`).join("") + "Z";
  const span = hi - lo;
  const raw = span / 5, magnitude = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map((f) => f * magnitude).find((s) => s >= raw) ?? raw;
  const ticks: number[] = [];
  for (let tick = Math.ceil(lo / step) * step; tick <= hi; tick += step) ticks.push(tick);
  const years = Math.round(last / 12);
  const every = years > 12 ? 3 : 2;
  const shown = points[hover ?? points.length - 1];
  const at = shown.month ? `${formatNumber(shown.month / 12, shown.month % 12 ? 1 : 0)} anni` : "oggi";
  return <div>
    <div className="lab-fan-legend">
      <span><i className="lab-key-outer" />5°–95° percentile</span><span><i className="lab-key-inner" />25°–75°</span>
      <span><i className="lab-key-line" />mediana</span><span><i className="lab-key-dash" />capitale iniziale</span>
      <span className="lab-fan-read figure" aria-live="polite">{at} · mediana <b>{euro0(value(shown, "p50"))}</b> · 5°–95° {euro0(value(shown, "p05"))} – {euro0(value(shown, "p95"))}</span>
    </div>
    <div className="lab-fan" ref={host}>
      <svg viewBox={`0 0 ${width} ${H}`} height={H} role="img" aria-label="Ventaglio dei percentili del capitale"
        onPointerMove={(event) => {
          const rect = event.currentTarget.getBoundingClientRect();
          const px = (event.clientX - rect.left) * width / rect.width;
          const month = (px - m.l) / (width - m.l - m.r) * last;
          let best = 0;
          points.forEach((point, i) => { if (Math.abs(point.month - month) < Math.abs(points[best].month - month)) best = i; });
          setHover(best);
        }}
        onPointerLeave={() => setHover(null)}>
        <rect x={m.l} y={m.t} width={width - m.l - m.r} height={H - m.t - m.b} className="lab-fan-plot" />
        {ticks.map((tick) => <g key={tick}>
          <line x1={m.l} x2={width - m.r} y1={y(tick)} y2={y(tick)} className="lab-fan-grid" />
          <text x={m.l - 8} y={y(tick) + 4} textAnchor="end">{formatInteger(Math.round(tick / 1000))}k €</text>
        </g>)}
        {Array.from({ length: years + 1 }, (_, k) => k).filter((k) => k % every === 0).map((k) =>
          <text key={k} x={x(k * 12)} y={H - 6} textAnchor={k === years ? "end" : k ? "middle" : "start"}>{k ? `${k} anni` : "oggi"}</text>)}
        <path d={area("p95", "p05")} className="lab-fan-outer" />
        <path d={area("p75", "p25")} className="lab-fan-inner" />
        <line x1={m.l} x2={width - m.r} y1={y(capital)} y2={y(capital)} className="lab-fan-capital" />
        <path d={line("p50")} className="lab-fan-median" />
        {hover != null ? <line x1={x(shown.month)} x2={x(shown.month)} y1={m.t} y2={H - m.b} className="lab-fan-guide" /> : null}
      </svg>
    </div>
  </div>;
}

/**
 * Risultati: il ventaglio dell'allocazione e dello scenario scelti, con la
 * fascia di misure e il potere d'acquisto; le allocazioni a confronto
 * raggruppate per scenario; da dove viene il rischio; fonte, costi e limiti.
 */
export default function ResultsTab({ run }: { run: ConstructionRun }) {
  const config = run.snapshot.configuration;
  const rows = run.result?.results ?? [];
  const [allocationId, setAllocationId] = useState(config.allocations[0]?.id ?? "");
  const [scenarioId, setScenarioId] = useState(config.scenarios[0]?.id ?? "");
  const [reference, setReference] = useState(config.allocations[0]?.id ?? "");
  const [real, setReal] = useState(false);
  const selected = rows.find((row) => row.allocation_id === allocationId && row.scenario_id === scenarioId) ?? rows[0];
  if (!selected) return <Card title="Risultati"><p className="empty-state">Il calcolo non ha prodotto risultati.</p></Card>;
  const final = selected.bands[selected.bands.length - 1];
  const at = (key: BandKey) => deflate(final[key], final.month, selected.inflation_pct, real);
  const referenceMedian = (scenario: string) => rows.find((row) => row.scenario_id === scenario && row.allocation_id === reference)?.terminal_median;
  const loss = real ? selected.probability_real_loss_pct : selected.probability_loss_pct;
  const allocationName = config.allocations.find((item) => item.id === selected.allocation_id)?.name ?? selected.allocation_name;
  const scenarioName = config.scenarios.find((item) => item.id === selected.scenario_id)?.name ?? selected.scenario_name;

  return <>
    <section className="card lab-projection" aria-label="Proiezione del capitale">
      <div className="card-head">
        <h2>Proiezione del capitale</h2>
        <div className="card-aside">
          {config.allocations.length > 1 ? <SegmentedControl small ariaLabel="Allocazione" value={selected.allocation_id} onChange={setAllocationId}
            options={config.allocations.map((item) => ({ value: item.id, label: item.name }))} /> : null}
          <select className="select-compact" aria-label="Scenario" value={selected.scenario_id} onChange={(event) => setScenarioId(event.target.value)}>
            {config.scenarios.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
          <Switch checked={real} onChange={setReal}>Potere d'acquisto</Switch>
        </div>
      </div>
      <MeasureStrip boxed={false} items={[
        { label: `Mediana a ${config.years} anni`, value: euro0(at("p50")), detail: real ? "in euro di oggi" : "nominale" },
        { label: "5° percentile", value: euro0(at("p05")), detail: "1 percorso su 20 finisce sotto" },
        { label: "95° percentile", value: euro0(at("p95")), detail: "1 su 20 finisce sopra" },
        { label: "Chiudere in perdita", value: <span className={loss > 5 ? "warn-text" : undefined}>{percentText(loss)}</span>, detail: `dei percorsi, ${real ? "al netto dell'inflazione" : "nominale"}` },
        { label: "Massimo ribasso", value: <span className="loss">−{percentText(selected.drawdown_median_pct, 0)}</span>, detail: `mediano · −${percentText(selected.drawdown_p95_pct, 0)} nel 5 % peggiore` },
      ]} />
      <FanChart key={`${selected.allocation_id}/${selected.scenario_id}`} result={selected} capital={config.capital} real={real} />
      <p className="note">I percentili di anni diversi non sono un solo percorso: la mediana a 5 anni e quella a {config.years} vengono da percorsi diversi.{real ? ` Inflazione costante del ${percentText(selected.inflation_pct)} all'anno.` : ""}</p>
    </section>

    <Card title="Allocazioni a confronto" aside={config.allocations.length > 1 ? <select className="select-compact" aria-label="Allocazione di riferimento" value={reference} onChange={(event) => setReference(event.target.value)}>
      {config.allocations.map((item) => <option key={item.id} value={item.id}>Riferimento: {item.name}</option>)}
    </select> : null}>
      <div className="table-wrap" role="region" tabIndex={0} aria-label="Confronto di allocazioni e scenari">
        <table className="data-table lab-compare">
          <thead><tr>
            <th>Allocazione</th>
            <th className="num">Rendimento<span className="sub">aritmetico, dopo i costi</span></th>
            <th className="num">Volatilità</th><th className="num">5°</th><th className="num">Mediana</th><th className="num">95°</th>
            <th className="num">Δ mediana<span className="sub">dal riferimento</span></th>
            <th className="num">Perdita<span className="sub">nominale · reale</span></th>
            <th className="num">Coda 5 %<span className="sub">perdita media</span></th>
          </tr></thead>
          <tbody>{config.scenarios.map((scenario) => [
            <tr className="group-row" key={scenario.id}><td colSpan={9}>{scenario.name}{scenario.original ? <span className="muted"> · originale</span> : null}</td></tr>,
            ...config.allocations.map((allocation) => {
              const row = rows.find((item) => item.scenario_id === scenario.id && item.allocation_id === allocation.id);
              if (!row) return null;
              const isRef = allocation.id === reference;
              const delta = row.terminal_median - (referenceMedian(scenario.id) ?? row.terminal_median);
              const chosen = row === selected;
              return <tr key={`${scenario.id}/${allocation.id}`} className={`clickable-row${chosen ? " is-selected" : ""}`} aria-selected={chosen}
                onClick={() => { setAllocationId(allocation.id); setScenarioId(scenario.id); }}>
                <td className="lab-indent"><button type="button" className="row-name lab-row-button" onClick={(event) => { event.stopPropagation(); setAllocationId(allocation.id); setScenarioId(scenario.id); }}>
                  {allocation.name}</button>{isRef && config.allocations.length > 1 ? <> <Pill plain>riferimento</Pill></> : null}</td>
                <td className="num figure">{percentText(row.arithmetic_pct)}</td>
                <td className="num figure">{percentText(row.volatility_pct)}</td>
                <td className="num figure">{euro0(row.terminal_p05)}</td>
                <td className="num figure"><b>{euro0(row.terminal_median)}</b></td>
                <td className="num figure">{euro0(row.terminal_p95)}</td>
                <td className={`num figure${isRef ? " muted" : delta > 0 ? " gain" : delta < 0 ? " loss" : ""}`}>{isRef ? "—" : `${delta >= 0 ? "+" : "−"}${euro0(Math.abs(delta))}`}</td>
                <td className="num figure">{percentText(row.probability_loss_pct)} · {percentText(row.probability_real_loss_pct)}</td>
                <td className="num figure">{signedLoss(row.expected_shortfall_pct)}</td>
              </tr>;
            }),
          ])}</tbody>
        </table>
      </div>
      <p className="note">Clicca una riga per vederla nel grafico. "Perdita" è la probabilità simulata di chiudere sotto il capitale iniziale; "coda 5 %" è la perdita media nel 5 % dei percorsi peggiori (con il segno più è un guadagno anche lì).</p>
    </Card>

    <div className="grid-2">
      <Card title="Da dove viene il rischio" aside={<span className="small muted">{allocationName} · {scenarioName}</span>}>
        <div className="lab-risk-rows">{selected.risk_contributions.filter((item) => item.weight_pct > 0).map((item) => <div className="lab-risk-row" key={item.asset_id}>
          <span>{item.name}</span>
          <span className="lab-risk-bars" aria-hidden="true">
            <span className="lab-risk-weight" style={{ width: `${Math.min(100, item.weight_pct)}%` }} />
            <span className="lab-risk-share" style={{ width: `${Math.min(100, Math.max(0, item.risk_pct ?? 0))}%` }} />
          </span>
          <span className="figure small">{percentText(item.weight_pct, 0)}</span>
          <span className="figure small"><b>{item.risk_pct == null ? "n.d." : percentText(item.risk_pct, 0)}</b></span>
        </div>)}</div>
        <div className="legend lab-risk-legend"><span><i className="legend-dot lab-risk-weight" />peso</span><span><i className="legend-dot lab-risk-share" />quota del rischio (della varianza)</span></div>
      </Card>
      <Card title="Fonte, costi e limiti">
        <div className="small muted lab-notes">
          <p>Simulazione dell'app sulle ipotesi {run.snapshot.edition.name} (dati al {formatDate(run.snapshot.edition.as_of)}), non il modello del gestore. Rendimenti lognormali, mesi indipendenti, parametri costanti dentro ogni scenario: code estreme e cambi di regime possono essere sottostimati.</p>
          <p>{euro0(config.capital)} iniziali per {config.years} anni, ribilanciamento {REBALANCING_LABELS[config.rebalancing].toLowerCase()}. Costi: quelli mostrati in Verifica e simula; imposte, commissioni di negoziazione e slippage esclusi. Rendimento e volatilità della tabella sono annui ai pesi iniziali, non il rendimento composto della simulazione. Il 5° percentile non è un limite alle perdite.</p>
          {run.snapshot.warnings.map((warning) => <p key={warning}>{warning}</p>)}
          <p>{formatInteger(run.result?.paths ?? 10000)} percorsi · seed {config.seed} · metodologia {run.snapshot.methodology}. Per gli scenari storici e fattoriali c'è l'<Link to="/analysis/factor-models">Analisi fattoriale</Link>.</p>
        </div>
      </Card>
    </div>
  </>;
}
