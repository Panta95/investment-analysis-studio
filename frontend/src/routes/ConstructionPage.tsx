import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import * as api from "../api/construction";
import { listAllInstrumentCards } from "../api/instruments";
import { listPortfolios } from "../api/portfolios";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/ConfirmDialog";
import PageSkeleton from "../components/PageSkeleton";
import Icon from "../components/ui/Icon";
import { Card, PageHead } from "../components/ui/Layout";
import type { MenuItem } from "../components/ui/Menu";
import WarnStrip from "../components/ui/WarnStrip";
import { GuideHelp } from "../guide/GuideHelp";
import { constructionFingerprint, duplicateAllocation, implementAllocation, newConstructionId } from "../lib/construction";
import { downloadJson, downloadText } from "../lib/downloads";
import { errorMessage, formatPercent } from "../lib/format";
import type {
  Allocation, CmaEdition, CmaMapping, CmaSummary, ConstructionConfig, ConstructionPreview, ConstructionProject,
  ConstructionProjectSummary, ConstructionRun, ConstructionRunSummary
} from "../types/construction";
import type { InstrumentCardSummary } from "../types/instrument";
import type { PortfolioSummary } from "../types/portfolio";
import AllocationsTab from "./construction/AllocationsTab";
import AssumptionsTab from "./construction/AssumptionsTab";
import ImportPanel from "./construction/ImportPanel";
import LabHead from "./construction/LabHead";
import { AllocationPanel, ProjectPanel, VariantPanel } from "./construction/LabPanels";
import MappingPanel from "./construction/MappingPanel";
import {
  LAB_TABS, latestMappingFor, projectRuns, runState, sameConfiguration, shortStamp, usedAssetIds, withMapping, type LabTab
} from "./construction/model";
import ResultsTab from "./construction/ResultsTab";
import ScenariosTab from "./construction/ScenariosTab";
import VerifyPanel from "./construction/VerifyPanel";
import "../styles/construction.css";

type Panel =
  | { kind: "verify" | "new-project" | "rename" | "import" }
  | { kind: "mapping"; cardId: string }
  | { kind: "allocation" | "variant"; id: string };

const LETTERS = "ABCD";

/**
 * Laboratorio CMA: un progetto alla volta, con il suo nome come titolo e lo
 * stato dei risultati in testata; quattro schede (Allocazioni, Scenari,
 * Risultati, Ipotesi CMA) e "Verifica e simula" nel pannello laterale.
 * La bozza vive qui finché non si salva; un calcolo salva prima il progetto,
 * così i risultati restano legati alle ipotesi da cui vengono.
 */
