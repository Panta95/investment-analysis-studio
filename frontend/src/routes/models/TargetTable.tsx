import { Fragment, useState } from "react";
import { Link } from "react-router-dom";

import { useConfirm } from "../../components/ConfirmDialog";
import SearchableSelect from "../../components/SearchableSelect";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { MoreMenu } from "../../components/ui/Menu";
import { formatCurrency, formatNumber, formatPercent } from "../../lib/format";
import { amountShare } from "../../lib/modelAllocation";
import { PORTFOLIO_CATEGORIES } from "../../lib/organization";
import { draftNumber, effectiveBand, type InstrumentDraft } from "../../lib/targetModels";
import { CASH_CATEGORY, GOVT_CATEGORY, PLACEHOLDER_IDS, type TargetMeasure } from "../../types/targetModels";
import { categoryColor, categoryLabel } from "./model";
import { itemLabel, itemOptions, leveragedOptions, type TargetCatalog } from "./target";
import type { TargetDraft } from "./useTargetDraft";
import AddCategoryField from "./AddCategoryField";

const pct = (value: number) => formatPercent(value, 1);
const band = (value: number) => formatNumber(value, value % 1 ? 1 : 0);

/**
 * Pesi e bande dell'obiettivo in una tabella raggruppata per categoria: peso,
 * banda assoluta in punti, banda relativa in % del peso, la banda che vale e il
 * peso sul portafoglio. Sotto ogni categoria le sue voci (strumenti, gruppi di
 * equivalenti, liquidità del conto, titoli di Stato) con peso e banda nella
 * categoria, la quota libera e una riga per aggiungere. In esposizione, in cima,
 * la quota a leva con il finanziamento.
 */
