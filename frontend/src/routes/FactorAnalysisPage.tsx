import { useEffect, useMemo, useState } from "react";
import { useLocation, useSearchParams } from "react-router-dom";

import "../styles/factor-analysis.css";

import Icon from "../components/ui/Icon";
import { Card } from "../components/ui/Layout";
import type { MenuItem } from "../components/ui/Menu";
import SidePanel, { PanelFormActions } from "../components/ui/SidePanel";
import WarnStrip from "../components/ui/WarnStrip";
import { downloadJson } from "../lib/downloads";
import type { FactorScenarioResult } from "../types/factorScenarios";
import ConfigPanel from "./factor-analysis/ConfigPanel";
import ContributionsTab from "./factor-analysis/ContributionsTab";
import FactorHead from "./factor-analysis/FactorHead";
import { allWarnings, isComplete, mainWarning, viewFrom, withShortNames, type View } from "./factor-analysis/model";
import ResultsTab from "./factor-analysis/ResultsTab";
import ScenariosTab from "./factor-analysis/ScenariosTab";
import TrustTab from "./factor-analysis/TrustTab";
import { useFactorAnalysis } from "./factor-analysis/useFactorAnalysis";

function SavePanel({ initial, busy, onSave, onClose }: { initial: string; busy: boolean; onSave: (name: string) => Promise<boolean>; onClose: () => void }) {
  const [name, setName] = useState(initial);
  return <SidePanel title="Salva la configurazione" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={(event) => { event.preventDefault(); void onSave(name).then((done) => { if (done) onClose(); }); }}>
      <label className="field-stack compact-field"><span>Nome della configurazione</span>
        <input aria-label="Nome della configurazione" value={name} maxLength={160} required onChange={(event) => setName(event.target.value)}
          placeholder="Es. Core ETF · tre fattori" /></label>
      <p className="small muted">Si salvano portafoglio, fattori, periodo e le revisioni delle serie usate; non i prezzi né i risultati, che si ricalcolano.</p>
      <PanelFormActions submit="Salva configurazione" disabled={busy || !name.trim()} onCancel={onClose} />
    </form>
  </SidePanel>;
}

/**
 * L'Analisi fattoriale: la configurazione salvata come titolo, la domanda in
 * chiaro, la configurazione nel pannello laterale e i risultati in quattro
 * schede (Risultati, Contributi, Scenari, Affidabilità). Un solo avviso in cima.
 */
