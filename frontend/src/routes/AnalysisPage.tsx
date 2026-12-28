import { useState } from "react";

import "../styles/comparison.css";

import { RefreshPanel } from "../components/RefreshPanel";
import Icon from "../components/ui/Icon";
import { Card } from "../components/ui/Layout";
import type { MenuItem } from "../components/ui/Menu";
import WarnStrip from "../components/ui/WarnStrip";
import { formatDate } from "../lib/format";
import { AddPanel, CoveragePanel, LeveragePanel, SavePanel } from "./analysis/AnalysisPanels";
import ComparisonHead from "./analysis/ComparisonHead";
import CompositionTab from "./analysis/CompositionTab";
import { lastDates } from "./analysis/model";
import ReturnsTab from "./analysis/ReturnsTab";
import RiskTab from "./analysis/RiskTab";
import { useAnalysisWorkspace } from "./analysis/useAnalysisWorkspace";

type Panel =
  | { kind: "add" }
  | { kind: "coverage"; focus?: string }
  | { kind: "save"; asNew: boolean }
  | { kind: "leverage"; id: string };

/**
 * Il Confronto: strumenti, modelli e portafogli sullo stesso grafico. In alto
 * l'analisi salvata e la barra della selezione; sotto, a tutta larghezza,
 * Rendimenti, Rischio e Composizione.
 */
export default function AnalysisPage() {
  const ws = useAnalysisWorkspace();
  const [panel, setPanel] = useState<Panel | null>(null);
  const { analysis, stale, openSaved, savedDirty } = ws;

  const menu: MenuItem[] = [
    { label: "Salva come nuova analisi", icon: "plus", disabled: ws.empty, onSelect: () => setPanel({ kind: "save", asNew: true }) },
    { label: "Esporta il confronto", icon: "download", hint: "JSON", separated: true, disabled: !analysis, onSelect: ws.exportAnalysisJson },
    { label: "Esporta le misure", icon: "download", hint: "CSV", disabled: !analysis, onSelect: ws.exportMetricsCsv },
    { label: "Copertura e fonti delle serie", icon: "refresh", hint: "aggiorna i prezzi in cache", separated: true, disabled: ws.empty, onSelect: () => setPanel({ kind: "coverage" }) },
    ...(ws.canDelete && openSaved ? [{ label: "Elimina questa analisi", icon: "x" as const, danger: true, separated: true, onSelect: () => void ws.deleteSaved() }] : []),
  ];

  function save() {
    if (openSaved && savedDirty) void ws.saveAs(openSaved.preset.name);
    else setPanel({ kind: "save", asNew: false });
  }

  const shownKeys = ws.topKeys;
  const last = analysis ? lastDates(analysis.normalized_series, shownKeys) : {};
  const latest = Object.values(last).sort().at(-1);
  const behind = shownKeys.filter((key) => last[key] && latest && last[key] < latest);
  const first = analysis?.base_date;
  const leverageItem = panel?.kind === "leverage" ? ws.instruments.find((item) => item.id === panel.id) : undefined;

  return <main className="workspace-page cmp-page">
    {panel?.kind === "add" ? <AddPanel ws={ws} onClose={() => setPanel(null)} /> : null}
    {panel?.kind === "coverage" ? <CoveragePanel ws={ws} focus={panel.focus} onClose={() => setPanel(null)} /> : null}
    {panel?.kind === "save" ? <SavePanel ws={ws} initialName={panel.asNew ? "" : openSaved?.preset.name ?? ""} onClose={() => setPanel(null)} /> : null}
    {leverageItem ? <LeveragePanel ws={ws} instrument={leverageItem} onClose={() => setPanel(null)} /> : null}

    <section className="page-section">
      <ComparisonHead ws={ws} menu={menu} onSave={save} onAdd={() => setPanel({ kind: "add" })}
        onCoverage={(focus) => setPanel({ kind: "coverage", focus })} onLeverage={(id) => setPanel({ kind: "leverage", id })} />

      {ws.error ? <div className="error-banner" role="alert">{ws.error}</div> : null}
      {ws.notice ? <div className="status-banner" role="status">{ws.notice}</div> : null}
      <RefreshPanel state={ws.refresh} onForce={() => void ws.refreshPriceCache(true)} />

      {!analysis ? <Card title={ws.empty ? "Scegli cosa confrontare" : "Pronto per il confronto"} className="cmp-empty">
        <p className="empty-state">{ws.empty
          ? "Aggiungi strumenti dall'archivio, modelli, benchmark o i tuoi portafogli; scegli il periodo e premi Calcola. Il confronto usa i prezzi già salvati."
          : "Premi Calcola per vedere rendimenti, rischio e composizione. Se mancano prezzi, aggiornali da Copertura e fonti nel menu ⋯."}</p>
        {ws.empty ? <button type="button" className="button button-primary" onClick={() => setPanel({ kind: "add" })}><Icon name="plus" />Aggiungi al confronto</button> : null}
      </Card> : <>
        {stale ? <WarnStrip items={[<>Hai cambiato la selezione o il periodo: sotto vedi ancora il risultato di prima.</>]}
          action={<button type="button" className="link-action" disabled={ws.loading} onClick={() => void ws.loadAnalysis()}>Calcola</button>} /> : null}
        <div className="cmp-meta">
          {first ? <span>Dal <b className="figure">{formatDate(first)}</b> al <b className="figure">{formatDate(latest)}</b>, base 100 alla prima data comune</span> : null}
          <span>{ws.config.currencyMode === "eur" ? "in euro, cambi compresi" : "nella valuta di quotazione, i portafogli in euro"}</span>
          {behind.slice(0, 2).map((key) => <span key={key} className="warn-text">{ws.seriesLabels[key]} ha l'ultimo prezzo il {formatDate(last[key])}</span>)}
          <button type="button" className="link-action" onClick={() => setPanel({ kind: "coverage" })}>Copertura e fonti</button>
        </div>
        <div className={stale ? "cmp-body is-stale" : "cmp-body"} aria-busy={ws.loading}>
          {ws.tab === "returns" ? <ReturnsTab ws={ws} analysis={analysis} /> : null}
          {ws.tab === "risk" ? <RiskTab ws={ws} analysis={analysis} /> : null}
          {ws.tab === "composition" ? <CompositionTab ws={ws} analysis={analysis} /> : null}
        </div>
      </>}
    </section>
  </main>;
}
