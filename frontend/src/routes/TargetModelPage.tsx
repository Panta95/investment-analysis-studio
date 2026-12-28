import { useMemo } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";

import { createTargetModel, deleteTargetModel } from "../api/targetModels";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/ConfirmDialog";
import PageSkeleton from "../components/PageSkeleton";
import Icon from "../components/ui/Icon";
import { Card, PageHead } from "../components/ui/Layout";
import { MenuButton, MoreMenu, type MenuItem } from "../components/ui/Menu";
import { Pill } from "../components/ui/Pill";
import { GuideHelp } from "../guide/GuideHelp";
import { errorMessage, formatCurrency, plural } from "../lib/format";
import { readTargetAmount } from "../lib/modelAllocation";
import { draftNumber } from "../lib/targetModels";
import { linkedStatus, type TargetCatalog } from "./models/target";
import TargetPosition from "./models/TargetPosition";
import TargetTable from "./models/TargetTable";
import { useTargetDraft, type TargetStart } from "./models/useTargetDraft";

const planning = (id: string) => `/portfolios/real/${id}?tab=actions`;

/**
 * L'obiettivo di un portafoglio: dove sei rispetto all'obiettivo (per ogni
 * categoria tacca, banda e peso di oggi), pesi e bande in una tabella, i
 * portafogli collegati con il loro stato, nome e descrizione. Una bozza sola,
 * salvata o scartata dalla barra in basso. Un obiettivo nuovo arriva dal
 * pannello "Nuovo obiettivo" e si crea dalla stessa barra.
 */
