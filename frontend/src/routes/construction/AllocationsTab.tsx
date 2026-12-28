import { useState } from "react";

import SearchableSelect from "../../components/SearchableSelect";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import { MoreMenu } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import { formatDate, formatNumber, formatPercent } from "../../lib/format";
import type { Allocation, CmaEdition, CmaMapping, ConstructionConfig, ConstructionPosition } from "../../types/construction";
import type { InstrumentCardSummary } from "../../types/instrument";
import type { PortfolioSummary } from "../../types/portfolio";
import {
  allocationCost, allocationKindLabel, allocationTotal, investable, isComplete, latestMappingFor, mappableCards, MAX_ALLOCATIONS,
  positionName, REBALANCING_LABELS
} from "./model";
import NumberInput from "./NumberInput";

interface AllocationActions {
  onChange: (next: Allocation) => void;
  onNameAndCosts: () => void;
  onDuplicate: () => void;
  onVariant: () => void;
  onCreateModel: () => void;
  onRemove?: () => void;
  onMapping: (cardId: string) => void;
}

/** Le esposizioni di un'associazione in breve: "Azioni mondo" o "60 % Azioni mondo + 40 % Oro". */
function exposureText(mapping: CmaMapping, edition: CmaEdition) {
  const name = (id: string) => edition.assets.find((asset) => asset.id === id)?.name ?? id;
  return mapping.exposures.length === 1 ? name(mapping.exposures[0].asset_id)
    : mapping.exposures.map((exposure) => `${formatNumber(exposure.weight_pct, 0)} % ${name(exposure.asset_id)}`).join(" + ");
}

function AllocationCard({ allocation, edition, cards, cardList, mappings, canAdd, busy, actions }: {
  allocation: Allocation;
  edition: CmaEdition;
  cards: Map<string, InstrumentCardSummary>;
  cardList: InstrumentCardSummary[];
  mappings: CmaMapping[];
  canAdd: boolean;
  busy: boolean;
  actions: AllocationActions;
}) {
  const [adding, setAdding] = useState(false);
  const instruments = allocation.kind === "instruments";
  const total = allocationTotal(allocation);
  const { cost, origin } = allocationCost(allocation, mappings, cards);
  const used = new Set(allocation.positions.map((position) => position.asset_id ?? position.card_id));
  const options = instruments
    ? mappableCards(cardList).filter((card) => !used.has(card.id)).map((card) => ({ value: card.id, label: card.name ?? card.id, detail: [card.canonical_symbol, card.isin].filter(Boolean).join(" · ") }))
    : investable(edition).filter((asset) => !used.has(asset.id)).map((asset) => ({ value: asset.id, label: asset.name }));
  const unmapped = instruments && allocation.positions.some((position) => !position.mapping_id);

  function positions(next: ConstructionPosition[]) { actions.onChange({ ...allocation, positions: next }); }
  function add(id: string) {
    if (!id) return;
    positions([...allocation.positions, instruments
      ? { card_id: id, weight_pct: 0, mapping_id: latestMappingFor(mappings, id)?.id }
      : { asset_id: id, weight_pct: 0 }]);
    setAdding(false);
  }

  const snapshot = allocation.source_snapshot;
  return <section className="card lab-alloc" aria-label={`Allocazione ${allocation.name}`}>
    <div className="lab-alloc-head">
      <div><h3>{allocation.name}</h3>
        <span className="small muted">{allocationKindLabel(allocation)}{snapshot ? ` · fotografia del ${formatDate(snapshot.imported_at.slice(0, 10))}` : ""}</span></div>
      <MoreMenu label={`Azioni · ${allocation.name}`} items={[
        { label: "Nome e costi", icon: "edit", onSelect: actions.onNameAndCosts },
        { label: "Duplica", icon: "plus", disabled: !canAdd, hint: canAdd ? undefined : "al massimo quattro", onSelect: actions.onDuplicate },
        ...(instruments
          ? [{ label: "Crea modello", icon: "folder" as const, hint: "un portafoglio modello con questi pesi", disabled: !isComplete(allocation) || unmapped, onSelect: actions.onCreateModel }]
          : [{ label: "Crea variante per strumenti", icon: "swap" as const, disabled: !canAdd || total <= 0, onSelect: actions.onVariant }]),
        ...(actions.onRemove ? [{ label: "Rimuovi allocazione", icon: "x" as const, danger: true, separated: true, onSelect: actions.onRemove }] : []),
      ]} />
    </div>
    <fieldset disabled={busy} className="lab-plain-fieldset">
      <table className="data-table data-table-compact lab-alloc-table">
        <tbody>
          {allocation.positions.map((position, index) => {
            const name = positionName(position, edition, cards);
            const card = position.card_id ? cards.get(position.card_id) : undefined;
            const mapping = mappings.find((item) => item.id === position.mapping_id);
            return <tr key={`${position.asset_id ?? position.card_id}-${index}`}>
              <td>
                {instruments ? <>{card?.canonical_symbol ? <b>{card.canonical_symbol} </b> : null}<span className={card?.canonical_symbol ? "small muted" : undefined}>{name}</span>
                  <span className="sub"><button type="button" className="pill-button" aria-label={`Associazione di ${name}`} onClick={() => actions.onMapping(position.card_id!)}>
                    {mapping ? <Pill tone="measured">{exposureText(mapping, edition)}</Pill> : <Pill tone="estimate">Da associare</Pill>}
                  </button></span></> : name}
              </td>
              <td className="num inputs"><NumberInput aria-label={`Peso ${name} (%)`} value={position.weight_pct}
                onValue={(value) => positions(allocation.positions.map((item, at) => at === index ? { ...item, weight_pct: value ?? 0 } : item))} /><span className="unit">%</span></td>
              <td className="lab-remove"><button type="button" className="icon-button" aria-label={`Togli ${name}`} title="Togli"
                onClick={() => positions(allocation.positions.filter((_, at) => at !== index))}><Icon name="close" /></button></td>
            </tr>;
          })}
          {!allocation.positions.length ? <tr><td colSpan={3}><span className="small muted">Nessuna voce: aggiungine una qui sotto.</span></td></tr> : null}
        </tbody>
      </table>
      <div className="lab-alloc-sum"><span>Totale</span><span className={`figure${isComplete(allocation) ? "" : " warn-text"}`}>{formatNumber(total, total % 1 ? 1 : 0)} %</span></div>
      <div className="small muted">{origin === "non considerato" ? "Costo annuo non considerato" : <>Costo annuo <b className="figure lab-strong">{formatPercent(cost)}</b> · {origin}</>}</div>
      {adding
        ? <SearchableSelect label={instruments ? `Strumento da aggiungere a ${allocation.name}` : `Classe da aggiungere a ${allocation.name}`} value=""
          onChange={add} options={options} placeholder={instruments ? "Cerca nome, ticker o ISIN" : "Cerca una classe di attivo"} />
        : <button type="button" className="link-action add-line" disabled={!options.length} onClick={() => setAdding(true)}>
          <Icon name="plus" size={12} />{instruments ? "Strumento" : "Classe di attivo"}</button>}
    </fieldset>
  </section>;
}

