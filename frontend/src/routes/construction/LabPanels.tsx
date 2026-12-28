import { useState } from "react";

import SearchableSelect from "../../components/SearchableSelect";
import SidePanel from "../../components/ui/SidePanel";
import { formatDate, formatPercent } from "../../lib/format";
import type { Allocation, CmaEdition, CmaMapping, CmaSummary } from "../../types/construction";
import type { InstrumentCardSummary } from "../../types/instrument";
import { mappableCards, positionCost, positionName } from "./model";
import NumberInput from "./NumberInput";

/** Nuovo progetto (nome ed edizione) o il solo nome di quello aperto. */
export function ProjectPanel({ catalog, initialName, rename, onConfirm, onClose }: {
  catalog: CmaSummary[];
  initialName: string;
  /** Solo il nome: l'edizione di un progetto non cambia. */
  rename?: boolean;
  onConfirm: (name: string, editionId: string) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(initialName);
  const [edition, setEdition] = useState(catalog[0]?.id ?? "");
  const ok = name.trim() && (rename || edition);
  return <SidePanel title={rename ? "Rinomina il progetto" : "Nuovo progetto"} focusField onClose={onClose} footer={<>
    <button type="button" className="button button-primary" disabled={!ok} onClick={() => onConfirm(name.trim(), edition)}>{rename ? "Rinomina" : "Crea progetto"}</button>
    <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
  </>}>
    <form className="panel-form" onSubmit={(event) => { event.preventDefault(); if (ok) onConfirm(name.trim(), edition); }}>
      <label className="field-stack">Nome del progetto<input value={name} maxLength={160} onChange={(event) => setName(event.target.value)} /></label>
      {rename ? null : <>
        <label className="field-stack">Edizione delle ipotesi
          <select value={edition} onChange={(event) => setEdition(event.target.value)}>
            {catalog.map((item) => <option key={item.id} value={item.id}>{item.name} · dati al {formatDate(item.as_of)}</option>)}
          </select>
          <small>Non si cambia dopo: un'edizione importata più tardi non tocca i progetti esistenti.</small></label>
        <p className="small muted">Il progetto parte con un'allocazione vuota e tre scenari: le ipotesi originali, azioni con due punti in meno e correlazioni più alte. Si salva con "Salva progetto".</p>
      </>}
    </form>
  </SidePanel>;
}

/** Nome dell'allocazione e costo annuo di ogni voce: valgono solo in questo progetto. */
export function AllocationPanel({ allocation, edition, cards, mappings, onConfirm, onClose }: {
  allocation: Allocation;
  edition: CmaEdition;
  cards: Map<string, InstrumentCardSummary>;
  mappings: CmaMapping[];
  onConfirm: (next: Allocation) => void;
  onClose: () => void;
}) {
  const [draft, setDraft] = useState(allocation);
  const instruments = allocation.kind === "instruments";
  return <SidePanel title="Nome e costi dell'allocazione" focusField onClose={onClose} footer={<>
    <button type="button" className="button button-primary" disabled={!draft.name.trim()} onClick={() => onConfirm({ ...draft, name: draft.name.trim() })}>Applica</button>
    <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
  </>}>
    <div className="panel-form">
      <label className="field-stack">Nome dell'allocazione<input value={draft.name} maxLength={160} onChange={(event) => setDraft({ ...draft, name: event.target.value })} /></label>
      {draft.positions.length ? <table className="data-table data-table-compact">
        <thead><tr><th>Voce</th><th className="num">Costo annuo</th></tr></thead>
        <tbody>{draft.positions.map((position, index) => {
          const name = positionName(position, edition, cards);
          const fallback = positionCost({ ...position, annual_cost_pct: null }, allocation.kind, mappings, cards);
          return <tr key={index}><td>{name}</td>
            <td className="num inputs"><NumberInput aria-label={`Costo annuo di ${name} (%)`} value={position.annual_cost_pct}
              placeholder={fallback.cost == null ? "non considerato" : formatPercent(fallback.cost)}
              onValue={(value) => setDraft({ ...draft, positions: draft.positions.map((item, at) => at === index ? { ...item, annual_cost_pct: value } : item) })} /><span className="unit">%</span></td></tr>;
        })}</tbody>
      </table> : <p className="small muted">L'allocazione non ha ancora voci.</p>}
      <p className="small muted">{instruments
        ? "Vuoto vale il costo dell'associazione, se no il TER della scheda. Un valore scritto qui vale solo per questa allocazione."
        : "Il costo di una classe di attivo è quello dello strumento con cui pensi di replicarla. Vuoto: non entra nel calcolo."}</p>
    </div>
  </SidePanel>;
}

/** Da un'allocazione per classi a una per strumenti: uno strumento per ogni classe con peso. */
export function VariantPanel({ allocation, edition, cards, onConfirm, onClose }: {
  allocation: Allocation;
  edition: CmaEdition;
  cards: InstrumentCardSummary[];
  onConfirm: (next: Allocation) => void;
  onClose: () => void;
}) {
  const [draft, setDraft] = useState(allocation);
  const byId = new Map(cards.map((card) => [card.id, card]));
  const active = draft.positions.map((position, index) => ({ position, index })).filter(({ position }) => position.weight_pct > 0);
  const ready = active.length > 0 && active.every(({ position }) => position.implementation_card_id);
  const options = mappableCards(cards).map((card) => ({ value: card.id, label: card.name ?? card.id, detail: [card.canonical_symbol, card.isin].filter(Boolean).join(" · ") }));
  return <SidePanel title="Crea una variante per strumenti" wide onClose={onClose} footer={<>
    <button type="button" className="button button-primary" disabled={!ready} onClick={() => onConfirm(draft)}>Crea variante</button>
    <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
  </>}>
    <div className="panel-form">
      <p className="small muted">Scegli lo strumento con cui replicare ogni classe di «{allocation.name}». La variante è una nuova allocazione con gli stessi pesi; lo stesso strumento scelto per due classi diventa una voce sola. Le associazioni e i costi effettivi si controllano dopo, nella sua card.</p>
      {active.map(({ position, index }) => {
        const name = positionName(position, edition, byId);
        return <SearchableSelect key={index} label={`Strumento per ${name} (${formatPercent(position.weight_pct, position.weight_pct % 1 ? 1 : 0)})`}
          value={position.implementation_card_id ?? ""} placeholder="Cerca nome, ticker o ISIN" options={options}
          onChange={(value) => setDraft({ ...draft, positions: draft.positions.map((item, at) => at === index ? { ...item, implementation_card_id: value || null } : item) })} />;
      })}
      {!active.length ? <p className="small muted">L'allocazione non ha voci con peso.</p> : null}
    </div>
  </SidePanel>;
}
