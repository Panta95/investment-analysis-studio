import { Fragment, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { getAutomationRuns } from "../../api/automation";
import Icon from "../../components/ui/Icon";
import { Pill } from "../../components/ui/Pill";
import { errorMessage, formatDate, formatInteger } from "../../lib/format";
import type { AutomationRun } from "../../types/automation";
import { formatSize } from "../users/model";
import { STATUSES, TARGETS, formatMoment } from "./model";

const PAGE = 50;

/**
 * Il registro delle esecuzioni con i filtri per tipo, esito e strumento; il
 * dettaglio si apre nella riga. Si aggiorna ogni 10 secondi a pagina visibile.
 */
export function RunsTab() {
  const [target, setTarget] = useState("");
  const [outcome, setOutcome] = useState("");
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const [runs, setRuns] = useState<AutomationRun[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let stopped = false;
    async function load() {
      if (document.hidden) return;
      try {
        const result = await getAutomationRuns(limit, { target, outcome, q: query });
        if (!stopped) { setRuns(result.results); setError(""); }
      } catch (cause) {
        if (!stopped) setError(errorMessage(cause));
      }
    }
    const delay = window.setTimeout(() => void load(), query ? 250 : 0);
    const timer = window.setInterval(() => void load(), 10000);
    return () => { stopped = true; window.clearTimeout(delay); window.clearInterval(timer); };
  }, [target, outcome, query, limit]);

  return <section className="card">
    <div className="automation-toolbar">
      <label className="field-stack compact-field"><span>Tipo</span>
        <select value={target} onChange={(event) => { setTarget(event.target.value); setLimit(PAGE); }}>
          <option value="">Tutti</option>
          {Object.entries(TARGETS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <label className="field-stack compact-field"><span>Esito</span>
        <select value={outcome} onChange={(event) => { setOutcome(event.target.value); setLimit(PAGE); }}>
          <option value="">Tutti</option>
          <option value="error">Errori</option>
          <option value="pending">In attesa</option>
          <option value="updated">Aggiornati</option>
          <option value="unchanged">Invariati o non necessari</option>
        </select>
      </label>
      <label className="field-stack compact-field automation-search"><span>Strumento</span>
        <input type="search" value={query} placeholder="Filtra per nome" onChange={(event) => { setQuery(event.target.value); setLimit(PAGE); }} />
      </label>
      <span className="automation-toolbar-end"><Pill tone="measured">si aggiorna ogni 10 s</Pill></span>
    </div>
    {error ? <div className="error-banner" role="alert">{error}</div> : null}
    {runs === null ? <p className="muted">Caricamento del registro…</p> : <div className="table-scroll">
      <table className="data-table automation-runs">
        <thead><tr><th>Quando</th><th>Cosa</th><th>Tipo</th><th>Esito</th><th><span className="sr-only">Dettagli</span></th></tr></thead>
        <tbody>
          {runs.map((run) => {
            const isOpen = open === run.id;
            const [label, tone] = STATUSES[run.status] ?? [run.status, "neutral"];
            return <Fragment key={run.id}>
              <tr className={`clickable-row${isOpen ? " is-open" : ""}`} onClick={() => setOpen(isOpen ? null : run.id)}>
                <td className="figure">{formatMoment(run.started_at)}</td>
                <td><b>{run.label}</b></td>
                <td>{TARGETS[run.target] ?? run.target}</td>
                <td><Pill tone={tone}>{label}</Pill></td>
                <td className="num">
                  <button type="button" className="icon-button row-chevron" aria-expanded={isOpen}
                    aria-label={`${isOpen ? "Chiudi i dettagli" : "Dettagli"} · ${run.label}`}
                    onClick={(event) => { event.stopPropagation(); setOpen(isOpen ? null : run.id); }}>
                    <Icon name="right" />
                  </button>
                </td>
              </tr>
              {isOpen ? <tr className="detail-row"><td /><td colSpan={4}><RunDetail run={run} /></td></tr> : null}
            </Fragment>;
          })}
          {!runs.length ? <tr><td colSpan={5} className="muted">{target || outcome || query ? "Nessuna esecuzione con questi filtri." : "Nessuna esecuzione registrata. Accendi gli aggiornamenti automatici per iniziare."}</td></tr> : null}
        </tbody>
      </table>
    </div>}
    {runs && runs.length >= limit ? <div className="more-row">
      <span>Le ultime {formatInteger(limit)} esecuzioni</span>
      <button type="button" className="button button-small" onClick={() => setLimit((value) => value + PAGE)}>Mostra altre 50</button>
    </div> : null}
  </section>;
}

function RunDetail({ run }: { run: AutomationRun }) {
  const { result } = run;
  const facts: [string, string][] = [];
  if (run.expected_date) facts.push(["Seduta attesa", formatDate(run.expected_date)]);
  if (result.as_of) facts.push(["Data del portafoglio", formatDate(result.as_of)]);
  if (result.rows !== undefined) facts.push(["Titoli acquisiti", formatInteger(result.rows)]);
  if (result.removed_snapshots) facts.push(["Snapshot eliminati dalla conservazione", formatInteger(result.removed_snapshots)]);
  if (result.filename) facts.push(["File", result.filename]);
  if (result.size_bytes) facts.push(["Dimensione", formatSize(result.size_bytes)]);
  if (run.finished_at) facts.push(["Concluso", formatMoment(run.finished_at)]);
  const failed = run.status === "error" || run.status === "interrupted";
  return <div className="automation-detail">
    <p>{result.message ?? (run.status === "running" ? "Acquisizione in corso." : "Nessun messaggio.")}</p>
    {facts.length ? <dl className="automation-facts">{facts.map(([term, value]) => <div key={term}><dt>{term}</dt><dd className="figure">{value}</dd></div>)}</dl> : null}
    {failed ? <Link className="button button-small" to={`/diagnostics?reference=${encodeURIComponent(run.id)}`}>Apri in Diagnostica</Link> : null}
  </div>;
}
