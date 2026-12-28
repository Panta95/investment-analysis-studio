import { useCallback, useEffect, useState } from "react";
import { listAllInstrumentCards } from "../api/instruments";
import { deletePortfolioState, listPortfolioStates } from "../api/portfolioStates";
import { listPortfolios } from "../api/portfolios";
import { listTargetModels } from "../api/targetModels";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/ConfirmDialog";
import PageSkeleton from "../components/PageSkeleton";
import { profileLabel } from "../components/ProfileMenu";
import type { SearchableOption } from "../components/SearchableSelect";
import SegmentedControl from "../components/SegmentedControl";
import Icon from "../components/ui/Icon";
import { Card, PageHead } from "../components/ui/Layout";
import { MoreMenu } from "../components/ui/Menu";
import { Pill } from "../components/ui/Pill";
import StackBar from "../components/ui/StackBar";
import { GuideHelp } from "../guide/GuideHelp";
import { todayIsoDate } from "../lib/dates";
import { errorMessage, formatCurrency, formatDate, formatPercent, plural } from "../lib/format";
import { categoryLabel } from "../lib/organization";
import { emptyStateDraft, nextStateDraft, rowCategory, stateDraft, type StateDraft, type StateValuation } from "../lib/portfolioStates";
import type { CategoryId } from "../types/organization";
import type { PortfolioState } from "../types/portfolioStates";
import type { TargetModel } from "../types/targetModels";
import { categoryColor } from "./models/model";
import StateEditor from "./plan/StateEditor";
import TransitionPlanPanel, { type PlanModel } from "./plan/TransitionPlanPanel";
import "../styles/plan.css";

/** Le schede che uno stato puo' contenere, con la loro categoria predefinita. */
async function cardOptions(): Promise<{ options: SearchableOption[]; defaults: Map<string, CategoryId | null> }> {
  const options: SearchableOption[] = [];
  const defaults = new Map<string, CategoryId | null>();
  for (const c of await listAllInstrumentCards()) {
    if (c.instrument_type === "index") continue;
    options.push({ value: c.id, label: c.name || c.id, detail: [c.canonical_symbol, c.isin].filter(Boolean).join(" · ") });
    defaults.set(c.id, c.default_category ?? null);
  }
  return { options, defaults };
}

/**
 * La gestione semplificata di un profilo gestito: stati scritti a mano e il piano
 * per portarli all'obiettivo. Accanto alla gestione con le operazioni, non al suo
 * posto. In alto gli stati e, accanto, la composizione di quello scelto; sotto il
 * piano calcolato da quello stato.
 */
