import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { diagnosticEvents, diagnosticExportUrl, diagnosticIssues, diagnosticStatus, setDiagnosticDebug } from "../api/diagnostics";
import type { DiagnosticEvent, DiagnosticIssue, DiagnosticIssuePage, DiagnosticStatus } from "../api/diagnostics";
import Icon from "../components/ui/Icon";
import { PageHead } from "../components/ui/Layout";
import { Pill } from "../components/ui/Pill";
import WarnStrip from "../components/ui/WarnStrip";
import ViewTabs, { TabCount } from "../components/ui/ViewTabs";
import { errorMessage, formatInteger, formatTime } from "../lib/format";
import { EventsTab } from "./diagnostics/EventsTab";
import { IssuesTab } from "./diagnostics/IssuesTab";
import { DIAGNOSTICS_TABS, EMPTY_FILTERS, filtersQuery, parseDiagnosticsTab, type DiagnosticsFilters, type DiagnosticsTab } from "./diagnostics/model";
import { ProviderTestsTab } from "./diagnostics/ProviderTestsTab";
import { SystemTab } from "./diagnostics/SystemTab";

/**
 * La Diagnostica a quattro linguette: Problemi, Registro eventi, Test dei
 * provider e Sistema. Il debug sta nella testata, accanto a "Scarica report";
 * i filtri sono condivisi da Problemi e Registro. Si aggiorna ogni 5 secondi.
 */
