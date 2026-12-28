import { useState } from "react";
import { Link } from "react-router-dom";

import ModelOrderControls, { modelDragProps } from "../../components/ModelOrderControls";
import SearchableSelect from "../../components/SearchableSelect";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { MoreMenu } from "../../components/ui/Menu";
import Switch from "../../components/ui/Switch";
import { formatCurrency, formatNumber, formatWeight } from "../../lib/format";
import { amountShare, ordered, previewNumber, reorderItems, type ModelPositionDraft } from "../../lib/modelAllocation";
import type { InstrumentCardSummary } from "../../types/instrument";
import { typeTag } from "../instruments/model";
import { PORTFOLIO_CATEGORIES } from "../../lib/organization";
import { categoryColor, categoryLabel } from "./model";
import type { ModelDraft } from "./useModelDraft";

/** Il peso effettivo di ogni strumento acceso, come lo calcola il backend: le
 *  percentuali (o i controvalori, a quote) delle sole posizioni accese, riportate
 *  a 100. */
export function flatWeights(positions: ModelPositionDraft[], byShares: boolean, prices: Map<string, number | null>) {
  const raw = new Map(positions.map((position) => {
    if (!position.enabled) return [position.card_id, 0] as const;
    if (!byShares) return [position.card_id, previewNumber(position.weight_pct)] as const;
    const price = prices.get(position.card_id);
    return [position.card_id, price == null ? 0 : price * previewNumber(position.shares)] as const;
  }));
  const total = [...raw.values()].reduce((sum, value) => sum + value, 0);
  return { raw, total, share: (id: string) => total > 0 ? (raw.get(id) ?? 0) / total * 100 : 0 };
}

/**
 * Gli strumenti di un modello per strumenti, modificabili in riga: interruttore,
 * peso inserito (o quote), peso effettivo, barra e controvalore sulla cifra
 * target. L'ordine si cambia con la maniglia o con le frecce.
 */
