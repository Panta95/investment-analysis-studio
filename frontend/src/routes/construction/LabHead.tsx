import Icon from "../../components/ui/Icon";
import { PageHead } from "../../components/ui/Layout";
import { MoreMenu, TitleMenu, type MenuItem } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import ViewTabs, { TabCount } from "../../components/ui/ViewTabs";
import { GuideHelp } from "../../guide/GuideHelp";
import { formatDate, formatInteger, formatPercent, plural } from "../../lib/format";
import type { CmaEdition, ConstructionConfig, ConstructionProject, ConstructionProjectSummary, ConstructionRunSummary } from "../../types/construction";
import { LAB_TABS, REBALANCING_LABELS, shortStamp, type LabTab, type RunState } from "./model";

function StatePill({ state }: { state: RunState }) {
  switch (state.kind) {
    case "running": return <Pill tone="neutral">Simulazione in corso · {formatPercent(state.progress * 100, 0)}</Pill>;
    case "failed": return <Pill tone="loss">Ultimo calcolo: {state.label.toLowerCase()}</Pill>;
    case "stale": return <Pill tone="estimate" title={`Calcolo del ${shortStamp(state.at)}`}>Risultati da aggiornare</Pill>;
    case "fresh": return <Pill tone="measured">Risultati del {shortStamp(state.at)}</Pill>;
    default: return <Pill plain>Non ancora simulato</Pill>;
  }
}

/**
 * La testata del Laboratorio: il progetto come titolo, con gli altri progetti
 * e "Nuovo progetto" nel suo menu; edizione, capitale, orizzonte,
 * ribilanciamento e salvataggio; a destra lo stato dei risultati, Salva
 * progetto, Verifica e simula e il menu ⋯. Sotto, le quattro linguette.
 */
export default function LabHead({ name, project, projects, orphans, edition, config, state, dirty, busy, tab, onTab, onOpenProject, onOpenOrphan, onNewProject, onSave, onVerify, menu }: {
  name: string;
  project?: ConstructionProject;
  projects: ConstructionProjectSummary[];
  /** Calcoli conclusi senza progetto: se ne riprendono gli input. */
  orphans: ConstructionRunSummary[];
  edition: CmaEdition;
  config: ConstructionConfig;
  state: RunState;
  dirty: boolean;
  busy: boolean;
  tab: LabTab;
  onTab: (tab: LabTab) => void;
  onOpenProject: (id: string) => void;
  onOpenOrphan: (id: string) => void;
  onNewProject: () => void;
  onSave: () => void;
  onVerify: () => void;
  menu: MenuItem[];
}) {
  const titleItems: MenuItem[] = [
    ...projects.map((item) => ({
      label: item.id === project?.id ? <b>{item.name}</b> : item.name,
      hint: `${plural(item.allocations, "allocazione", "allocazioni")} · ${plural(item.scenarios, "scenario", "scenari")} · ${item.id === project?.id ? "aperto" : `salvato il ${formatDate(item.updated_at.slice(0, 10))}`}`,
      disabled: busy,
      onSelect: () => { if (item.id !== project?.id) onOpenProject(item.id); },
    })),
    { label: "Nuovo progetto", icon: "plus", hint: "scegli l'edizione delle ipotesi", separated: true, disabled: busy, onSelect: onNewProject },
    ...orphans.map((run, index) => ({
      label: `Calcolo senza progetto · ${shortStamp(run.created_at)}`, hint: "riprendi gli input", icon: "history" as const,
      separated: index === 0, disabled: busy, onSelect: () => onOpenOrphan(run.id),
    })),
  ];
  const saved = !project ? "non ancora salvato" : dirty ? "modifiche non salvate" : `salvato il ${formatDate(project.updated_at.slice(0, 10))}`;
  return <div className="page-band full-bleed portfolio-band lab-band">
    <PageHead
      eyebrow="Progetto"
      title={<TitleMenu label={name} menuLabel={`Progetto ${name}: altri progetti`} items={titleItems} />}
      help={<GuideHelp topic="laboratorio-cma" />}
      meta={<>
        <span>Edizione {edition.name}, dati al {formatDate(edition.as_of)}</span>
        <span>{formatInteger(config.capital)} € per {config.years} anni</span>
        <span>ribilanciamento {REBALANCING_LABELS[config.rebalancing].toLowerCase()}</span>
        <span className={dirty || !project ? "warn-text" : undefined}>{saved}</span>
      </>}
      actions={<>
        <StatePill state={state} />
        <button type="button" className="button" disabled={busy || (!dirty && Boolean(project)) || !name.trim()} onClick={onSave}>Salva progetto</button>
        <button type="button" className="button button-primary" disabled={busy && state.kind !== "running"} onClick={onVerify}><Icon name="play" />Verifica e simula</button>
        <MoreMenu label="Altre azioni sul progetto" items={menu} />
      </>}
    />
    <ViewTabs label="Viste del laboratorio" tabs={LAB_TABS} active={tab} onChoose={onTab}
      after={(value) => <TabCount value={value === "allocations" ? config.allocations.length : value === "scenarios" ? config.scenarios.length : null} />} />
  </div>;
}