export default function PlanPage() {
  const { canDelete, actingAs } = useAuth();
  const confirm = useConfirm();
  const [states, setStates] = useState<PortfolioState[]>([]);
  const [targets, setTargets] = useState<TargetModel[]>([]);
  const [models, setModels] = useState<PlanModel[]>([]);
  const [options, setOptions] = useState<SearchableOption[]>([]);
  const [defaults, setDefaults] = useState<Map<string, CategoryId | null>>(new Map());
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [editing, setEditing] = useState<{ base?: PortfolioState; draft: StateDraft; key: number } | null>(null);
  const [selected, setSelected] = useState("");

  const reload = useCallback(async (signal?: AbortSignal) => {
    const [loaded, targetList, portfolios] = await Promise.all([listPortfolioStates(signal), listTargetModels(signal), listPortfolios()]);
    setStates(loaded); setTargets(targetList);
    // Da obiettivo serve un modello con pesi: uno a quote non ha percentuali da raggiungere.
    setModels(portfolios.results.filter(p => p.kind !== "real" && p.position_count > 0)
      .map(p => ({ id: p.id, label: p.name, usable: p.allocation_mode === "weight" })));
    setSelected(current => loaded.some(s => s.id === current) ? current : loaded[0]?.id ?? "");
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    Promise.all([reload(controller.signal), cardOptions().then(cards => { setOptions(cards.options); setDefaults(cards.defaults); })])
      .catch(e => { if (!controller.signal.aborted) setError(errorMessage(e)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [reload]);

  function open(base: PortfolioState | undefined, draft: StateDraft) {
    setMessage(""); setEditing({ base, draft, key: Date.now() });
  }
  /** Il nuovo stato parte dall'ultimo: stessi strumenti e liquidita', data di oggi. */
  function openNew() {
    open(undefined, states[0] ? nextStateDraft(states[0], todayIsoDate()) : emptyStateDraft(todayIsoDate()));
  }
  async function remove(state: PortfolioState) {
    const ok = await confirm({ title: "Elimina stato", message: `Eliminare lo stato al ${formatDate(state.as_of)}? Il piano calcolato da questo stato non sarà più disponibile.`, confirmLabel: "Elimina", danger: true });
    if (!ok) return;
    try { await deletePortfolioState(state.id, state.revision); setMessage("Stato eliminato."); await reload(); }
    catch (e) { setError(errorMessage(e)); }
  }

  const state = states.find(s => s.id === selected);
  return <main className="workspace-page"><section className="page-section plan-page">
    <PageHead title="Piano verso l’obiettivo" badges={<Pill tone="estimate" plain>profilo gestito</Pill>}
      meta={<>
        {actingAs ? <span>{profileLabel(actingAs)}</span> : null}
        <span>gestione semplificata: stati scritti a mano, senza operazioni</span>
        {states.length ? <span>{plural(states.length, "stato", "stati")}, l’ultimo al {formatDate(states[0].as_of)}</span> : null}
      </>}
      actions={<>
        <GuideHelp topic="piano-profilo" />
        <button type="button" className="button button-primary" onClick={openNew}><Icon name="plus" />Nuovo stato</button>
      </>} />
    {error ? <div className="error-banner" role="alert">{error}</div> : null}
    {message ? <div className="status-banner" role="status">{message}</div> : null}

    {loading ? <PageSkeleton /> : !states.length ? <div className="card plan-empty">
      <h2>Nessuno stato</h2>
      <p>Uno stato dice com’è il portafoglio a una data: strumenti, quote e liquidità. È il punto di partenza del piano: scrivi il primo con quello che c’è oggi.</p>
      <div><button type="button" className="button button-primary" onClick={openNew}><Icon name="plus" />Scrivi il primo stato</button></div>
    </div> : <>
      <div className="plan-top">
        <Card title="Stati del portafoglio" aside="scegli lo stato da cui partire">
          <div className="table-wrap"><table className="data-table state-table">
            <thead><tr><th>Data</th><th className="num">Strumenti</th><th className="num">Liquidità</th><th className="num">Valore alla data</th><th className="num">Valore oggi</th><th><span className="sr-only">Azioni</span></th></tr></thead>
            <tbody>{states.map(s => {
              const chosen = s.id === selected;
              return <tr key={s.id} className={`clickable-row${chosen ? " is-selected" : ""}`} onClick={event => {
                if ((event.target as HTMLElement).closest("button, a, input")) return;
                setSelected(s.id);
              }}>
                <td><label className="state-pick">
                  <input type="radio" name="plan-state" checked={chosen} onChange={() => setSelected(s.id)} aria-label={`Parti dallo stato al ${formatDate(s.as_of)}`} />
                  <b>{formatDate(s.as_of)}</b></label>
                  {s.note ? <span className="sub state-note">{s.note}</span> : null}</td>
                <td className="num">{s.rows.length}</td>
                <td className="num">{formatCurrency(s.cash)}</td>
                <td className="num">{s.as_of_total_value != null ? formatCurrency(s.as_of_total_value) : <span title={`Manca il prezzo al ${formatDate(s.as_of)} di almeno uno strumento`}>n.d.</span>}</td>
                <td className="num"><b>{s.total_value != null ? formatCurrency(s.total_value) : <span title="Manca il prezzo di almeno uno strumento">n.d.</span>}</b></td>
                <td className="num"><MoreMenu label={`Azioni sullo stato al ${formatDate(s.as_of)}`} items={[
                  { label: "Nuovo stato da questo", hint: "stessi strumenti, data di oggi", icon: "plus", onSelect: () => open(undefined, nextStateDraft(s, todayIsoDate())) },
                  { label: "Modifica", icon: "edit", onSelect: () => open(s, stateDraft(s)) },
                  ...(canDelete ? [{ label: "Elimina stato", hint: "il piano calcolato da qui non sarà più disponibile", danger: true, separated: true, onSelect: () => void remove(s) }] : [])
                ]} /></td>
              </tr>;
            })}</tbody>
          </table></div>
          <p className="plan-note">Quando le operazioni del piano sono fatte, aggiungi un nuovo stato e ricalcola: il piano parte sempre da uno stato.</p>
        </Card>
        {state ? <StateComposition key={state.id} state={state} /> : null}
      </div>

      <TransitionPlanPanel states={states} targets={targets} models={models} stateId={selected} onStateChange={setSelected} />
    </>}

    {editing ? <StateEditor key={editing.key} base={editing.base} initial={editing.draft} options={options} defaults={defaults}
      onCancel={() => setEditing(null)}
      onSaved={async saved => { setEditing(null); setMessage(`Stato al ${formatDate(saved.as_of)} salvato.`); setSelected(saved.id); await reload().catch(e => setError(errorMessage(e))); }} /> : null}
  </section></main>;
}

/** La composizione dello stato scelto, ai prezzi di quel giorno o di oggi. */
function StateComposition({ state }: { state: PortfolioState }) {
  // Uno stato di oggi o futuro ha un solo prezzo: quello di oggi. Se alla data
  // manca un prezzo si parte da oggi, per non mostrare un totale monco.
  const past = state.as_of < todayIsoDate();
  const [valuation, setValuation] = useState<StateValuation>(past && state.as_of_complete ? "as_of" : "today");
  const asOf = valuation === "as_of";
  const rows = state.rows.map(r => ({ ...r, value: asOf ? r.as_of_market_value : r.market_value, category: rowCategory(r) }))
    .sort((a, b) => (b.value ?? -1) - (a.value ?? -1));
  const total = rows.reduce((sum, r) => sum + (r.value ?? 0), 0) + state.cash;
  const partial = rows.some(r => r.value == null);
  const categories = new Map<string, number>();
  for (const r of rows) categories.set(r.category, (categories.get(r.category) ?? 0) + (r.value ?? 0));
  if (state.cash > 0) categories.set("cash", (categories.get("cash") ?? 0) + state.cash);
  const share = (value: number | null) => value == null ? "n.d." : total > 0 ? formatPercent(value / total * 100, 1) : "—";
  const title = `Composizione al ${formatDate(state.as_of)}`;
  return <Card title={title} className="state-composition" aside={past ? <SegmentedControl small ariaLabel={`Prezzi della ${title.toLowerCase()}`} value={valuation}
    onChange={v => setValuation(v as StateValuation)}
    options={[{ value: "as_of", label: `Al ${formatDate(state.as_of).slice(0, 5)}` }, { value: "today", label: "Oggi" }]} /> : undefined}>
    <div className="state-total"><span className="figure-xl">{formatCurrency(total)}</span>
      <span className="small">{asOf ? `ai prezzi del ${formatDate(state.as_of)}` : "ai prezzi di oggi"}{partial ? ", senza gli strumenti privi di prezzo" : ""}</span></div>
    <StackBar label={title} legend="none" parts={[...categories].map(([key, value]) => ({ key, label: categoryLabel(key), value, color: categoryColor(key) }))} />
    <ul className={`alloc-list state-alloc${rows.length > 3 ? " state-alloc-cols" : ""}`}>
      {rows.map(r => <li key={r.card_id}>
        <i className="legend-dot" style={{ background: categoryColor(r.category) }} />
        <span className="state-alloc-name">{r.card_name || r.card_id}<small> · {categoryLabel(r.category)}</small></span>
        <span className="figure">{r.value != null ? formatCurrency(r.value) : "n.d."}</span>
        <span className="figure muted">{share(r.value)}</span>
      </li>)}
      {state.cash > 0 || !rows.length ? <li>
        <i className="legend-dot" style={{ background: categoryColor("cash") }} />
        <span className="state-alloc-name">Liquidità</span>
        <span className="figure">{formatCurrency(state.cash)}</span>
        <span className="figure muted">{share(state.cash)}</span>
      </li> : null}
    </ul>
  </Card>;
}
