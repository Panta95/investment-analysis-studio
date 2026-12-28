import { useEffect, useRef, useState, type ReactNode } from "react";
import { getOrganization, saveOrganization } from "../api/organization";
import { ApiError } from "../api/http";
import { errorMessage, formatCurrency, formatPercent } from "../lib/format";
import { groupComposition, groupDonuts, groupPositions, type OrganizablePosition, type PositionGroup, type WeightedPosition } from "../lib/organization";
import type { CategoryId, OrganizationValues, PortfolioOrganization } from "../types/organization";
import type { EquivalentRef } from "../types/equivalents";
import CollapsiblePanel, { ScrollBox } from "./CollapsiblePanel";
import ShareBars from "./ShareBars";
import ModelCompositionDonuts from "./ModelCompositionDonuts";
import { CompositionViewControl, useCompositionView } from "./CompositionView";

export const weightLabel = (value: number | null) => value == null ? "n.d." : formatPercent(value, 2);

interface Props<T extends OrganizablePosition> {
  portfolioId: string;
  positions: T[];
  editablePositions?: OrganizablePosition[];
  mode: "shares" | "weight";
  /** Sopra i gruppi, la composizione come barre o ciambelle: categorie e strumenti sul portafoglio. */
  overview?: "model" | "portfolio";
  /** Unisce i membri di ogni gruppo di strumenti equivalenti in una riga: solo il
   *  portafoglio reale, dove il gruppo e' una posizione per target e ribilanciamento. */
  aggregate?: (positions: T[], equivalents: EquivalentRef[]) => T[];
  renderRows?: (rows: WeightedPosition<T>[]) => ReactNode;
  /** Al posto dei pannelli per categoria, un'impaginazione propria (la tabella
   *  unica del portafoglio reale): riceve i gruppi e i pezzi da sistemare. */
  renderLayout?: (parts: OrganizationLayout<T>) => ReactNode;
}
interface OrganizationLayout<T> {
  groups: PositionGroup<T>[];
  labels: Record<string, string>;
  /** Ordinamenti e "Organizza categorie". */
  controls: ReactNode;
  /** Avvisi, errori e conferme dell'organizzazione. */
  notices: ReactNode;
  /** Il modulo "Organizza categorie", quando è aperto. */
  editor: ReactNode;
}
export default function GroupedPositions<T extends OrganizablePosition>(props: Props<T>) {
  return <Workspace key={props.portfolioId} {...props} />;
}
function Workspace<T extends OrganizablePosition>({ portfolioId, positions, editablePositions = positions, mode, overview, aggregate, renderRows, renderLayout }: Props<T>) {
  const [organization, setOrganization] = useState<PortfolioOrganization | null>(null);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [reload, setReload] = useState(0);
  const busy = useRef(false);
  const editButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    getOrganization(portfolioId, controller.signal).then(value => { setOrganization(value); setError(""); })
      .catch(e => { if (!controller.signal.aborted) setError(errorMessage(e)); });
    return () => controller.abort();
  }, [portfolioId, reload]);

  async function persist(values: OrganizationValues, revision: number) {
    if (busy.current) return;
    busy.current = true; setSaving(true); setError(""); setNotice("");
    try {
      const updated = await saveOrganization(portfolioId, values, revision);
      setOrganization(updated); setNotice("Organizzazione salvata.");
      window.dispatchEvent(new CustomEvent("portfolio-organization-saved", { detail: portfolioId }));
    } finally { busy.current = false; setSaving(false); }
  }
  async function sort(patch: Partial<OrganizationValues>) {
    if (!organization) return;
    try { await persist({ ...organization, ...patch }, organization.revision); }
    catch (e) { setError(errorMessage(e)); }
  }
  const closeEditor = () => { setEditing(false); requestAnimationFrame(() => editButton.current?.focus()); };
  if (!organization) return <div aria-live="polite">{error || "Caricamento categorie…"}{error && <button className="secondary-button" onClick={() => setReload(n => n + 1)}>Riprova</button>}</div>;
  const labels = Object.fromEntries(organization.categories.map(c => [c.id, c.label]));
  labels.unclassified = "Da classificare";
  const shown = aggregate && organization.equivalents?.length ? aggregate(positions, organization.equivalents) : positions;
  const groups = groupPositions(shown, organization, mode);
  function renderGroup(group: PositionGroup<T>): ReactNode {
    const summary = <>{group.count} {group.count === 1 ? "strumento" : "strumenti"}{mode === "shares" ? ` · ${formatCurrency(group.value)}` : ""} · {weightLabel(group.pct)} del portafoglio{group.partial ? " · parziale" : ""}</>;
    return <CollapsiblePanel key={group.id} panelId={`category-${group.id}`} title={labels[group.id] ?? group.id} summary={summary}>
      {renderRows?.(group.rows)}
    </CollapsiblePanel>;
  }
  const controls = <div className="organization-controls">
      <label className="field-stack compact-field"><span>Ordina strumenti</span><select aria-label="Ordina strumenti" value={organization.position_sort} disabled={saving || editing} onChange={e => void sort({ position_sort: e.target.value as OrganizationValues["position_sort"] })}>
        <option value="desc">Peso decrescente</option><option value="asc">Peso crescente</option><option value="name">Nome</option>
      </select></label>
      <label className="field-stack compact-field"><span>Ordina categorie</span><select aria-label="Ordina categorie" value={organization.category_sort} disabled={saving || editing} onChange={e => void sort({ category_sort: e.target.value as OrganizationValues["category_sort"] })}>
        <option value="manual">Ordine personale</option><option value="weight">Peso decrescente</option>
      </select></label>
      <button ref={editButton} type="button" className="secondary-button" disabled={editing || saving} onClick={() => { setEditing(true); setNotice(""); }}>Organizza categorie</button>
    </div>;
  const notices = <>
    {renderLayout ? null : <p className="compact-meta">Percentuali sui soli strumenti{mode === "weight" ? ", secondo i pesi normalizzati delle posizioni attive" : ", escluso il saldo del conto"}.</p>}
    {positions.some(p => p.enabled !== false && (mode === "shares" ? p.market_value == null : p.weight_pct == null)) && <p className="composition-warning">Valorizzazione parziale: le percentuali si riferiscono ai soli valori disponibili.</p>}
    {error && <div className="error-banner" role="alert">{error} <button className="secondary-button" onClick={() => setReload(n => n + 1)}>Ricarica organizzazione</button></div>}
    {notice && <p role="status">{notice}</p>}
    {Object.keys(organization.group_conflicts ?? {}).filter(id => groups.some(g => g.rows.some(r => (organization.equivalents ?? []).find(e => e.id === id)?.card_ids.includes(r.position.card_id)))).map(id => {
      const group = organization.equivalents?.find(e => e.id === id);
      return <p className="composition-warning" key={id}>Gruppo «{group?.name}»: i membri stanno in categorie diverse ({organization.group_conflicts![id].map(c => labels[c]).join(", ")}). Scegli la categoria del gruppo in “Organizza categorie”.</p>;
    })}
  </>;
  const editor = editing && <OrganizationEditor initial={organization} positions={editablePositions} saving={saving} onSave={persist} onClose={closeEditor} onReload={async () => {
      const current = await getOrganization(portfolioId); setOrganization(current); return current;
    }} />;
  if (renderLayout) return <>{renderLayout({ groups, labels, controls, notices, editor })}</>;
  return <>
    {controls}
    {notices}
    {editor}
    {overview && groups.length ? <Overview kind={overview} groups={groups} labels={labels} mode={mode} /> : null}
    <div className="category-groups">{groups.map(renderGroup)}</div>
    {!groups.length && <p>Nessuna posizione attiva da visualizzare.</p>}
  </>;
}