export default function InstrumentsTable({ draft, cardById, categoryOf, prices, amount }: {
  draft: ModelDraft;
  cardById: Map<string, InstrumentCardSummary>;
  categoryOf: (cardId: string) => string;
  /** Il prezzo in euro di una quota, dalla composizione: serve a quote. */
  prices: Map<string, number | null>;
  amount: number | null;
}) {
  const { positions, setPositions, patchPosition, removePosition, positionSort, setPositionSort, cards, addPosition, portfolio } = draft;
  const [toAdd, setToAdd] = useState("");
  const [notice, setNotice] = useState("");
  const byShares = draft.allocationMode === "shares" && portfolio?.kind !== "benchmark";
  const weights = flatWeights(positions, byShares, prices);
  const shown = ordered(positions, positionSort, (position) => position.enabled ? weights.share(position.card_id) : 0);
  const inputTotal = positions.filter((position) => position.enabled).reduce((sum, position) => sum + previewNumber(position.weight_pct), 0);
  const maxShare = Math.max(...positions.map((position) => weights.share(position.card_id)), 1);
  const available = cards.filter((card) => !positions.some((position) => position.card_id === card.id));
  const offCount = positions.filter((position) => !position.enabled).length;

  function move(fromId: string, toId: string) {
    const items = ordered(positions, "manual", () => null);
    const from = items.findIndex((item) => item.card_id === fromId), to = items.findIndex((item) => item.card_id === toId);
    if (from < 0 || to < 0) return;
    setPositions(reorderItems(items, from, to));
    setNotice("Ordine aggiornato: salva il modello per conservarlo.");
  }

  function add() {
    const card = cards.find((item) => item.id === toAdd);
    if (!card) return;
    addPosition(card);
    setToAdd("");
  }

  return <Card title="Strumenti" className="model-instruments" aside={<>
    <span className="small muted">Ordine</span>
    <SegmentedControl small ariaLabel="Ordine degli strumenti" value={positionSort} onChange={(value) => setPositionSort(value as typeof positionSort)}
      options={[{ value: "manual", label: "Il mio" }, { value: "weight", label: "Per peso" }]} />
  </>}>
    <div className="table-wrap"><table className="data-table alloc-table">
      <thead><tr>
        <th aria-label="Ordine" /><th>Attivo</th><th>Strumento</th><th>Categoria</th>
        {byShares ? <><th className="num">Quote</th><th className="num">Prezzo</th><th className="num">Controvalore</th></> : <th className="num">Peso inserito</th>}
        <th className="num">Peso effettivo</th><th>Peso</th>
        {!byShares && amount != null ? <th className="num">Su {formatCurrency(amount)}</th> : null}
        <th aria-label="Azioni" />
      </tr></thead>
      <tbody>
        {shown.map((position, index) => {
          const card = cardById.get(position.card_id);
          const share = weights.share(position.card_id);
          const category = categoryOf(position.card_id);
          const price = prices.get(position.card_id);
          return <tr key={position.card_id} data-card-id={position.card_id} className={position.enabled ? undefined : "row-off"}
            {...modelDragProps(position.card_id, "flat-positions", positionSort === "manual", (from) => move(from, position.card_id))}>
            <td className="order-cell"><ModelOrderControls id={position.card_id} group="flat-positions" label={position.card_name} index={index} count={shown.length}
              disabled={positionSort !== "manual"} onMove={(direction) => move(position.card_id, shown[index + direction].card_id)} /></td>
            <td><Switch checked={position.enabled} onChange={(enabled) => patchPosition(position.card_id, { enabled })}>
              <span className="sr-only">Includi {position.card_name} nel modello</span>
            </Switch></td>
            <td>
              <Link className="row-name" to={`/instruments/${position.card_id}`}>{position.card_name}</Link>
              <div className="sub">{card ? <span className="type-tag">{typeTag(card)}</span> : null}{position.canonical_symbol || position.isin}</div>
            </td>
            <td><span className="cat-label"><i className="legend-dot" style={{ background: categoryColor(category) }} />
              <select className="cat-select" aria-label={`Categoria di ${position.card_name}`} value={category === "unclassified" ? "" : category}
                disabled={!draft.organization} onChange={(event) => void draft.assignCategory(position.card_id, event.target.value)}>
                {category === "unclassified" ? <option value="">{categoryLabel(category)}</option> : null}
                {PORTFOLIO_CATEGORIES.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </select></span></td>
            {byShares ? <>
              <td className="num inputs"><input inputMode="decimal" aria-label={`Quote ${position.card_name}`} value={position.shares}
                onChange={(event) => patchPosition(position.card_id, { shares: event.target.value })} /></td>
              <td className="num figure">{price == null ? "n.d." : formatCurrency(price)}</td>
              <td className="num figure">{position.enabled && price != null ? formatCurrency(price * previewNumber(position.shares)) : "—"}</td>
            </> : <td className="num inputs"><input inputMode="decimal" aria-label={`Peso ${position.card_name} (%)`} value={position.weight_pct}
              onChange={(event) => patchPosition(position.card_id, { weight_pct: event.target.value })} /><span className="unit">%</span></td>}
            <td className="num figure">{position.enabled ? formatWeight(share) : <span className="muted">spento</span>}</td>
            <td className="bar-cell"><span className="wbar-track"><span className="wbar-fill" style={{ width: `${position.enabled ? share / maxShare * 100 : 0}%` }} /></span></td>
            {!byShares && amount != null ? <td className="num figure">{position.enabled ? formatCurrency(amountShare(amount, share)) : "—"}</td> : null}
            <td className="row-menu-cell"><MoreMenu label={`Azioni · ${position.card_name}`} items={[
              { label: "Apri la scheda", icon: "right", to: `/instruments/${position.card_id}` },
              { label: "Togli dal modello", icon: "x", danger: true, separated: true, onSelect: () => removePosition(position.card_id) },
            ]} /></td>
          </tr>;
        })}
        {!positions.length ? <tr><td colSpan={10}><p className="empty-state">Nessuno strumento: aggiungine uno qui sotto.</p></td></tr> : null}
      </tbody>
      {positions.length ? <tfoot><tr className="total-row">
        <td /><td colSpan={3}>Totale degli attivi</td>
        {byShares ? <><td /><td /><td className="num figure">{formatCurrency(weights.total)}</td></>
          : <td className="num figure">{formatNumber(inputTotal, 1)} %</td>}
        <td className="num figure">{weights.total > 0 ? "100 %" : "—"}</td><td />
        {!byShares && amount != null ? <td className="num figure">{formatCurrency(amount)}</td> : null}
        <td />
      </tr></tfoot> : null}
    </table></div>
    <div className="add-row">
      <SearchableSelect label="Aggiungi strumento o indice" value={toAdd} onChange={setToAdd} placeholder="Cerca nome, ticker o ISIN fra le schede"
        options={available.map((card) => ({ value: card.id, label: card.name ?? card.id, detail: [card.instrument_type === "index" ? "Indice" : null, card.canonical_symbol, card.isin].filter(Boolean).join(" · ") }))} />
      <button type="button" className="button" disabled={!toAdd} onClick={add}><Icon name="plus" />Aggiungi</button>
    </div>
    <p className="note">{offCount
      ? `Spento, uno strumento resta salvato ma non conta: i pesi degli altri si riportano a 100 nelle stesse proporzioni.`
      : byShares ? "A quote i pesi vengono dal controvalore, ai prezzi in cache." : "Le percentuali si riportano a 100. Trascina dalla maniglia per cambiare l'ordine."}</p>
    <p className="note" aria-live="polite">{notice}</p>
  </Card>;
}