export default function TargetModelPage() {
  const { targetId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const confirm = useConfirm();
  const { canDelete } = useAuth();
  const start = (location.state as { start?: TargetStart } | null)?.start ?? null;
  const draft = useTargetDraft(targetId, start);
  const { target, creating } = draft;

  const catalog: TargetCatalog = useMemo(() => ({
    cards: new Map(draft.cards.map((card) => [card.id, card])),
    groups: new Map(draft.groups.map((group) => [group.id, group])),
    names: draft.names,
  }), [draft.cards, draft.groups, draft.names]);
  let amount: number | null = null;
  try { amount = readTargetAmount(draft.amount); } catch { amount = null; }

  if (!draft.loaded || (!creating && !target)) {
    return <main className="workspace-page">
      {draft.error ? <div className="error-banner">{draft.error}</div> : <PageSkeleton tiles={3} rows={6} />}
    </main>;
  }

  async function save() {
    const saved = await draft.save();
    if (saved && creating) navigate(`/models/targets/${saved.id}`, { replace: true });
  }

  async function duplicate() {
    if (!target) return;
    try {
      const copy = await createTargetModel({
        name: `${target.name} (copia)`.slice(0, 160), description: target.description, categories: target.categories,
        measure: target.measure, leveraged: target.leveraged, target_amount: target.target_amount,
      });
      navigate(`/models/targets/${copy.id}`);
    } catch (currentError) {
      draft.setError(errorMessage(currentError));
    }
  }

  async function remove() {
    if (!target) return;
    const ok = await confirm({ title: "Elimina obiettivo", message: `Vuoi eliminare definitivamente "${target.name}"?`, confirmLabel: "Elimina", danger: true });
    if (!ok) return;
    try {
      await deleteTargetModel(target.id, target.revision);
      navigate("/models");
    } catch (currentError) {
      draft.setError(errorMessage(currentError));
    }
  }

  const linked = target?.linked_portfolios ?? [];
  const visible = draft.categories.filter((category) => draft.shown.includes(category.category_id));
  const items = visible.reduce((sum, category) => sum + category.instruments.length, 0) + (draft.measure === "exposure" ? draft.leveraged.length : 0);
  const names = linked.map((portfolio) => portfolio.name).join(", ");
  const menu: MenuItem[] = [
    { label: "Duplica", hint: linked.length ? `per provare pesi diversi senza toccare ${names}` : undefined, onSelect: () => void duplicate() },
    ...(canDelete ? [{
      label: "Elimina obiettivo", danger: true, separated: true, disabled: linked.length > 0,
      hint: linked.length ? `prima va scollegato da ${names}` : undefined, onSelect: () => void remove(),
    }] : []),
  ];
  const meta = <>
    {creating
      ? <span>{start?.origin ?? "Categorie vuote"} · non ancora creato</span>
      : linked.length
        ? <span>obiettivo di {linked.map((portfolio, index) => <span key={portfolio.id}>{index ? ", " : ""}<Link to={`/portfolios/real/${portfolio.id}`}>{portfolio.name}</Link></span>)}</span>
        : <span>non collegato a un portafoglio</span>}
    <span>misura {draft.measure === "exposure" ? "sull'esposizione" : "sul capitale"}</span>
    <span>{plural(visible.filter((category) => draftNumber(category.weight) > 0).length, "categoria", "categorie")}, {plural(items, "voce", "voci")}</span>
    {target?.description ? <span>{target.description}</span> : null}
  </>;
  const actions = <>
    {linked.length === 1
      ? <Link className="button" to={planning(linked[0].id)}>Pianificazione di {linked[0].name}<Icon name="right" size={12} /></Link>
      : linked.length > 1 ? <MenuButton label="Pianificazione" items={linked.map((portfolio) => ({ label: portfolio.name, to: planning(portfolio.id) }))} /> : null}
    {!creating ? <MoreMenu label="Altre azioni sull'obiettivo" items={menu} /> : null}
  </>;
  const affected = linked.length ? `Posizioni e Pianificazione di ${names} usano ancora quello salvato.` : "";

  return <main className="workspace-page">
    <section className="page-section target-page">
      <div className="page-band full-bleed portfolio-band">
        <PageHead back={{ to: "/models", label: "Modelli" }} title={creating ? draft.name.trim() || "Nuovo obiettivo" : target!.name}
          badges={<Pill plain>Obiettivo</Pill>} help={<GuideHelp topic="modelli" />} meta={meta} actions={actions} />
      </div>
      {draft.message ? <div className="status-banner" role="status">{draft.message}</div> : null}

      <TargetPosition portfolios={draft.watched} categories={draft.categories} shown={draft.shown} dirty={draft.dirty} creating={creating} />
      <TargetTable draft={draft} catalog={catalog} amount={amount} />

      <div className="grid-2">
        <Card title="Collegato a" aside={<span className="small muted">si collega dalla Pianificazione del portafoglio</span>}>
          {creating ? <p className="empty-state">{start?.link && start.source
            ? `Sarà collegato a ${start.source.name} quando lo crei.`
            : "Dopo averlo creato, sceglilo nella Pianificazione di un portafoglio reale."}</p>
            : draft.watched.length ? <div className="table-wrap"><table className="data-table linked-table">
              <tbody>{draft.watched.map((portfolio) => {
                const status = linkedStatus(portfolio.comparison);
                return <tr key={portfolio.id}>
                  <td><span className="cat-label"><i className="legend-dot" style={{ background: portfolio.color }} />
                    <Link className="row-name" to={`/portfolios/real/${portfolio.id}`}>{portfolio.name}</Link></span>
                    {portfolio.accountName ? <div className="sub">{portfolio.accountName}</div> : null}</td>
                  <td className="num figure">{portfolio.comparison ? formatCurrency(portfolio.comparison.total_market_value) : "n.d."}</td>
                  <td><Pill tone={status.tone}>{status.text}</Pill></td>
                  <td className="num"><Link className="button button-small button-quiet" to={planning(portfolio.id)}>Pianificazione</Link></td>
                </tr>;
              })}</tbody>
            </table></div>
              : <p className="empty-state">Nessun portafoglio collegato: sceglilo nella Pianificazione di un portafoglio reale.</p>}
          {linked.length ? <p className="note">Le modifiche valgono per tutti i portafogli collegati, da quando le salvi.</p> : null}
        </Card>
        <Card title="Nome e descrizione">
          <div className="panel-form">
            <label className="field-stack compact-field">
              <span>Nome</span>
              <input value={draft.name} maxLength={160} onChange={(event) => draft.setName(event.target.value)} />
            </label>
            <label className="field-stack compact-field">
              <span>Descrizione</span>
              <textarea className="note-area" maxLength={2000} value={draft.description} placeholder="A cosa serve, come ribilanciarlo"
                onChange={(event) => draft.setDescription(event.target.value)} />
            </label>
          </div>
        </Card>
      </div>

      {draft.dirty ? <div className="draft-bar" role="region" aria-label="Modifiche non salvate">
        {draft.error ? <span className="draft-bar-error">{draft.error}</span>
          : <span>{creating ? "Nuovo obiettivo, non ancora creato." : `Obiettivo non salvato. ${affected}`}</span>}
        <div className="draft-bar-actions">
          {draft.conflict ? <button type="button" className="button" onClick={() => void draft.reload()}>Ricarica l'obiettivo salvato</button>
            : creating ? <button type="button" className="button" disabled={draft.saving} onClick={() => navigate(start?.link && start.source ? planning(start.source.id) : "/models")}>Annulla</button>
              : <button type="button" className="button" disabled={draft.saving} onClick={draft.discard}>Scarta</button>}
          <button type="button" className="button button-primary" disabled={draft.saving || draft.conflict || draft.history.busy || draft.history.stale}
            onClick={() => void save()}>{creating ? "Crea obiettivo" : "Salva obiettivo"}</button>
        </div>
      </div> : draft.error ? <div className="error-banner">{draft.error}</div> : null}
    </section>
  </main>;
}