function Overview<T extends OrganizablePosition>({ kind, groups, labels, mode }: { kind: "model" | "portfolio"; groups: PositionGroup<T>[]; labels: Record<string, string>; mode: "shares" | "weight" }) {
  const [view, setView] = useCompositionView(kind === "model" ? "model-composition" : "portfolio-composition");
  const label = kind === "model" ? "Composizione del modello" : "Composizione del portafoglio";
  return <section className="model-composition" aria-label={label}>
    <div className="model-composition-header"><h4>Composizione</h4><CompositionViewControl value={view} onChange={setView} /></div>
    {view === "donuts" ? <ModelCompositionDonuts donuts={groupDonuts(groups, labels)} />
      : <ShareBars items={groupComposition(groups, labels, mode)} label={`${label}, in % del portafoglio`} />}
  </section>;
}

function OrganizationEditor({ initial, positions, saving, onSave, onClose, onReload }: {
  initial: PortfolioOrganization; positions: OrganizablePosition[]; saving: boolean;
  onSave: (values: OrganizationValues, revision: number) => Promise<void>;
  onClose: () => void; onReload: () => Promise<PortfolioOrganization>;
}) {
  const [draft, setDraft] = useState(initial);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [reloading, setReloading] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { input.current?.focus(); }, []);
  const labels = Object.fromEntries(initial.categories.map(c => [c.id, c.label]));
  const matches = (text: string) => text.toLocaleLowerCase("it").includes(query.toLocaleLowerCase("it"));
  const searchText = (p: OrganizablePosition) => `${p.card_name ?? ""} ${p.isin ?? ""} ${p.canonical_symbol ?? ""} ${p.card_id}`;
  // Un gruppo di equivalenti ha una categoria sola: i suoi membri non si classificano a uno a uno.
  const ids = new Set(positions.map(p => p.card_id));
  const groups = (initial.equivalents ?? []).filter(g => g.card_ids.some(id => ids.has(id)));
  const grouped = new Set(groups.flatMap(g => g.card_ids));
  const memberNames = (g: { card_ids: string[] }) => positions.filter(p => g.card_ids.includes(p.card_id)).map(p => p.card_name ?? p.card_id);
  const listedGroups = groups.filter(g => matches(`${g.name} ${positions.filter(p => g.card_ids.includes(p.card_id)).map(searchText).join(" ")}`));
  const listed = positions.filter(p => !grouped.has(p.card_id) && matches(searchText(p)));
  function groupDefault(id: string) {
    const conflict = initial.group_conflicts?.[id];
    if (conflict?.length) return `Da classificare: i membri sono in ${conflict.map(c => labels[c]).join(" e ")}`;
    const derived = initial.group_assignments?.[id] ? null : initial.group_categories?.[id];
    return derived ? `Comune ai membri (${labels[derived]})` : "Da classificare";
  }
  function reorder(index: number, direction: number) {
    const next = [...draft.group_order];
    [next[index], next[index + direction]] = [next[index + direction], next[index]];
    setDraft({ ...draft, group_order: next });
  }
  const orderList = <CollapsiblePanel panelId="organization-group_order" title="Ordine delle categorie" defaultOpen={false}>
    <ol className="organization-order">{draft.group_order.map((id, index) => <li key={id}><span>{labels[id]}</span>
      <button type="button" className="secondary-button compact-action" aria-label={`Sposta su ${labels[id]}`} disabled={index === 0} onClick={() => reorder(index, -1)}>Sposta su</button>
      <button type="button" className="secondary-button compact-action" aria-label={`Sposta giù ${labels[id]}`} disabled={index === draft.group_order.length - 1} onClick={() => reorder(index, 1)}>Sposta giù</button>
    </li>)}</ol>
  </CollapsiblePanel>;
  return <section className="organization-editor" aria-label="Organizza categorie">
    <h3>Organizza categorie</h3>
    <p className="compact-meta">Le assegnazioni valgono solo per questo portafoglio; senza una scelta vale la categoria predefinita della scheda, se c’è. L’ordine personale viene usato scegliendo “Ordine personale”.</p>
    <fieldset disabled={saving || reloading}>
      <label className="field-stack"><span>Cerca strumento</span><input ref={input} type="search" value={query} onChange={e => setQuery(e.target.value)} /></label>
      <p className="compact-meta">{listed.length + listedGroups.length} di {positions.length - grouped.size + groups.length} voci{groups.length ? " (i gruppi di strumenti equivalenti contano come una)" : ""}</p>
      <ScrollBox label="Assegnazione categorie" resizable={false}>
        {listedGroups.map(g => <label className="organization-assignment" key={g.id}>
          <span>{g.name}<small className="compact-meta">Strumenti equivalenti: {memberNames(g).join(" · ")}</small></span>
          <select aria-label={`Categoria del gruppo ${g.name}`} value={draft.group_assignments?.[g.id] ?? ""} onChange={e => {
            const group_assignments = { ...draft.group_assignments };
            if (e.target.value) group_assignments[g.id] = e.target.value as CategoryId; else delete group_assignments[g.id];
            setDraft({ ...draft, group_assignments });
          }}><option value="">{groupDefault(g.id)}</option>{initial.categories.map(c => <option key={c.id} value={c.id}>{c.label}</option>)}</select>
        </label>)}
        {listed.map(p => <label className="organization-assignment" key={p.card_id}>
          <span>{p.card_name ?? p.card_id}{p.enabled === false ? " · disabilitato" : ""}<small className="compact-meta">{[p.isin, p.canonical_symbol].filter(Boolean).join(" · ")}</small></span>
          <select aria-label={`Categoria di ${p.card_name ?? p.card_id}`} value={draft.assignments[p.card_id] ?? ""} onChange={e => {
            const assignments = { ...draft.assignments };
            if (e.target.value) assignments[p.card_id] = e.target.value as CategoryId; else delete assignments[p.card_id];
            setDraft({ ...draft, assignments });
          }}><option value="">{initial.default_assignments?.[p.card_id] ? `Predefinita (${labels[initial.default_assignments[p.card_id]]})` : "Da classificare"}</option>{initial.categories.map(c => <option key={c.id} value={c.id}>{c.label}</option>)}</select>
        </label>)}
        {!listed.length && !listedGroups.length && <p>Nessuno strumento corrisponde alla ricerca.</p>}
      </ScrollBox>
      {orderList}
    </fieldset>
    {error && <p className="error-banner" role="alert">{error}</p>}
    <div className="action-row">
      <button className="cta-button" type="button" disabled={saving || reloading || conflict} onClick={async () => {
        setError("");
        try { await onSave(draft, draft.revision); onClose(); }
        catch (e) { setError(errorMessage(e)); setConflict(e instanceof ApiError && e.status === 409); }
      }}>{saving ? "Salvataggio…" : "Salva categorie"}</button>
      <button className="secondary-button" type="button" disabled={saving || reloading} onClick={onClose}>Annulla modifiche</button>
      {conflict && <button className="secondary-button" type="button" disabled={reloading} onClick={async () => {
        setReloading(true);
        try { setDraft(await onReload()); setConflict(false); setError(""); }
        catch (e) { setError(errorMessage(e)); }
        finally { setReloading(false); }
      }}>Scarta bozza e ricarica valori salvati</button>}
    </div>
  </section>;
}