export default function FactorAnalysisPage() {
  const fa = useFactorAnalysis();
  const [params, setParams] = useSearchParams();
  const { hash } = useLocation();
  const view = viewFrom(params.get("view"), hash);
  const [panel, setPanel] = useState<"config" | "save" | null>(null);
  const [scenarios, setScenarios] = useState<FactorScenarioResult | null>(null);
  const { run, stale, request } = fa;
  const raw = run?.result ?? null;
  const short = useMemo(() => raw ? withShortNames(raw, fa.cards) : null, [raw, fa.cards]);
  const result = short?.result ?? null;
  const long = short?.long ?? {};
  useEffect(() => { setScenarios(null); }, [raw]);

  // Arrivando da un portafoglio senza una configurazione pronta, si apre il pannello.
  // La pagina è "pronta" (senza data-loading) solo dopo questa scelta.
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (ready || fa.busy === "loading") return;
    if (!run && fa.request.portfolio_id && !isComplete(fa.request) && params.get("portfolio")) setPanel("config");
    setReady(true);
  }, [fa.busy, ready, run, fa.request, params]);

  function chooseView(next: View) {
    if (next === view) return;
    const nextParams = new URLSearchParams(params);
    nextParams.set("view", next);
    setParams(nextParams);
  }

  const menu: MenuItem[] = [
    { label: fa.saved ? "Salva le modifiche" : "Salva configurazione", icon: "check", hint: "parametri e revisioni dei fattori, non i prezzi",
      disabled: !request.portfolio_id || (Boolean(fa.saved) && !fa.dirty),
      onSelect: () => { if (fa.saved) void fa.saveChanges(); else setPanel("save"); } },
    { label: "Salva come nuova", icon: "plus", disabled: !request.portfolio_id, onSelect: () => setPanel("save") },
    { label: "Esporta l'analisi", icon: "download", hint: "JSON", separated: true, disabled: !result, onSelect: fa.exportAnalysis },
    { label: "Esporta gli scenari", icon: "download", hint: "JSON", disabled: !scenarios,
      onSelect: () => { if (scenarios) downloadJson(scenarios, `scenari-fattoriali-${scenarios.primary.configuration.portfolio_id}.json`); } },
    ...(fa.canDelete && fa.saved ? [{ label: "Elimina configurazione", icon: "x" as const, danger: true, separated: true, onSelect: () => void fa.remove() }] : []),
  ];

  const portfolio = fa.portfolio;
  const back = params.get("portfolio") && portfolio
    ? { to: portfolio.kind === "real" ? `/portfolios/real/${portfolio.id}?tab=performance` : `/models/${portfolio.id}`, label: portfolio.name }
    : undefined;
  const warning = result ? mainWarning(result) : null;
  const otherWarnings = result ? allWarnings(result).length : 0;
  const targetName = result?.target.name ?? portfolio?.name ?? "Il portafoglio";
  const scenarioBlock = fa.historyStale ? "I dati sono cambiati: ricalcola prima l'analisi." : stale ? "La configurazione è cambiata: ricalcola prima l'analisi." : null;

  return <main className="workspace-page fa-page" data-loading={ready ? undefined : ""}>
    {panel === "config" ? <ConfigPanel fa={fa} onClose={() => setPanel(null)} /> : null}
    {panel === "save" ? <SavePanel initial={fa.saved ? `${fa.saved.name} (copia)` : portfolio ? `${portfolio.name} · ${request.model === "french" ? "French" : request.model === "benchmark" ? "benchmark" : "multi-asset"}` : ""}
      busy={fa.busy === "save"} onSave={fa.saveAs} onClose={() => setPanel(null)} /> : null}

    <section className="page-section">
      <FactorHead fa={fa} view={view} onView={chooseView} onEdit={() => setPanel("config")} menu={menu} back={back} />

      {fa.error ? <div className="error-banner" role="alert">{fa.error}</div> : null}
      {fa.notice ? <div className="status-banner" role="status">{fa.notice}</div> : null}

      {!result ? <Card title={fa.busy === "calculate" ? "Calcolo in corso…" : isComplete(request) ? "Pronta per il calcolo" : "Configura l'analisi"} className="fa-empty">
        <p className="empty-state">{fa.busy === "loading" ? "Caricamento dell'archivio…" : isComplete(request)
          ? "Premi Calcola per stimare le sensibilità ai fattori. L'analisi usa i prezzi e le serie già salvati."
          : "Scegli il portafoglio, che cosa analizzare e i fattori: il pannello dice subito se la storia disponibile basta."}</p>
        <button type="button" className="button button-primary" onClick={() => setPanel("config")}><Icon name="edit" size={13} />Configura l'analisi</button>
      </Card> : <>
        {stale ? <WarnStrip items={[fa.historyStale ? "I dati dei portafogli sono cambiati: sotto vedi ancora il risultato di prima." : "Hai cambiato la configurazione: sotto vedi ancora il risultato di prima."]}
          action={<button type="button" className="link-action" disabled={fa.busy === "calculate" || !isComplete(request)} onClick={() => void fa.calculate()}>Calcola</button>} /> : null}
        {!stale && warning ? <WarnStrip items={[warning]}
          action={view !== "reliability" && otherWarnings ? <button type="button" className="link-action" onClick={() => chooseView("reliability")}>Gli altri avvisi</button> : undefined} /> : null}
        <div className={stale ? "fa-body is-stale" : "fa-body"} aria-busy={fa.busy === "calculate"}>
          <div hidden={view !== "results"} role="region" aria-label="Risultati"><ResultsTab key={result.generated_at} result={result} targetName={targetName} long={long} /></div>
          <div hidden={view !== "contributions"} role="region" aria-label="Contributi"><ContributionsTab key={result.generated_at} result={result} targetName={targetName} /></div>
          <div hidden={view !== "scenarios"} role="region" aria-label="Scenari">
            <ScenariosTab key={result.generated_at} analysis={result} portfolios={fa.portfolios} defaultObjective={portfolio?.model_portfolio_id}
              disabledReason={scenarioBlock} onReport={setScenarios} /></div>
          <div hidden={view !== "reliability"} role="region" aria-label="Affidabilità"><TrustTab key={result.generated_at} result={result} long={long} /></div>
        </div>
      </>}
    </section>
  </main>;
}