export default function TargetTable({ draft, catalog, amount }: {
  draft: TargetDraft;
  catalog: TargetCatalog;
  amount: number | null;
}) {
  const confirm = useConfirm();
  const [adding, setAdding] = useState<string | null>(null);
  const { categories, shown, measure, leveraged } = draft;
  const exposure = measure === "exposure";
  const total = categories.reduce((sum, category) => sum + draftNumber(category.weight), 0);
  const financing = Math.max(total - 100, 0);
  const taken = new Set([...categories.flatMap((category) => category.instruments.map((item) => item.card_id)), ...leveraged.map((item) => item.card_id)]);
  const unused = PORTFOLIO_CATEGORIES.filter((category) => !shown.includes(category.id));
  const columns = amount != null ? 8 : 7;
  const money = (value: number) => amount != null ? <td className="num figure muted">{formatCurrency(amountShare(amount, value))}</td> : null;
  const balanced = exposure ? total >= 100 - 1e-6 && total <= 300 + 1e-6 : Math.abs(total - 100) < 1e-6;

  async function removeCategory(id: string) {
    const items = categories.find((category) => category.category_id === id)?.instruments ?? [];
    if (items.length && !await confirm({
      title: `Togli ${categoryLabel(id)}`,
      message: `Escono dall'obiettivo anche le sue voci: ${items.map((item) => itemLabel(item.card_id, catalog).label).join(", ")}.`,
      confirmLabel: "Togli categoria",
      danger: true,
    })) return;
    draft.removeCategory(id);
  }

  function inputs(label: string, item: { weight: string; band: string; relBand?: string }, patch: (value: Partial<InstrumentDraft>) => void, weightLabel = `Peso di ${label}`) {
    return <>
      <td className="num inputs"><input inputMode="decimal" aria-label={weightLabel} value={item.weight}
        onChange={(event) => patch({ weight: event.target.value })} /><span className="unit">%</span></td>
      <td className="num inputs"><input inputMode="decimal" aria-label={`Banda di ${label}`} placeholder="—" value={item.band}
        onChange={(event) => patch({ band: event.target.value })} /></td>
      <td className="num inputs"><input inputMode="decimal" aria-label={`Banda relativa di ${label}`} placeholder="—" value={item.relBand ?? ""}
        onChange={(event) => patch({ relBand: event.target.value })} /></td>
    </>;
  }

  function itemName(cardId: string) {
    const { label, tag, sub } = itemLabel(cardId, catalog);
    const linked = catalog.cards.has(cardId) && !PLACEHOLDER_IDS.has(cardId);
    return <>
      {linked ? <Link className="row-name" to={`/instruments/${cardId}`}>{label}</Link> : <span className="row-name">{label}</span>}
      {tag || sub ? <div className="sub">{tag ? <span className="type-tag">{tag}</span> : null}{sub}</div> : null}
    </>;
  }

  function addRow(key: string, text: string, options: ReturnType<typeof itemOptions>, onPick: (id: string) => void) {
    return <tr className="tree-add">
      <td colSpan={columns} className="tree-indent">{adding === key
        ? <div className="add-row">
          <SearchableSelect label={text} value="" placeholder="Cerca nome, ticker o ISIN" options={options}
            onChange={(id) => { if (id) { onPick(id); setAdding(null); } }} />
          <button type="button" className="button button-quiet" onClick={() => setAdding(null)}>Chiudi</button>
        </div>
        : <button type="button" className="link-action" onClick={() => setAdding(key)}><Icon name="plus" size={12} />{text}</button>}
      </td>
    </tr>;
  }

  return <Card title="Pesi e bande" className="target-weights model-instruments" aside={<>
    <span className="small muted">Misura</span>
    <SegmentedControl small ariaLabel="Misura delle categorie" value={measure} onChange={(value) => draft.setMeasure(value as TargetMeasure)}
      options={[{ value: "capital", label: "Capitale" }, { value: "exposure", label: "Esposizione" }]} />
  </>}>
    <div className="target-form-row">
      <label className="field-stack compact-field">
        <span>Cifra target (€)</span>
        <input className="figure" inputMode="decimal" placeholder="facoltativa" value={draft.amount} onChange={(event) => draft.setAmount(event.target.value)} />
        <small className="field-note">Mostra il controvalore di ogni voce</small>
      </label>
      <div className="field-stack compact-field">
        <span>{exposure ? "Esposizione totale" : "Totale delle categorie"}</span>
        <span className={`target-total-figure figure${balanced ? "" : " warn-text"}`}>
          {exposure ? `${pct(total)} · leva ${formatNumber(total / 100, 2)}×` : `${pct(total)} su 100`}
        </span>
        <small className="field-note">{exposure
          ? total < 100 - 1e-6 ? "In esposizione le categorie sommano almeno al 100 %" : "Oltre il 100 % è la leva"
          : balanced ? "Le categorie misurano il capitale" : total < 100 ? `Mancano ${band(100 - total)} punti` : `${band(total - 100)} punti di troppo`}</small>
      </div>
      <div className="field-stack compact-field">
        <span>Bande</span>
        <span className="small muted target-band-note">assoluta in punti, relativa in % del peso: vale la più stretta</span>
      </div>
    </div>
    {exposure ? <div className="alloc-status alloc-status-warn target-exposure-note">
      <Icon name="help" size={16} />
      <span>In esposizione uno strumento a leva conta per ciò che espone in ogni categoria; il finanziamento oltre il 100 % lo copre la <b>quota a leva</b> qui sotto.</span>
    </div> : null}
    <div className="table-wrap"><table className="data-table alloc-table tree-table target-table">
      <thead><tr>
        <th>Voce</th><th className="num">Peso</th><th className="num">Banda ± punti</th><th className="num">Banda relativa ± %</th>
        <th className="num">Banda effettiva</th><th className="num">Sul portafoglio</th>
        {amount != null ? <th className="num">Su {formatCurrency(amount)}</th> : null}<th aria-label="Azioni" />
      </tr></thead>
      <tbody>
        {exposure ? <>
          <tr className="tree-category">
            <td><b>Quota a leva</b><div className="sub">finanziamento {pct(financing)} del portafoglio</div></td>
            <td className="num muted">—</td><td /><td /><td />
            <td className="num figure"><b>{pct(financing)}</b></td>{money(financing)}<td />
          </tr>
          {leveraged.map((item) => {
            const { label } = itemLabel(item.card_id, catalog);
            const share = draftNumber(item.weight);
            const effective = effectiveBand(share, item.band, item.relBand);
            return <tr key={item.card_id} className="tree-member">
              <td className="tree-indent">{itemName(item.card_id)}</td>
              {inputs(label, item, (patch) => draft.patchLeveraged(item.card_id, patch), `Peso di ${label} nella quota a leva`)}
              <td className="num small muted">{effective != null ? `± ${band(effective)} sulla quota` : "della quota a leva"}</td>
              <td className="num figure">{pct(financing * share / 100)}</td>{money(financing * share / 100)}
              <td className="row-menu-cell"><button type="button" className="icon-button" aria-label={`Togli ${label}`} onClick={() => draft.removeLeveraged(item.card_id)}><Icon name="close" size={14} /></button></td>
            </tr>;
          })}
          {addRow("leveraged", "Strumento a leva", leveragedOptions(catalog, taken), draft.addLeveraged)}
        </> : null}
        {categories.filter((category) => shown.includes(category.category_id)).map((category) => {
          const id = category.category_id;
          const label = categoryLabel(id);
          const weight = draftNumber(category.weight);
          const effective = effectiveBand(weight, category.band, category.relBand);
          const used = category.instruments.reduce((sum, item) => sum + draftNumber(item.weight), 0);
          const extra = id === CASH_CATEGORY ? " o liquidità del conto" : id === GOVT_CATEGORY ? " o titoli di Stato" : "";
          return <Fragment key={id}>
            <tr className="tree-category" data-category-id={id}>
              <td><span className="cat-label"><i className="legend-dot" style={{ background: categoryColor(id) }} /><b>{label}</b></span></td>
              {inputs(label, category, (patch) => draft.patchCategory(id, patch))}
              <td className="num figure">{effective == null ? <span className="muted">nessuna</span>
                : `${band(Math.max(0, weight - effective))} – ${band(Math.min(100, weight + effective))} %`}</td>
              <td className="num figure"><b>{pct(weight)}</b></td>{money(weight)}
              <td className="row-menu-cell"><MoreMenu label={`Azioni · ${label}`} items={[
                { label: "Togli la categoria", icon: "x", danger: true, onSelect: () => void removeCategory(id) },
              ]} /></td>
            </tr>
            {category.instruments.map((item) => {
              const { label: name } = itemLabel(item.card_id, catalog);
              const share = draftNumber(item.weight);
              const itemBand = effectiveBand(share, item.band, item.relBand);
              return <tr key={item.card_id} className="tree-member" data-card-id={item.card_id}>
                <td className="tree-indent">{itemName(item.card_id)}</td>
                {inputs(name, item, (patch) => draft.patchItem(id, item.card_id, patch))}
                <td className="num small muted">{itemBand != null ? `± ${band(itemBand)} sulla categoria` : "solo la categoria"}</td>
                <td className="num figure">{pct(weight * share / 100)}</td>{money(weight * share / 100)}
                <td className="row-menu-cell"><button type="button" className="icon-button" aria-label={`Togli ${name}`} onClick={() => draft.removeItem(id, item.card_id)}><Icon name="close" size={14} /></button></td>
              </tr>;
            })}
            {category.instruments.length && used < 100 - 1e-6 ? <tr className="target-free">
              <td colSpan={columns} className="tree-indent">Quota libera: {pct(100 - used)} di {label}, cioè {pct(weight * (100 - used) / 100)} del portafoglio, la scegli tu</td>
            </tr> : null}
            {used > 100 + 1e-6 ? <tr className="target-free warn">
              <td colSpan={columns} className="tree-indent">Le voci sommano al {pct(used)} di {label}: oltre il 100 % non si salva</td>
            </tr> : null}
            {addRow(id, `Strumento, gruppo di equivalenti${extra} in ${label}`, itemOptions(id, catalog, taken), (cardId) => draft.addItem(id, cardId))}
          </Fragment>;
        })}
        {!shown.length ? <tr><td colSpan={columns}><p className="empty-state">Nessuna categoria: aggiungine una qui sotto.</p></td></tr> : null}
      </tbody>
      {shown.length ? <tfoot><tr className="total-row">
        <td>Totale</td><td className="num figure">{pct(total)}</td><td colSpan={3} />
        <td className="num figure">{pct(total)}</td>{amount != null ? <td className="num figure muted">{formatCurrency(amountShare(amount, total))}</td> : null}<td />
      </tr></tfoot> : null}
    </table></div>
    <AddCategoryField unused={unused} onAdd={draft.addCategory} />
    <p className="note">I pesi delle voci sono dentro la categoria, e le loro bande pure. Un gruppo di equivalenti è una voce sola: chi possiede uno dei suoi strumenti la riempie.</p>
  </Card>;
}
