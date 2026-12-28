import { useEffect, useState } from "react";

import { previewConstruction } from "../../api/construction";
import Icon from "../../components/ui/Icon";
import SidePanel from "../../components/ui/SidePanel";
import WarnStrip from "../../components/ui/WarnStrip";
import { errorMessage, formatNumber, formatPercent, plural } from "../../lib/format";
import type { ConstructionConfig, ConstructionPreview, ConstructionRun } from "../../types/construction";
import { configurationIssues, COST_SOURCE_LABELS, type CostSource } from "./model";

/**
 * Verifica e simula in un passo: il pannello chiede subito la verifica al
 * server e mostra pesi e costi effettivi, le rettifiche da accettare se la
 * matrice ridotta non è valida, poi avvia il calcolo e ne segue l'avanzamento.
 */
export default function VerifyPanel({ config, saveFirst, run, busy, onStart, onCancelRun, onClose }: {
  config: ConstructionConfig;
  /** Il progetto ha modifiche (o non è mai stato salvato): si salva prima del calcolo. */
  saveFirst: boolean;
  /** Il calcolo partito da questo pannello, mentre gira. */
  run?: ConstructionRun;
  busy: boolean;
  onStart: (preview: ConstructionPreview, accepted: boolean) => Promise<void>;
  onCancelRun: () => void;
  onClose: () => void;
}) {
  const issues = configurationIssues(config);
  const [preview, setPreview] = useState<ConstructionPreview>();
  const [error, setError] = useState("");
  const [accepted, setAccepted] = useState(false);
  const [checking, setChecking] = useState(false);
  const running = run?.status === "running";

  useEffect(() => {
    if (issues.length) return;
    let active = true;
    setChecking(true);
    previewConstruction(config)
      .then((result) => { if (active) setPreview(result); })
      .catch((currentError) => { if (active) setError(errorMessage(currentError)); })
      .finally(() => { if (active) setChecking(false); });
    return () => { active = false; };
    // La verifica vale per la bozza con cui si apre il pannello.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const corrections = preview?.snapshot.corrections ?? [];
  const canStart = Boolean(preview) && !busy && !running && (!corrections.length || accepted);
  const runs = config.scenarios.length * config.allocations.length;

  return <SidePanel title="Verifica e simula" wide onClose={onClose} footer={running
    ? <button type="button" className="button" onClick={onCancelRun}>Annulla simulazione</button>
    : <>
      <button type="button" className="button button-primary" disabled={!canStart} onClick={() => void onStart(preview!, accepted)}>
        <Icon name="play" />{saveFirst ? "Salva e avvia simulazione" : "Avvia simulazione"}</button>
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
    </>}>
    <div className="panel-form">
      {issues.length ? <div className="warn-strip warn-strip-estimate" role="status">
        <div className="warn-strip-line"><Icon name="warn" /><div className="warn-strip-text"><b>Prima del calcolo:</b> {issues.join(" ")}</div></div>
      </div> : null}
      {checking ? <p className="small muted" role="status">Verifica delle ipotesi…</p> : null}
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      {preview ? <>
        <section aria-label="Pesi e costi del calcolo">
          <h3 className="section-title-sm">Pesi e costi del calcolo</h3>
          <table className="data-table data-table-compact">
            <thead><tr><th>Voce</th><th className="num">Peso</th><th className="num">Costo</th></tr></thead>
            <tbody>{preview.snapshot.allocations.map((allocation) => [
              <tr className="group-row" key={allocation.id}><td colSpan={3}>{allocation.name}</td></tr>,
              ...allocation.positions.map((position, index) => <tr key={`${allocation.id}-${index}`}>
                <td className="lab-indent">{position.name}<span className="sub">{COST_SOURCE_LABELS[position.cost_source as CostSource] ?? position.cost_source}</span></td>
                <td className="num figure">{formatPercent(position.weight_pct, 1)}</td>
                <td className="num figure">{position.cost_pct == null ? "—" : formatPercent(position.cost_pct)}</td>
              </tr>),
            ])}</tbody>
          </table>
        </section>
        <WarnStrip tone="info" items={preview.snapshot.warnings} />
        {corrections.length ? <>
          <div className="warn-strip warn-strip-estimate" role="status"><div className="warn-strip-line"><Icon name="warn" />
            <div className="warn-strip-text"><b>Correlazioni da rettificare</b> in {plural(corrections.length, "scenario", "scenari")}: la matrice ridotta alle classi usate non è valida e va corretta di poco per il calcolo.</div></div></div>
          {corrections.map((correction) => <details className="fold" key={correction.scenario_id}>
            <summary>{correction.scenario_name} · scarto massimo {formatNumber(correction.effective_max, 4)}</summary>
            <div className="fold-body">
              <p className="small muted">Correzione aritmetica {formatNumber(correction.arithmetic_max, 6)}, logaritmica {formatNumber(correction.log_max, 6)}.</p>
              <div className="table-wrap lab-scroll"><table className="data-table data-table-compact">
                <thead><tr><th>Classe</th>{preview.snapshot.assets.map((asset) => <th key={asset.id}>{asset.name}</th>)}</tr></thead>
                <tbody>{correction.effective_correlation.map((row, i) => <tr key={i}><th>{preview.snapshot.assets[i].name}</th>
                  {row.map((value, j) => <td key={j} className="num figure">{formatNumber(correction.original_correlation[i][j], 3)} → {formatNumber(value, 3)}</td>)}</tr>)}</tbody>
              </table></div>
            </div>
          </details>)}
          <label className="check-line"><input type="checkbox" checked={accepted} disabled={running} onChange={(event) => setAccepted(event.target.checked)} />
            Accetto le rettifiche mostrate per questo calcolo</label>
        </> : <div className="alloc-status"><Icon name="ok" /><span>Correlazioni valide per le classi usate: nessuna rettifica da accettare.</span></div>}
        <p className="small muted">{plural(config.scenarios.length, "scenario", "scenari")} × {plural(config.allocations.length, "allocazione", "allocazioni")}: {formatNumber(runs, 0)} simulazioni da 10.000 percorsi mensili su {config.years} anni, con gli stessi shock per tutte le allocazioni. Il calcolo usa solo i dati già conservati.{saveFirst ? " Il progetto si salva prima, così i risultati restano legati a queste ipotesi." : ""}</p>
      </> : null}
      {running ? <div className="lab-progress" role="status">
        <progress value={run.progress} max={1} aria-label="Avanzamento della simulazione" />
        <span className="small muted">Simulazione in corso · {formatPercent(run.progress * 100, 0)}. Puoi chiudere il pannello: il calcolo continua.</span>
      </div> : null}
    </div>
  </SidePanel>;
}