/**
 * Allocazioni: le condizioni comuni in una card, poi le allocazioni in card
 * affiancate (fino a quattro) con pesi, totale e costo, e la card per una
 * nuova allocazione (per classi, per strumenti, da un modello).
 */
export default function AllocationsTab({ config, edition, cards, cardList, mappings, models, busy, onConfig, actionsFor, onAdd, onImportModel }: {
  config: ConstructionConfig;
  edition: CmaEdition;
  cards: Map<string, InstrumentCardSummary>;
  cardList: InstrumentCardSummary[];
  mappings: CmaMapping[];
  models: PortfolioSummary[];
  busy: boolean;
  onConfig: (next: ConstructionConfig) => void;
  actionsFor: (allocation: Allocation, index: number) => AllocationActions;
  onAdd: (kind: Allocation["kind"]) => void;
  onImportModel: (modelId: string) => void;
}) {
  const left = MAX_ALLOCATIONS - config.allocations.length;
  return <>
    <Card title="Condizioni comuni" aside={<span className="small muted">10.000 percorsi mensili per scenario, gli stessi per tutte le allocazioni</span>}>
      <fieldset disabled={busy} className="lab-plain-fieldset grid-3">
        <label className="field-stack">Capitale iniziale (€)
          <NumberInput grouping className="figure" value={config.capital} onValue={(value) => { if (value && value > 0) onConfig({ ...config, capital: value }); }} /></label>
        <label className="field-stack">Orizzonte
          <select value={config.years} onChange={(event) => onConfig({ ...config, years: Number(event.target.value) })}>
            {[10, 11, 12, 13, 14, 15].map((years) => <option key={years} value={years}>{years} anni</option>)}
          </select><small>Le ipotesi valgono per 10–15 anni</small></label>
        <label className="field-stack">Ribilanciamento
          <select value={config.rebalancing} onChange={(event) => onConfig({ ...config, rebalancing: event.target.value as ConstructionConfig["rebalancing"] })}>
            {Object.entries(REBALANCING_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
      </fieldset>
    </Card>
    <div className="lab-allocs">
      {config.allocations.map((allocation, index) => <AllocationCard key={allocation.id} allocation={allocation} edition={edition} cards={cards} cardList={cardList}
        mappings={mappings} canAdd={left > 0} busy={busy} actions={actionsFor(allocation, index)} />)}
      {left > 0 ? <section className="card lab-alloc lab-alloc-new" aria-label="Nuova allocazione">
        <h3>Nuova allocazione</h3>
        <span className="small muted">Fino a quattro per progetto: {left === 1 ? "ne resta una" : `ne restano ${left}`}.</span>
        <button type="button" className="button" disabled={busy} onClick={() => onAdd("assets")}>Per classi di attivo</button>
        <button type="button" className="button" disabled={busy} onClick={() => onAdd("instruments")}>Per strumenti</button>
        <label className="field-stack">Da un modello
          <select value="" disabled={busy || !models.length} onChange={(event) => { if (event.target.value) onImportModel(event.target.value); }}>
            <option value="">{models.length ? "Scegli un modello…" : "Nessun modello"}</option>
            {models.map((model) => <option key={model.id} value={model.id}>{model.name}</option>)}
          </select><small>Se ne importa una fotografia: cambiare il modello dopo non la tocca</small></label>
      </section> : null}
    </div>
    <p className="note">Le pillole verdi sono le associazioni fra strumento e classe di attivo: cliccale per vederle o cambiarle. Uno strumento a leva o un certificato strutturato non si associa.</p>
  </>;
}
