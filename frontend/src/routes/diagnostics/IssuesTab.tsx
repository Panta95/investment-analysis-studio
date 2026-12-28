import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import type { DiagnosticIssue, DiagnosticIssuePage } from "../../api/diagnostics";
import { MeasureStrip } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import { formatInteger } from "../../lib/format";
import { formatMoment } from "../automation/model";
import { FiltersBar } from "./FiltersBar";
import { issueSource, PROVIDERS, slotHour, type DiagnosticsFilters } from "./model";

const count = (n: number, one: string, many: string) => `${formatInteger(n)} ${n === 1 ? one : many}`;

function resolved(n: number, total: number) {
  if (!total) return "nessuno nel periodo";
  if (!n) return "nessuno risolto";
  return `${count(n, "risolto", "risolti")} da un esito successivo`;
}

/**
 * I problemi: la fascia che riassume, i filtri, poi una riga per problema con
 * l'azione suggerita, le ultime 24 ore disegnate e lo stato aperto o risolto.
 */
export function IssuesTab({ page, filters, onFilters, onEvents, pager }: {
  page: DiagnosticIssuePage | null;
  filters: DiagnosticsFilters;
  onFilters: (changes: Partial<DiagnosticsFilters>) => void;
  onEvents: (issue: DiagnosticIssue) => void;
  pager: ReactNode;
}) {
  const summary = page?.summary;
  const top = summary?.top_provider;
  return <>
    {summary ? <MeasureStrip className="diag-band" items={[
      { label: "Errori", value: <span className={summary.errors ? "loss" : undefined}>{formatInteger(summary.errors)}</span>, detail: resolved(summary.errors_resolved, summary.errors) },
      { label: "Avvisi", value: <span className={summary.warnings ? "diag-warn" : undefined}>{formatInteger(summary.warnings)}</span>, detail: resolved(summary.warnings_resolved, summary.warnings) },
      { label: "Tentativi", value: formatInteger(summary.attempts), detail: count(summary.events, "riga di registro", "righe di registro") },
      { label: "Più colpito", value: <span className="diag-word">{top ? PROVIDERS[top.provider] ?? top.provider : "—"}</span>, detail: top ? `${count(top.attempts, "tentativo fallito", "tentativi falliti")} nel periodo` : "nessun provider coinvolto" }
    ]} /> : null}
    <section className="card">
      <FiltersBar filters={filters} onChange={onFilters} />
      {page?.truncated ? <p className="diag-alert" role="alert">Riepilogo parziale: restringi il periodo o i filtri per conteggi completi.</p> : null}
      {!page ? <p className="muted">Caricamento dei problemi…</p> : <div className="table-scroll">
        <table className="data-table diag-issues">
          <thead><tr>
            <th><span className="sr-only">Gravità</span></th><th>Problema</th><th>Ultime 24 ore</th>
            <th className="num">Tentativi</th><th>Prima · ultima</th><th>Stato</th><th><span className="sr-only">Azioni</span></th>
          </tr></thead>
          <tbody>
            {page.issues.map((issue) => <IssueRow key={issue.id} issue={issue} onEvents={onEvents} />)}
            {!page.issues.length ? <tr><td colSpan={7} className="muted">Nessun problema con questi filtri. Gli esiti ordinari sono nel Registro eventi.</td></tr> : null}
          </tbody>
        </table>
      </div>}
      {pager}
      <p className="note">I tentativi contano le prove distinte, non le righe del registro. Un problema è risolto quando un’acquisizione successiva dello stesso tipo va a buon fine.</p>
    </section>
  </>;
}

function IssueRow({ issue, onEvents }: { issue: DiagnosticIssue; onEvents: (issue: DiagnosticIssue) => void }) {
  const error = issue.level === "ERROR";
  const hours = issue.hours ?? [];
  const peak = Math.max(1, ...hours);
  const recent = hours.reduce((sum, value) => sum + value, 0);
  return <tr className={`diagnostics-issue diag-${error ? "err" : "wrn"}`}>
    <td className="diag-level-cell"><span className={`lvl lvl-${error ? "err" : "wrn"}`}>{error ? "ERRORE" : "AVVISO"}</span></td>
    <td className="diag-issue-main">
      <b>{issue.title}</b>
      <span className="sub">{issueSource(issue)}</span>
      <span className="diag-action">{issue.action}</span>
      <span className="sub figure">{issue.code}</span>
    </td>
    <td>
      <div className={`diag-hours${error ? "" : " diag-hours-wrn"}`} role="img"
        aria-label={`Tentativi nelle ultime 24 ore: ${recent}`}>
        {hours.map((value, slot) => <span key={slot} className={value ? "on" : undefined}
          style={{ height: value ? `${Math.max(35, (value / peak) * 100)}%` : "18%" }}
          title={`${slotHour(slot)} · ${value} ${value === 1 ? "tentativo" : "tentativi"}`} />)}
      </div>
    </td>
    <td className="num">{formatInteger(issue.attempt_count)}<span className="sub">{count(issue.event_count, "evento", "eventi")}</span></td>
    <td className="figure diag-when">{formatMoment(issue.first_seen)}<span className="sub">{formatMoment(issue.last_seen)}</span></td>
    <td>{issue.last_success_at
      ? <><Pill tone="measured">risolto</Pill><span className="sub">esito riuscito {formatMoment(issue.last_success_at)}</span></>
      : <Pill tone={error ? "loss" : "estimate"}>aperto</Pill>}</td>
    <td className="num">
      <div className="diag-row-actions">
        <button type="button" className="button button-small" onClick={() => onEvents(issue)} aria-label={`Eventi di ${issue.title}`}>Eventi</button>
        {issue.card_id ? <Link className="button button-small button-quiet" to={`/instruments/${encodeURIComponent(issue.card_id)}`}>Scheda</Link> : null}
      </div>
    </td>
  </tr>;
}
