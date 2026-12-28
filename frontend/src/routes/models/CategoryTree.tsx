import { Fragment, useState } from "react";
import { Link } from "react-router-dom";

import { useConfirm } from "../../components/ConfirmDialog";
import ModelOrderControls, { modelDragProps } from "../../components/ModelOrderControls";
import SearchableSelect from "../../components/SearchableSelect";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { MoreMenu, type MenuItem } from "../../components/ui/Menu";
import Switch from "../../components/ui/Switch";
import { formatCurrency, formatPercent } from "../../lib/format";
import { amountShare, ordered, reorderItems, resolveModelAllocation, type ModelCategoryDraft, type ModelPositionDraft, type WeightBasis } from "../../lib/modelAllocation";
import { PORTFOLIO_CATEGORIES } from "../../lib/organization";
import type { InstrumentCardSummary } from "../../types/instrument";
import { typeTag } from "../instruments/model";
import type { ModelDraft } from "./useModelDraft";
import AddCategoryField from "./AddCategoryField";

/** Un peso con al più due decimali, scritto come lo si scriverebbe a mano. */
const draftWeight = (value: number) => String(Math.round(value * 100) / 100).replace(".", ",");
const pct = (value: number | undefined) => formatPercent(value ?? 0, 1);

/**
 * Un modello per categorie in una tabella ad albero: le categorie con il loro
 * peso, sotto gli strumenti con il peso relativo alla categoria o assoluto sul
 * portafoglio (si converte senza cambiare il portafoglio), il peso nella
 * categoria e sul portafoglio. I pesi si riportano a 100 a ogni livello.
 */