export default function DiagnosticsPage() {
  const [params, setParams] = useSearchParams();
  const linked = params.get("reference");
  const tab = parseDiagnosticsTab(params.get("tab"), linked);
  const [filters, setFilters] = useState<DiagnosticsFilters>({ ...EMPTY_FILTERS, reference: linked ?? "" });
  const [status, setStatus] = useState<DiagnosticStatus | null>(null);
  const [issuePage, setIssuePage] = useState<DiagnosticIssuePage | null>(null);
  const [events, setEvents] = useState<DiagnosticEvent[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [before, setBefore] = useState("");
  const [history, setHistory] = useState<string[]>([]);
  const [query, setQuery] = useState(new URLSearchParams());
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => { setFilters((current) => ({ ...current, reference: linked ?? "" })); }, [linked]);
  useEffect(() => { setBefore(""); setHistory([]); }, [filters, tab]);

  const listed = tab === "problemi" || tab === "eventi";
  useEffect(() => {
    let disposed = false;
    let loading = false;
    const controller = new AbortController();
    async function load() {
      if (document.hidden || loading) return;
      loading = true;
      const applied = filtersQuery(filters);
      const page = new URLSearchParams(applied);
      if (before) page.set("before", before);
      try {
        const [system, result] = await Promise.all([
          diagnosticStatus(),
          tab === "problemi" ? diagnosticIssues(page, controller.signal) : tab === "eventi" ? diagnosticEvents(page, controller.signal) : null
        ]);
        if (disposed) return;
        setStatus(system);
        if (result && "issues" in result) { setIssuePage(result); setCursor(result.next_cursor); }
        else if (result) { setEvents(result.events); setCursor(result.next_cursor); }
        setQuery(applied); setError("");
      } catch (cause) {
        if (!disposed && !controller.signal.aborted) setError(errorMessage(cause));
      } finally { loading = false; }
    }
    void load();
    const timer = window.setInterval(() => void load(), 5000);
    document.addEventListener("visibilitychange", load);
    return () => { disposed = true; controller.abort(); window.clearInterval(timer); document.removeEventListener("visibilitychange", load); };
  }, [filters, before, refresh, tab]);

  function chooseTab(next: DiagnosticsTab) {
    if (next === "problemi") setFilters((current) => current.group ? { ...current, group: null } : current);
    setParams((current) => {
      const updated = new URLSearchParams(current);
      updated.set("tab", next);
      return updated;
    }, { replace: true });
  }

  function patchFilters(changes: Partial<DiagnosticsFilters>) {
    setFilters((current) => ({ ...current, ...changes }));
  }

  function openEvents(issue: DiagnosticIssue) {
    setFilters((current) => ({ ...current, level: "", category: "", provider: "", group: { id: issue.id, title: issue.title } }));
    setEvents(null);
    chooseTab("eventi");
  }

  async function debug(action: "start" | "extend" | "stop") {
    setBusy(true);
    try { setStatus(await setDiagnosticDebug(action)); setRefresh((n) => n + 1); }
    catch (cause) { setError(errorMessage(cause)); }
    finally { setBusy(false); }
  }

  const pager = (text: string) => <div className="more-row">
    <span>{text}</span>
    {history.length ? <button type="button" className="button button-small" onClick={() => { setBefore(history[history.length - 1]); setHistory((items) => items.slice(0, -1)); }}>Più recenti</button> : null}
    <button type="button" className="button button-small" disabled={!cursor} onClick={() => { setHistory((items) => [...items, before]); setBefore(cursor!); }}>Più vecchi</button>
  </div>;

  const debugOn = status?.debug_active ?? false;
  const actions = <>
    {status ? <Pill tone={debugOn ? "estimate" : "neutral"}>{debugOn && status.expires_at ? `Debug dettagliato fino alle ${formatTime(status.expires_at)}` : "Registrazione ordinaria"}</Pill> : null}
    {debugOn ? <>
      <button type="button" className="button" disabled={busy} onClick={() => void debug("extend")}>+30 minuti</button>
      <button type="button" className="button" disabled={busy} onClick={() => void debug("stop")}>Disattiva</button>
    </> : <button type="button" className="button" disabled={busy || !status} onClick={() => void debug("start")}><Icon name="play" />Debug per 30 minuti</button>}
    <a className="button" href={diagnosticExportUrl(query)} download><Icon name="download" />Scarica report</a>
  </>;
  const meta = <>
    <span>Errori e avvisi raccolti sempre</span>
    <span>si aggiorna ogni 5 s</span>
    {status ? <span className="figure">{[status.app_version, status.commit?.slice(0, 12)].filter(Boolean).join(" · ")}</span> : null}
  </>;
  const counts: Partial<Record<DiagnosticsTab, number>> = issuePage ? { problemi: issuePage.total } : {};

  return <main className="workspace-page diagnostics-page">
    <section className="page-section">
      <div className="page-band full-bleed">
        <PageHead eyebrow="Amministrazione" title="Diagnostica" meta={meta} actions={actions} />
        <ViewTabs label="Schede della Diagnostica" tabs={DIAGNOSTICS_TABS} active={tab} onChoose={chooseTab}
          after={(value) => <TabCount value={counts[value] != null ? formatInteger(counts[value]) : null} />} />
      </div>

      {error ? <div className="error-banner" role="alert">{error} I dati visualizzati potrebbero non essere aggiornati.</div> : null}
      {status && !status.persistent && listed ? <WarnStrip tone="loss" items={["Scrittura su disco non disponibile: restano soltanto gli ultimi 500 eventi in memoria, fino al riavvio."]} /> : null}

      {tab === "problemi" ? <IssuesTab page={issuePage} filters={filters} onFilters={patchFilters} onEvents={openEvents}
        pager={issuePage ? pager(`${issuePage.total === 1 ? "1 problema" : `${formatInteger(issuePage.total)} problemi`} nel periodo, dal più recente`) : null} /> : null}
      {tab === "eventi" ? <EventsTab events={events ?? []} loaded={events !== null} filters={filters} onFilters={patchFilters}
        pager={events ? pager("Dal più recente · il report include fino a 2.000 eventi dei filtri scelti") : null} /> : null}
      {tab === "test" ? <ProviderTestsTab /> : null}
      {tab === "sistema" ? <SystemTab status={status} /> : null}
    </section>
  </main>;
}
