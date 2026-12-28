import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { deletePortfolio, getModelsOverview, listPortfolios } from "../api/portfolios";
import { createTargetModel, deleteTargetModel, listTargetModels } from "../api/targetModels";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/ConfirmDialog";
import PageSkeleton from "../components/PageSkeleton";
import { portfolioColor } from "../components/WealthView";
import { SignedFigure } from "../components/ui/Figure";
import Icon from "../components/ui/Icon";
import { Card, PageHead } from "../components/ui/Layout";
import { MenuButton, MoreMenu, type MenuItem } from "../components/ui/Menu";
import { Pill } from "../components/ui/Pill";
import Spark from "../components/ui/Spark";
import { GuideHelp } from "../guide/GuideHelp";
import { useHistoryRefresh } from "../history/HistoryProvider";
import { errorMessage, plural } from "../lib/format";
import type { ModelOverviewItem, ModelsOverview, PortfolioSummary, TargetPortfolioStatus } from "../types/portfolio";
import type { TargetModel } from "../types/targetModels";
import {
  categoryAbbreviations, categoryColor, constructionLabel, kindLabel, rebalancingLabel, targetMeta, targetParts, usageText
} from "./models/model";
import { duplicateModelById } from "./models/actions";
import CategoryBar from "./models/CategoryBar";
import NewModelPanel from "./models/NewModelPanel";
import NewTargetPanel from "./models/NewTargetPanel";

/**
 * Modelli: in alto gli obiettivi dei portafogli reali (pesi e bande che
 * Posizioni e Pianificazione controllano), in card con lo stato di ogni
 * portafoglio collegato; sotto i modelli per l'analisi (portafogli modello e
 * benchmark) in tabella, con la composizione per categoria, un anno e dove li usi.
 */