export default function CategoryTree({ draft, cardById, amount }: {
  draft: ModelDraft;
  cardById: Map<string, InstrumentCardSummary>;
  amount: number | null;
}) {
  const confirm = useConfirm();
  const { categories, setCategories, positions, setPositions, patchPosition, cards, addPosition, categorySort, positionSort } = draft;
  const [adding, setAdding] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const allocation = resolveModelAllocation(categories, positions);
  const unused = PORTFOLIO_CATEGORIES.filter((category) => !categories.some((node) => node.id === category.id));
  const available = cards.filter((card) => !positions.some((position) => position.card_id === card.id));
  const sort = categorySort === "weight" && positionSort === "weight" ? "weight" : "manual";
  const money = (value: number) => amount == null ? null : formatCurrency(amountShare(amount, value));
  const roots = ordered(categories.filter((category) => category.parent_id === null), categorySort, (category) => allocation.categoryWeights[category.id]);
  const total = allocation.categoryInputTotal;

  const changeCategory = (id: string, patch: Partial<ModelCategoryDraft>) =>
    setCategories(categories.map((category) => category.id === id ? { ...category, ...patch } : category));

  function addCategory(id: string) {
    const entry = PORTFOLIO_CATEGORIES.find((category) => category.id === id);
    if (!entry || categories.some((category) => category.id === id)) return;
    const order = Math.max(-1, ...categories.filter((category) => category.parent_id === null).map((category) => category.sort_order)) + 1;
    setCategories([...categories, { id, parent_id: null, name: entry.label, weight_pct: "0", sort_order: order }]);
  }

  async function removeCategory(node: ModelCategoryDraft) {
    const removed = positions.filter((position) => position.category_id === node.id);
    if (removed.length && !await confirm({
      title: `Rimuovi ${node.name}`,
      message: `Verranno tolti dal modello: ${removed.map((position) => position.card_name).join(", ")}. Le schede degli strumenti restano salvate.`,
      confirmLabel: "Rimuovi categoria",
      danger: true
    })) return;
    setCategories(categories.filter((category) => category.id !== node.id));
    setPositions(positions.filter((position) => position.category_id !== node.id));
  }

  /** Cambia base senza far saltare il peso: il campo riparte dal valore effettivo. */
  function changeBasis(position: ModelPositionDraft, basis: WeightBasis) {
    if (basis === position.weight_basis) return;
    patchPosition(position.card_id, basis === "absolute"
      ? { weight_basis: basis, absolute_weight_pct: draftWeight(allocation.weights[position.card_id] ?? 0) }
      : { weight_basis: basis, relative_weight_pct: draftWeight(allocation.relativeWeights[position.card_id] ?? 0) });
  }

  function moveCategory(fromId: string, toId: string) {
    const siblings = ordered(categories.filter((category) => category.parent_id === null), "manual", () => null);
    const from = siblings.findIndex((category) => category.id === fromId), to = siblings.findIndex((category) => category.id === toId);
    if (from < 0 || to < 0) return;
    const moved = reorderItems(siblings, from, to);
    setCategories(categories.map((category) => moved.find((node) => node.id === category.id) ?? category));
    setNotice("Ordine delle categorie aggiornato.");
  }

  function movePosition(categoryId: string, fromId: string, toId: string) {
    const members = ordered(positions.filter((position) => position.category_id === categoryId), "manual", () => null);
    const from = members.findIndex((position) => position.card_id === fromId), to = members.findIndex((position) => position.card_id === toId);
    if (from < 0 || to < 0) return;
    const moved = reorderItems(members, from, to);
    setPositions(positions.map((position) => moved.find((node) => node.card_id === position.card_id) ?? position));
    setNotice("Ordine degli strumenti aggiornato.");
  }

  function moveTo(position: ModelPositionDraft, categoryId: string) {
    patchPosition(position.card_id, {
      category_id: categoryId,
      sort_order: Math.max(-1, ...positions.filter((item) => item.category_id === categoryId).map((item) => item.sort_order)) + 1
    });
    setNotice(`${position.card_name}: peso relativo conservato, peso sul portafoglio ricalcolato.`);
  }

  return <Card title="Categorie e strumenti" className="model-instruments" aside={<>
    <span className="small muted">Ordine</span>
    <SegmentedControl small ariaLabel="Ordine di categorie e strumenti" value={sort} onChange={(value) => {
      draft.setCategorySort(value as typeof categorySort);
      draft.setPositionSort(value as typeof positionSort);
    }} options={[{ value: "manual", label: "Il mio" }, { value: "weight", label: "Per peso" }]} />
  </>}>
    <p className="small muted card-intro">I pesi si riportano a 100 a ogni livello. Uno strumento ha un peso <b>relativo</b> alla categoria
      oppure <b>assoluto</b> sul portafoglio: l'assoluto diventa relativo dividendo per il peso della categoria.</p>
    <div className="table-wrap"><table className="data-table alloc-table tree-table">
      <thead><tr>
        <th aria-label="Ordine" /><th>Attivo</th><th>Voce</th><th className="num">Peso inserito</th><th>Tipo di peso</th>
        <th className="num">Nella categoria</th><th className="num">Sul portafoglio</th><th>Peso</th><th aria-label="Azioni" />
      </tr></thead>
      <tbody>
        {roots.map((node, index) => {
          const on = node.enabled !== false;
          const members = ordered(positions.filter((position) => position.category_id === node.id), positionSort, (position) => allocation.weights[position.card_id]);
          const weight = allocation.categoryWeights[node.id] ?? 0;
          const others = categories.filter((category) => category.id !== node.id && category.parent_id === null);
          return <Fragment key={node.id}>
            <tr className={`tree-category${on ? "" : " row-off"}`} data-category-id={node.id}
              {...modelDragProps(node.id, "categories", categorySort === "manual", (from) => moveCategory(from, node.id))}>
              <td className="order-cell"><ModelOrderControls id={node.id} group="categories" label={node.name} index={index} count={roots.length}
                disabled={categorySort !== "manual"} onMove={(direction) => moveCategory(node.id, roots[index + direction].id)} /></td>
              <td><Switch checked={on} onChange={(enabled) => changeCategory(node.id, { enabled })}><span className="sr-only">Includi {node.name} nel modello</span></Switch></td>
              <td><b>{node.name}</b>{!on ? <span className="muted small"> esclusa: le altre si riportano a 100</span> : null}</td>
              <td className="num inputs"><input inputMode="decimal" aria-label={`Peso ${node.name} (%)`} value={node.weight_pct}
                onChange={(event) => changeCategory(node.id, { weight_pct: event.target.value })} /><span className="unit">%</span></td>
              <td />
              <td className="num muted">—</td>
              <td className="num figure"><b>{on ? pct(weight) : "—"}</b>{on && money(weight) ? <div className="sub">{money(weight)}</div> : null}</td>
              <td />
              <td className="row-menu-cell"><MoreMenu label={`Azioni · ${node.name}`} items={[
                { label: `Rimuovi la categoria`, icon: "x", danger: true, onSelect: () => void removeCategory(node) },
              ]} /></td>
            </tr>
            {on ? members.map((position, memberIndex) => {
              const card = cardById.get(position.card_id);
              const absolute = position.weight_basis === "absolute";
              const items: MenuItem[] = [
                { label: "Apri la scheda", icon: "right", to: `/instruments/${position.card_id}` },
                ...others.map((category, i): MenuItem => ({ label: `Sposta in ${category.name}`, separated: i === 0, onSelect: () => moveTo(position, category.id) })),
                { label: "Togli dal modello", icon: "x", danger: true, separated: true, onSelect: () => setPositions(positions.filter((item) => item.card_id !== position.card_id)) },
              ];
              return <tr key={position.card_id} data-card-id={position.card_id} className={`tree-member${position.enabled ? "" : " row-off"}`}
                {...modelDragProps(position.card_id, `positions:${node.id}`, positionSort === "manual", (from) => movePosition(node.id, from, position.card_id))}>
                <td className="order-cell"><ModelOrderControls id={position.card_id} group={`positions:${node.id}`} label={position.card_name} index={memberIndex} count={members.length}
                  disabled={positionSort !== "manual"} onMove={(direction) => movePosition(node.id, position.card_id, members[memberIndex + direction].card_id)} /></td>
                <td><Switch checked={position.enabled} onChange={(enabled) => patchPosition(position.card_id, { enabled })}><span className="sr-only">Includi {position.card_name} nel modello</span></Switch></td>
                <td className="tree-indent">
                  <Link className="row-name" to={`/instruments/${position.card_id}`}>{position.card_name}</Link>
                  <div className="sub">{card ? <span className="type-tag">{typeTag(card)}</span> : null}{position.canonical_symbol || position.isin}</div>
                </td>
                <td className="num inputs">{absolute
                  ? <input inputMode="decimal" aria-label={`Peso assoluto · ${position.card_name} (%)`} value={position.absolute_weight_pct}
                    onChange={(event) => patchPosition(position.card_id, { absolute_weight_pct: event.target.value })} />
                  : <input inputMode="decimal" aria-label={`Peso relativo · ${position.card_name} (%)`} value={position.relative_weight_pct}
                    onChange={(event) => patchPosition(position.card_id, { relative_weight_pct: event.target.value })} />}<span className="unit">%</span></td>
                <td><SegmentedControl small ariaLabel={`Tipo di peso · ${position.card_name}`} value={position.weight_basis}
                  onChange={(basis) => changeBasis(position, basis as WeightBasis)}
                  options={[{ value: "relative", label: "Relativo" }, { value: "absolute", label: "Assoluto" }]} /></td>
                <td className="num figure">{position.enabled ? pct(allocation.relativeWeights[position.card_id]) : "—"}<div className="sub">di {node.name}</div></td>
                <td className="num figure">{position.enabled ? pct(allocation.weights[position.card_id]) : <span className="muted">spento</span>}
                  {position.enabled && money(allocation.weights[position.card_id] ?? 0) ? <div className="sub">{money(allocation.weights[position.card_id] ?? 0)}</div> : null}</td>
                <td className="bar-cell"><span className="wbar-track"><span className="wbar-fill" style={{ width: `${position.enabled ? Math.min(allocation.weights[position.card_id] ?? 0, 100) : 0}%` }} /></span></td>
                <td className="row-menu-cell"><MoreMenu label={`Azioni · ${position.card_name}`} items={items} /></td>
              </tr>;
            }) : null}
            {on ? <tr className="tree-add">
              <td colSpan={2} />
              <td colSpan={7} className="tree-indent">{adding === node.id
                ? <div className="add-row">
                  <SearchableSelect label={`Aggiungi strumento o indice · ${node.name}`} value="" placeholder="Cerca nome, ticker o ISIN"
                    options={available.map((card) => ({ value: card.id, label: card.name ?? card.id, detail: [card.instrument_type === "index" ? "Indice" : null, card.canonical_symbol, card.isin].filter(Boolean).join(" · ") }))}
                    onChange={(id) => { const card = cards.find((item) => item.id === id); if (card) { addPosition(card, node.id); setAdding(null); } }} />
                  <button type="button" className="button button-quiet" onClick={() => setAdding(null)}>Chiudi</button>
                </div>
                : <button type="button" className="link-action" onClick={() => setAdding(node.id)}><Icon name="plus" size={12} />Strumento o indice in {node.name}</button>}
                {!members.length && weight > 0 ? <span className="small muted"> · senza uno strumento puoi usare un indice della categoria</span> : null}
              </td>
            </tr> : null}
          </Fragment>;
        })}
        {!roots.length ? <tr><td colSpan={9}><p className="empty-state">Nessuna categoria: aggiungine una qui sotto.</p></td></tr> : null}
      </tbody>
      {roots.length ? <tfoot><tr className="total-row">
        <td /><td colSpan={2}>Somma delle categorie</td>
        <td className="num figure">{Math.abs(total - 100) < 1e-6 ? pct(total) : `${pct(total)} → 100`}</td>
        <td colSpan={2} /><td className="num figure">{total > 0 ? "100 %" : "—"}</td><td colSpan={2} />
      </tr></tfoot> : null}
    </table></div>
    <AddCategoryField unused={unused} onAdd={addCategory} />
    <div className={`alloc-status${allocation.complete ? "" : " alloc-status-warn"}`} role="status">
      <Icon name={allocation.complete ? "check" : "warn"} />
      {allocation.complete
        ? <span><b>Allocazione completa.</b> Ogni categoria attiva ha almeno uno strumento o un indice.</span>
        : <span><b>Modello incompleto: puoi salvarlo e completarlo dopo.</b> {allocation.issues.join(" ")} Analisi, confronti e Laboratorio richiedono un'allocazione completa.</span>}
    </div>
    <p className="note" aria-live="polite">{notice}</p>
  </Card>;
}