export default function ConstructionPage() {
  const { isAdmin, canDelete } = useAuth();
  const confirm = useConfirm();
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab") as LabTab | null;
  const tab: LabTab = LAB_TABS.some((item) => item.value === requested) ? requested! : "allocations";

  const [ready, setReady] = useState(false);
  const [catalog, setCatalog] = useState<CmaSummary[]>([]);
  const [editions, setEditions] = useState<Record<string, CmaEdition>>({});
  const [viewEdition, setViewEdition] = useState<string>();
  const [mappings, setMappings] = useState<CmaMapping[]>([]);
  const [cardList, setCardList] = useState<InstrumentCardSummary[]>([]);
  const [models, setModels] = useState<PortfolioSummary[]>([]);
  const [projects, setProjects] = useState<ConstructionProjectSummary[]>([]);
  const [project, setProject] = useState<ConstructionProject>();
  const [baseline, setBaseline] = useState<{ name: string; config: ConstructionConfig }>();
  const [name, setName] = useState("");
  const [config, setConfig] = useState<ConstructionConfig>();
  const [runs, setRuns] = useState<ConstructionRunSummary[]>([]);
  const [shown, setShown] = useState<ConstructionRun>();
  /** Un calcolo precedente del progetto scelto in Risultati; senza, l'ultimo concluso. */
  const [viewed, setViewed] = useState<ConstructionRun>();
  const [active, setActive] = useState<ConstructionRun>();
  const [panel, setPanel] = useState<Panel | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [notice, setNotice] = useState("");
  const [createdModel, setCreatedModel] = useState<string>();
  const requestReceipt = useRef<{ key: string; id: string } | undefined>(undefined);
  const panelRef = useRef(panel); panelRef.current = panel;

  const cards = useMemo(() => new Map(cardList.map((card) => [card.id, card])), [cardList]);
  const edition = config ? editions[config.edition_id] : undefined;
  const dirty = Boolean(config && baseline && (baseline.name !== name || !sameConfiguration(baseline.config, config)));
  const { latest } = projectRuns(runs, project?.id);
  const state = runState(active ?? latest, shown, config);
  const displayed = viewed ?? shown;
  const orphans = runs.filter((run) => !run.project_id && run.status === "completed").slice(0, 5);

  function chooseTab(next: LabTab) {
    const search = new URLSearchParams(window.location.search);
    if (next === "allocations") search.delete("tab"); else search.set("tab", next);
    setParams(search, { replace: true });
  }
  function setProjectParam(id: string | undefined, extra?: (search: URLSearchParams) => void) {
    const search = new URLSearchParams(window.location.search);
    if (id) search.set("project", id); else search.delete("project");
    extra?.(search);
    setParams(search, { replace: true });
  }

  async function ensureEdition(id: string): Promise<CmaEdition> {
    const known = editions[id];
    if (known) return known;
    const data = await api.cmaEdition(id);
    setEditions((current) => ({ ...current, [id]: data }));
    return data;
  }

  async function showRunsOf(projectId: string | undefined, list: ConstructionRunSummary[]) {
    const own = projectRuns(list, projectId);
    setActive(own.latest?.status === "running" ? await api.constructionRun(own.latest.id) : undefined);
    setShown(own.completed ? await api.constructionRun(own.completed.id) : undefined);
    setViewed(undefined);
  }

  function adopt(next: { project?: ConstructionProject; name: string; config: ConstructionConfig }) {
    setProject(next.project); setName(next.name); setConfig(next.config);
    setBaseline({ name: next.name, config: next.config });
    setViewEdition(undefined); setPanel(null); setCreatedModel(undefined); setConflict(false); setViewed(undefined);
  }

  async function loadProject(id: string, list = runs) {
    const loaded = await api.constructionProject(id);
    const [, maps] = await Promise.all([ensureEdition(loaded.configuration.edition_id), api.constructionMappings(loaded.configuration.edition_id)]);
    setMappings(maps);
    adopt({ project: loaded, name: loaded.name, config: loaded.configuration });
    await showRunsOf(loaded.id, list);
    setProjectParam(loaded.id);
  }

  async function loadDraft(editionId: string, draftName: string, allocations?: (maps: CmaMapping[]) => Promise<Allocation[]>) {
    const [defaults, maps] = await Promise.all([api.constructionDefaults(editionId), api.constructionMappings(editionId), ensureEdition(editionId)]);
    const next = allocations ? { ...defaults, allocations: await allocations(maps) } : defaults;
    setMappings(maps);
    adopt({ name: draftName, config: next });
    setShown(undefined); setActive(undefined);
    setProjectParam(undefined, (search) => search.delete("model"));
  }

  async function snapshotOf(modelId: string, maps: CmaMapping[]): Promise<Allocation> {
    const imported = await api.importConstructionModel(modelId);
    return { ...imported, id: newConstructionId(), positions: imported.positions.map((position) => ({ ...position, mapping_id: latestMappingFor(maps, position.card_id)?.id })) };
  }

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [editionList, projectList, runList, modelList, allCards] = await Promise.all([
          api.cmaCatalog(), api.constructionProjects(), api.constructionRuns(), listPortfolios(), listAllInstrumentCards()]);
        if (!alive) return;
        const modelOptions = modelList.results.filter((model) => model.kind !== "real");
        setCatalog(editionList); setProjects(projectList); setRuns(runList); setModels(modelOptions);
        setCardList(allCards.filter((card) => card.status !== "archived"));
        const fromModel = params.get("model");
        const wanted = params.get("project");
        if (fromModel && editionList[0]) {
          const model = modelOptions.find((item) => item.id === fromModel);
          await loadDraft(editionList[0].id, model?.name ?? "Nuovo progetto", async (maps) => [await snapshotOf(fromModel, maps)]);
          setNotice(`Nuovo progetto con «${model?.name ?? "il modello"}»: aggiungi altre allocazioni per confrontarlo, poi Verifica e simula.`);
        } else if (wanted && projectList.some((item) => item.id === wanted)) await loadProject(wanted, runList);
        else if (projectList[0]) await loadProject(projectList[0].id, runList);
        else if (editionList[0]) await loadDraft(editionList[0].id, "Nuovo progetto");
      } catch (currentError) {
        if (alive) setError(errorMessage(currentError));
      } finally {
        if (alive) setReady(true);
      }
    })();
    return () => { alive = false; };
    // Il caricamento iniziale legge l'indirizzo una volta sola.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Il calcolo in corso si segue ogni due secondi, finché la pagina è visibile.
  useEffect(() => {
    if (active?.status !== "running") return;
    let alive = true; let pending = false;
    const poll = async () => {
      if (pending || document.visibilityState === "hidden") return;
      pending = true;
      try {
        const next = await api.constructionRun(active.id);
        if (!alive) return;
        if (next.status === "running") { setActive(next); return; }
        setActive(undefined);
        setRuns(await api.constructionRuns());
        if (next.status === "completed") {
          setShown(next); setViewed(undefined);
          if (panelRef.current?.kind === "verify") { setPanel(null); chooseTab("results"); }
          setNotice(`Simulazione completata: risultati del ${shortStamp(next.created_at)}.`);
        } else setError(next.error ?? `Simulazione ${next.status === "cancelled" ? "annullata" : "interrotta"}.`);
      } catch (currentError) { if (alive) setError(errorMessage(currentError)); } finally { pending = false; }
    };
    const timer = window.setInterval(() => void poll(), 2000);
    document.addEventListener("visibilitychange", poll);
    return () => { alive = false; window.clearInterval(timer); document.removeEventListener("visibilitychange", poll); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active?.id, active?.status]);

  async function execute(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(""); setNotice(""); setConflict(false);
    try { await action(); } catch (currentError) { setError(errorMessage(currentError)); } finally { setBusy(false); }
  }
  async function mayReplace() {
    return !dirty || await confirm({ title: "Modifiche non salvate", message: `Il progetto «${name}» ha modifiche non salvate. Vuoi lasciarle?`, confirmLabel: "Lascia le modifiche" });
  }
  function change(next: ConstructionConfig) { setConfig(next); setNotice(""); requestReceipt.current = undefined; }

  async function save(copy = false): Promise<ConstructionProject> {
    try {
      const result = await api.saveConstructionProject(name, config!, copy ? undefined : project);
      setProject(result); setConfig(result.configuration); setBaseline({ name: result.name, config: result.configuration });
      setProjects(await api.constructionProjects());
      setProjectParam(result.id);
      return result;
    } catch (currentError) {
      if (/modificato/i.test(errorMessage(currentError))) setConflict(true);
      throw currentError;
    }
  }

  async function start(preview: ConstructionPreview, accepted: boolean) {
    await execute(async () => {
      const target = dirty || !project ? await save() : project;
      const run = await api.startConstruction(config!, preview.preview_token, accepted, target.id);
      setActive(run);
      setRuns(await api.constructionRuns());
    });
  }

  async function removeProject() {
    if (!project) return;
    if (!await confirm({ title: "Elimina progetto", message: `Eliminare «${project.name}»? I risultati dei calcoli restano conservati.`, confirmLabel: "Elimina progetto", danger: true })) return;
    await execute(async () => {
      await api.deleteConstructionProject(project.id, project.revision);
      const list = await api.constructionProjects();
      setProjects(list);
      if (list[0]) await loadProject(list[0].id);
      else if (catalog[0]) await loadDraft(catalog[0].id, "Nuovo progetto");
      setNotice(`Progetto «${project.name}» eliminato.`);
    });
  }

  async function removeShownRun() {
    if (!displayed) return;
    if (!await confirm({ title: "Elimina il calcolo", message: `Eliminare il calcolo del ${shortStamp(displayed.created_at)}? Le ipotesi del progetto restano.`, confirmLabel: "Elimina calcolo", danger: true })) return;
    await execute(async () => {
      await api.deleteConstructionRun(displayed.id);
      const list = await api.constructionRuns();
      setRuns(list);
      if (project) await showRunsOf(project.id, list); else setShown(undefined);
    });
  }

  async function download(format: "json" | "csv") {
    if (!displayed) return;
    try {
      if (format === "json") downloadJson(await api.exportConstruction(displayed.id), `cma-${displayed.id}.json`);
      else { const file = await api.exportConstructionCsv(displayed.id); downloadText(file.content, file.filename, "text/csv;charset=utf-8"); }
    } catch (currentError) { setError(errorMessage(currentError)); }
  }

  async function createModel(allocation: Allocation) {
    await execute(async () => {
      const key = constructionFingerprint([config, allocation.id]);
      if (requestReceipt.current?.key !== key) requestReceipt.current = { key, id: newConstructionId() };
      const created = await api.createConstructionModel(config!, allocation.id, allocation.name, requestReceipt.current.id);
      setCreatedModel(created.id);
      setNotice(`Modello «${allocation.name}» creato.`);
      setModels((await listPortfolios()).results.filter((model) => model.kind !== "real"));
    });
  }

  async function pickRun(id: string) {
    await execute(async () => {
      if (id === shown?.id) { setViewed(undefined); return; }
      setViewed(await api.constructionRun(id));
    });
  }

  /** Le ipotesi di un calcolo tornano nella bozza: ogni stato simulato si può riprendere. */
  async function restoreRun(run: ConstructionRun) {
    if (dirty && !await confirm({ title: "Riprendi le ipotesi", message: `La bozza ha modifiche non salvate: le sostituiscono le ipotesi del calcolo del ${shortStamp(run.created_at)}.`, confirmLabel: "Riprendi le ipotesi" })) return;
    change(structuredClone(run.snapshot.configuration));
    setNotice(`Ipotesi del calcolo del ${shortStamp(run.created_at)} riportate nella bozza: salva il progetto per tenerle.`);
  }

  if (!ready) return <main className="workspace-page"><PageSkeleton tiles={3} rows={4} /></main>;

  if (!config || !edition) {
    return <main className="workspace-page cma-page">
      {panel?.kind === "import" ? <ImportPanel onClose={() => setPanel(null)} onSaved={(data) => {
        setPanel(null); setCatalog((current) => [data, ...current.filter((item) => item.id !== data.id)]);
        void execute(() => loadDraft(data.id, "Nuovo progetto"));
      }} /> : null}
      <section className="page-section">
        <div className="page-band full-bleed"><PageHead title="Laboratorio CMA" help={<GuideHelp topic="laboratorio-cma" />}
          meta={<span>Confronta allocazioni con le ipotesi prospettiche di J.P. Morgan</span>} /></div>
        {error ? <div className="error-banner" role="alert">{error}</div> : null}
        <Card title="Nessuna edizione delle ipotesi">
          <p className="empty-state">{isAdmin ? "Importa la matrice J.P. Morgan in euro (Excel o PDF) per creare il primo progetto." : "Chiedi all'amministratore di importare una matrice CMA in euro."}</p>
          {isAdmin ? <button type="button" className="button button-primary" onClick={() => setPanel({ kind: "import" })}><Icon name="download" />Importa edizione</button> : null}
        </Card>
      </section>
    </main>;
  }

  const shownEditionId = viewEdition ?? config.edition_id;
  const shownEdition = editions[shownEditionId] ?? edition;
  const projectMenu: MenuItem[] = [
    { label: "Salva come nuovo progetto", icon: "plus", disabled: busy || !project, onSelect: () => void execute(async () => { await save(true); setNotice("Salvato come nuovo progetto."); }) },
    { label: "Rinomina il progetto", icon: "edit", disabled: busy, onSelect: () => setPanel({ kind: "rename" }) },
    { label: "Esporta il confronto", icon: "download", hint: "CSV della tabella dei risultati", separated: true, disabled: !displayed, onSelect: () => void download("csv") },
    { label: "Esporta il risultato", icon: "download", hint: "JSON con ipotesi, pesi e percentili", disabled: !displayed, onSelect: () => void download("json") },
    ...(canDelete ? [
      { label: "Elimina il calcolo mostrato", icon: "x" as const, separated: true, disabled: busy || !displayed, onSelect: () => void removeShownRun() },
      { label: "Elimina progetto", icon: "x" as const, danger: true, hint: "i risultati restano conservati", disabled: busy || !project, onSelect: () => void removeProject() },
    ] : []),
  ];
  const panelAllocation = panel && "id" in panel ? config.allocations.find((item) => item.id === panel.id) : undefined;
  const mappingCard = panel?.kind === "mapping" ? cards.get(panel.cardId) : undefined;
  const completedRuns = projectRuns(runs, project?.id).all.filter((run) => run.status === "completed");
  const runChoices = displayed && !completedRuns.some((run) => run.id === displayed.id) ? [displayed, ...completedRuns] : completedRuns;
  const restored = displayed ? sameConfiguration(displayed.snapshot.configuration, config) : false;
  const historyBar = displayed ? <div className="lab-history" role="group" aria-label="Calcoli del progetto">
    <label className="lab-history-pick"><span className="small muted">Calcolo</span>
      <select className="select-compact" aria-label="Calcolo mostrato" value={displayed.id} disabled={busy || runChoices.length < 2} onChange={(event) => void pickRun(event.target.value)}>
        {runChoices.map((run, index) => <option key={run.id} value={run.id}>del {shortStamp(run.created_at)}{index === 0 && run.id === shown?.id ? " · ultimo" : ""}</option>)}
      </select></label>
    <span className="small muted">{viewed ? "Stai guardando un calcolo precedente." : runChoices.length > 1 ? `L'ultimo di ${runChoices.length} calcoli del progetto.` : "L'unico calcolo del progetto."}</span>
    {restored ? <span className="small muted lab-history-end">Le ipotesi sono quelle del progetto.</span>
      : <button type="button" className="button button-small lab-history-end" disabled={busy} onClick={() => void restoreRun(displayed)}>Riprendi queste ipotesi</button>}
  </div> : null;
  const runStrip = state.kind === "stale" ? <WarnStrip items={[<><b>Hai cambiato il progetto dopo il calcolo del {shortStamp(state.at)}.</b> I risultati mostrati sono quelli di prima.</>]}
    action={<button type="button" className="link-action" onClick={() => setPanel({ kind: "verify" })}>Verifica e simula</button>} /> : null;

  return <main className="workspace-page cma-page">
    {panel?.kind === "verify" ? <VerifyPanel config={config} saveFirst={dirty || !project} run={active} busy={busy}
      onStart={start} onClose={() => setPanel(null)}
      onCancelRun={() => { if (active) void execute(async () => { setActive(await api.cancelConstruction(active.id)); setRuns(await api.constructionRuns()); }); }} /> : null}
    {panel?.kind === "new-project" ? <ProjectPanel catalog={catalog} initialName="Nuovo progetto" onClose={() => setPanel(null)}
      onConfirm={(projectName, editionId) => void (async () => { if (!await mayReplace()) return; await execute(() => loadDraft(editionId, projectName)); chooseTab("allocations"); })()} /> : null}
    {panel?.kind === "rename" ? <ProjectPanel rename catalog={catalog} initialName={name} onClose={() => setPanel(null)}
      onConfirm={(projectName) => { setName(projectName); setPanel(null); }} /> : null}
    {panel?.kind === "import" ? <ImportPanel onClose={() => setPanel(null)} onSaved={(data) => {
      setPanel(null); setCatalog((current) => [data, ...current.filter((item) => item.id !== data.id)]);
      setEditions((current) => ({ ...current, [data.id]: data })); setViewEdition(data.id);
      setNotice("Edizione conservata: la usi con Nuovo progetto, dal menu del titolo.");
    }} /> : null}
    {mappingCard ? <MappingPanel edition={edition} card={mappingCard} previous={latestMappingFor(mappings, mappingCard.id)} onClose={() => setPanel(null)}
      onSaved={(mapping) => { setMappings((current) => [mapping, ...current]); change(withMapping(config, mapping)); setPanel(null); }} /> : null}
    {panel?.kind === "allocation" && panelAllocation ? <AllocationPanel allocation={panelAllocation} edition={edition} cards={cards} mappings={mappings}
      onClose={() => setPanel(null)}
      onConfirm={(next) => { change({ ...config, allocations: config.allocations.map((item) => item.id === next.id ? next : item) }); setPanel(null); }} /> : null}
    {panel?.kind === "variant" && panelAllocation ? <VariantPanel allocation={panelAllocation} edition={edition} cards={cardList} onClose={() => setPanel(null)}
      onConfirm={(next) => {
        change({ ...config, allocations: [...config.allocations.map((item) => item.id === next.id ? next : item), implementAllocation(next, mappings)] });
        setPanel(null);
        setNotice(`Variante «${next.name} · strumenti» creata: controlla le associazioni nella sua card.`);
      }} /> : null}

    <section className="page-section">
      <LabHead name={name} project={project} projects={projects} orphans={orphans} edition={edition} config={config} state={state}
        dirty={dirty} busy={busy} tab={tab} onTab={chooseTab}
        onOpenProject={(id) => void (async () => { if (await mayReplace()) await execute(() => loadProject(id)); })()}
        onOpenOrphan={(id) => void (async () => {
          if (!await mayReplace()) return;
          await execute(async () => {
            const run = await api.constructionRun(id);
            const [, maps] = await Promise.all([ensureEdition(run.snapshot.configuration.edition_id), api.constructionMappings(run.snapshot.configuration.edition_id)]);
            setMappings(maps);
            adopt({ name: `Ripreso dal calcolo del ${shortStamp(run.created_at)}`, config: run.snapshot.configuration });
            setShown(run); setActive(undefined);
            setProjectParam(undefined);
            setNotice("Input del calcolo ripresi in un progetto nuovo: salvalo per ritrovarlo.");
          });
        })()}
        onNewProject={() => setPanel({ kind: "new-project" })}
        onSave={() => void execute(async () => { await save(); setNotice("Progetto salvato."); })}
        onVerify={() => setPanel({ kind: "verify" })}
        menu={projectMenu} />

      {error ? <div className="error-banner" role="alert">{error}
        {conflict && project ? <> <button type="button" className="link-action" onClick={() => void execute(() => loadProject(project.id))}>Ricarica il progetto salvato</button></> : null}
      </div> : null}
      {notice ? <div className="status-banner" role="status">{notice}{createdModel ? <> <Link to={`/models/${createdModel}`}>Apri il modello creato</Link></> : null}</div> : null}
      {tab !== "assumptions" ? runStrip : null}

      {tab === "allocations" ? <AllocationsTab config={config} edition={edition} cards={cards} cardList={cardList} mappings={mappings} models={models} busy={busy}
        onConfig={change}
        onAdd={(kind) => change({ ...config, allocations: [...config.allocations, { id: newConstructionId(), name: `Allocazione ${LETTERS[config.allocations.length] ?? config.allocations.length + 1}`, kind, positions: [] }] })}
        onImportModel={(modelId) => void execute(async () => { const allocation = await snapshotOf(modelId, mappings); change({ ...config, allocations: [...config.allocations, allocation] }); })}
        actionsFor={(allocation, index) => ({
          onChange: (next) => change({ ...config, allocations: config.allocations.map((item, at) => at === index ? next : item) }),
          onNameAndCosts: () => setPanel({ kind: "allocation", id: allocation.id }),
          onDuplicate: () => change({ ...config, allocations: [...config.allocations, duplicateAllocation(allocation)] }),
          onVariant: () => setPanel({ kind: "variant", id: allocation.id }),
          onCreateModel: () => void createModel(allocation),
          onRemove: config.allocations.length > 1 ? () => change({ ...config, allocations: config.allocations.filter((_, at) => at !== index) }) : undefined,
          onMapping: (cardId) => setPanel({ kind: "mapping", cardId }),
        })} /> : null}

      {tab === "scenarios" ? <ScenariosTab scenarios={config.scenarios} edition={edition} busy={busy} onChange={(scenarios) => change({ ...config, scenarios })} /> : null}

      {tab === "results" ? (displayed ? <>{historyBar}<ResultsTab key={displayed.id} run={displayed} /></>
        : <Card title="Risultati">
          {active?.status === "running" ? <div className="lab-progress" role="status">
            <progress value={active.progress} max={1} aria-label="Avanzamento della simulazione" />
            <span className="small muted">Simulazione in corso · {formatPercent(active.progress * 100, 0)}</span>
          </div> : <>
            <p className="empty-state">Nessun risultato per questo progetto. Verifica e simula calcola 10.000 percorsi mensili per ogni allocazione e scenario.</p>
            <button type="button" className="button button-primary" onClick={() => setPanel({ kind: "verify" })}><Icon name="play" />Verifica e simula</button>
          </>}
        </Card>) : null}

      {tab === "assumptions" ? <AssumptionsTab catalog={catalog} edition={shownEdition} projectEditionId={config.edition_id}
        used={usedAssetIds(config, mappings)} isAdmin={isAdmin} onImport={() => setPanel({ kind: "import" })}
        onEdition={(id) => void execute(async () => { await ensureEdition(id); setViewEdition(id); })} /> : null}
    </section>
  </main>;
}