export default function ModelsPage() {
  const navigate = useNavigate();
  const confirm = useConfirm();
  const { canDelete } = useAuth();
  const [overview, setOverview] = useState<ModelsOverview | null>(null);
  const [targets, setTargets] = useState<TargetModel[] | null>(null);
  const [real, setReal] = useState<PortfolioSummary[]>([]);
  const [creating, setCreating] = useState<"portfolio" | "benchmark" | "target" | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const sequence = useRef(0);

  useHistoryRefresh(() => { void load(); });
  useEffect(() => { void load(); }, []);

  async function load() {
    const ticket = ++sequence.current;
    try {
      const [models, objectives, owned] = await Promise.all([
        getModelsOverview(), listTargetModels(), listPortfolios("real").catch(() => null)
      ]);
      if (ticket !== sequence.current) return;
      setOverview(models);
      setTargets(objectives);
      setReal(owned?.results ?? []);
      setError("");
    } catch (currentError) {
      if (ticket === sequence.current) setError(errorMessage(currentError));
    }
  }

  async function run(action: () => Promise<unknown>, done: string) {
    setError("");
    setMessage("");
    try {
      await action();
      setMessage(done);
      await load();
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  async function duplicateTarget(target: TargetModel) {
    await run(() => createTargetModel({
      name: `${target.name} (copia)`.slice(0, 160),
      description: target.description,
      categories: target.categories,
      measure: target.measure,
      leveraged: target.leveraged,
      target_amount: target.target_amount,
    }), `Creata una copia di "${target.name}".`);
  }

  async function removeTarget(target: TargetModel) {
    const ok = await confirm({
      title: "Elimina obiettivo",
      message: `Vuoi eliminare definitivamente "${target.name}"?`,
      confirmLabel: "Elimina",
      danger: true
    });
    if (ok) await run(() => deleteTargetModel(target.id, target.revision), "Obiettivo eliminato.");
  }

  async function duplicateModel(model: ModelOverviewItem) {
    await run(() => duplicateModelById(model.id), `Creata una copia di "${model.name}".`);
  }

  async function removeModel(model: ModelOverviewItem) {
    const ok = await confirm({
      title: "Elimina modello",
      message: `Vuoi eliminare definitivamente "${model.name}"?`,
      confirmLabel: "Elimina",
      danger: true
    });
    if (ok) await run(() => deletePortfolio(model.id), "Modello eliminato.");
  }

  if (!overview || !targets) {
    return <main className="workspace-page">
      {error ? <div className="error-banner">{error}</div> : <PageSkeleton tiles={4} rows={6} />}
    </main>;
  }

  const colors = new Map(real.map((portfolio, index) => [portfolio.id, portfolioColor(index)]));
  const statusById = new Map(overview.target_status.map((item) => [item.portfolio_id, item]));
  const models = [...overview.models].sort((left, right) => left.name.localeCompare(right.name, "it"));

  const newItems: MenuItem[] = [
    { label: "Obiettivo di un portafoglio", onSelect: () => { setMessage(""); setCreating("target"); } },
    { label: "Portafoglio modello", onSelect: () => { setMessage(""); setCreating("portfolio"); } },
    { label: "Benchmark personale", onSelect: () => { setMessage(""); setCreating("benchmark"); } },
  ];

  function modelMenu(model: ModelOverviewItem): MenuItem[] {
    return [
      { label: "Apri", icon: "right", to: `/models/${model.id}` },
      { label: "Confronta in Analisi", icon: "chart", to: `/analysis?portfolio=${encodeURIComponent(model.id)}`, disabled: !model.complete },
      { label: "Simula nel Laboratorio CMA", to: `/models/construction?model=${encodeURIComponent(model.id)}`, disabled: !model.complete },
      { label: "Duplica", onSelect: () => void duplicateModel(model) },
      ...(canDelete ? [{ label: "Elimina", danger: true, separated: true, onSelect: () => void removeModel(model) }] : []),
    ];
  }

  return (
    <main className="workspace-page">
      {creating === "target" ? <NewTargetPanel onClose={() => setCreating(null)}
        onStart={(start) => navigate("/models/targets/new", { state: { start } })} />
        : creating ? <NewModelPanel kind={creating} onClose={() => setCreating(null)}
          onCreated={(model) => navigate(`/models/${model.id}`)} /> : null}
      <section className="page-section models-page">
        <div className="page-band full-bleed">
          <PageHead
            title="Modelli"
            help={<GuideHelp topic="modelli" />}
            meta={<>
              <span>Obiettivi per i tuoi portafogli e allocazioni ipotetiche da confrontare</span>
              <span>{plural(targets.length, "obiettivo", "obiettivi")} · {plural(models.length, "modello", "modelli")}</span>
            </>}
            actions={<MenuButton primary icon="plus" label="Nuovo" items={newItems} />}
          />
        </div>

        {error ? <div className="error-banner">{error}</div> : null}
        {message ? <div className="status-banner" role="status">{message}</div> : null}

        <div className="section-title">
          <h2>Obiettivi dei tuoi portafogli</h2>
          <p>Pesi e bande che Posizioni e Pianificazione controllano. Un obiettivo può servire più portafogli.</p>
        </div>
        <div className="target-cards">
          {targets.map((target) => <TargetCard key={target.id} target={target} statusById={statusById} colors={colors}
            onOpen={() => navigate(`/models/targets/${target.id}`)}
            menu={[
              { label: "Apri l'obiettivo", icon: "right", to: `/models/targets/${target.id}` },
              { label: "Duplica", onSelect: () => void duplicateTarget(target) },
              ...(canDelete ? [{
                label: "Elimina", danger: true, separated: true, disabled: target.linked_portfolios.length > 0,
                hint: target.linked_portfolios.length ? "prima va scollegato dai portafogli" : undefined,
                onSelect: () => void removeTarget(target)
              }] : []),
            ]} />)}
          <button type="button" className="new-card" onClick={() => { setMessage(""); setCreating("target"); }}>
            <Icon name="plus" size={20} />
            <span>Nuovo obiettivo</span>
            <span className="small">Categorie, strumenti facoltativi, bande</span>
          </button>
        </div>
        {overview.unassigned.length ? <div className="hint-row">
          <Icon name="help" size={16} />
          <span>
            {overview.unassigned.map((portfolio, index) => <span key={portfolio.id}>
              {index ? (index === overview.unassigned.length - 1 ? " e " : ", ") : null}<b>{portfolio.name}</b>
            </span>)}
            {overview.unassigned.length === 1 ? " non ha un obiettivo" : " non hanno un obiettivo"}: Posizioni non mostra pesi obiettivo né bande.
          </span>
          {overview.unassigned.length === 1
            ? <Link className="button button-small" to={`/portfolios/real/${overview.unassigned[0].id}?tab=actions`}>Assegnalo in Pianificazione</Link>
            : <MenuButton label="Assegnalo in Pianificazione" items={overview.unassigned.map((portfolio) => ({
              label: portfolio.name, to: `/portfolios/real/${portfolio.id}?tab=actions`
            }))} />}
        </div> : null}

        <div className="section-title">
          <h2>Modelli per l'analisi</h2>
          <p>Allocazioni ipotetiche: si confrontano in Analisi, si simulano nel Laboratorio CMA, possono fare da benchmark.</p>
        </div>
        <Card>
          <div className="table-wrap"><table className="data-table models-table">
            <thead><tr>
              <th>Modello</th><th>Tipo</th><th>Composizione</th><th>Ribilanciamento</th>
              <th className="num">Un anno</th><th>Dove lo usi</th><th aria-label="Azioni" />
            </tr></thead>
            <tbody>
              {models.map((model) => <tr key={model.id} className="clickable-row" onClick={(event) => {
                if (!(event.target as HTMLElement).closest("a, button, .popover")) navigate(`/models/${model.id}`);
              }}>
                <td>
                  <Link className="row-name" to={`/models/${model.id}`}>{model.name}</Link>
                  {!model.complete ? <> <Pill tone="estimate">incompleto</Pill></> : null}
                  {model.description ? <div className="sub">{model.description}</div> : null}
                </td>
                <td>{kindLabel(model)}<div className="sub">{constructionLabel(model)}</div></td>
                <td className="composition-cell">
                  {model.categories.length ? <>
                    <div className="mini-split" role="img" aria-label={`Composizione: ${model.categories.map((c) => `${c.label} ${Math.round(c.weight_pct)} %`).join(", ")}`}>
                      {model.categories.map((category) => <span key={category.id}
                        style={{ width: `${category.weight_pct}%`, background: categoryColor(category.id) }} />)}
                    </div>
                    <div className="sub">{categoryAbbreviations(model)}</div>
                  </> : <span className="muted">{model.position_count ? "da valorizzare" : "vuoto"}</span>}
                </td>
                <td>{rebalancingLabel(model)}</td>
                <td className="num">
                  {model.one_year_pct != null ? <span className="year-cell">
                    {model.spark.length > 1 ? <Spark values={model.spark} height={22} /> : null}
                    <SignedFigure value={model.one_year_pct} kind="percent" decimals={1} />
                  </span> : <span className="muted" title={model.series_error ?? undefined}>n.d.</span>}
                </td>
                <td className="small">{usageText(model) || <span className="muted">—</span>}</td>
                <td className="row-menu-cell"><span className="row-end">
                  <MoreMenu label={`Azioni · ${model.name}`} items={modelMenu(model)} />
                  <Icon name="right" />
                </span></td>
              </tr>)}
              {!models.length ? <tr><td colSpan={7}><p className="empty-state">
                Nessun modello per l'analisi. <button type="button" className="link-action" onClick={() => setCreating("portfolio")}>Crea un portafoglio modello</button> per confrontarlo in Analisi.
              </p></td></tr> : null}
            </tbody>
          </table></div>
          <p className="table-foot">Un anno: il modello ricostruito con i prezzi, ai pesi e con il ribilanciamento indicati. Un modello incompleto non ha serie finché non lo completi.</p>
        </Card>
      </section>
    </main>
  );
}

function TargetCard({ target, statusById, colors, menu, onOpen }: {
  target: TargetModel;
  statusById: Map<string, TargetPortfolioStatus>;
  colors: Map<string, string>;
  menu: MenuItem[];
  onOpen: () => void;
}) {
  const parts = targetParts(target);
  return <article className="card target-card clickable-card" onClick={(event) => {
    if (!(event.target as HTMLElement).closest("a, button, .popover")) onOpen();
  }}>
    <div className="group-card-head">
      <div>
        <h2><Link className="row-name" to={`/models/targets/${target.id}`}>{target.name}</Link></h2>
        {target.description ? <span className="small muted">{target.description}</span> : null}
      </div>
      <MoreMenu label={`Azioni sull'obiettivo ${target.name}`} items={menu} />
    </div>
    {/* In esposizione le categorie sommano oltre 100: la barra resta sul totale. */}
    <CategoryBar label={`Categorie di ${target.name}`} parts={parts} />
    <ul className="target-legend">
      {parts.map((part) => <li key={part.key}>
        <i className="legend-dot" style={{ background: part.color }} />{part.label}
        <b className="figure">{part.value.toLocaleString("it-IT", { maximumFractionDigits: 1 })} %</b>
      </li>)}
    </ul>
    <span className="small muted">{targetMeta(target)}</span>
    <div className="target-card-foot">
      {target.linked_portfolios.length ? target.linked_portfolios.map((portfolio) => {
        const status = statusById.get(portfolio.id);
        return <div key={portfolio.id}>
          <i className="legend-dot" style={{ background: colors.get(portfolio.id) ?? "var(--muted)" }} />
          <span>{portfolio.name}{status?.account_name ? <span className="muted"> · {status.account_name}</span> : null}</span>
          <StatusPill status={status} />
        </div>;
      }) : <div className="muted">Nessun portafoglio collegato</div>}
    </div>
  </article>;
}

function StatusPill({ status }: { status?: TargetPortfolioStatus }) {
  if (!status || status.status === "unavailable") return <Pill tone="neutral">non calcolabile</Pill>;
  if (status.status === "no_band") return <Pill tone="neutral">senza bande</Pill>;
  if (status.status === "within") return <Pill tone="measured">in banda</Pill>;
  return <Pill tone="estimate" title={status.out_of_band.map((row) => `${row.label} ${row.direction}`).join(", ")}>
    {status.out_of_band.length} fuori banda
  </Pill>;
}

