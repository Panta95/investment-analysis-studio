import { useState, type FormEvent } from "react";

import { createEquivalentGroup, updateEquivalentGroup } from "../../api/equivalents";
import { ApiError } from "../../api/http";
import SearchableSelect from "../../components/SearchableSelect";
import Icon from "../../components/ui/Icon";
import SidePanel from "../../components/ui/SidePanel";
import { errorMessage } from "../../lib/format";
import type { EquivalentGroup } from "../../types/equivalents";
import type { InstrumentCardSummary } from "../../types/instrument";
import { marketLabel } from "../instruments/model";

/**
 * Nuovo gruppo o modifica, nel pannello laterale: il nome e gli strumenti in
 * ordine di preferenza, con le frecce per spostarli. Uno strumento sta in un
 * gruppo solo: quelli già altrove non si offrono.
 */
export default function EquivalentPanel({ initial, groups, cards, onClose, onSaved, onReload }: {
  initial?: EquivalentGroup;
  groups: EquivalentGroup[];
  cards: InstrumentCardSummary[];
  onClose: () => void;
  onSaved: (group: EquivalentGroup) => void;
  onReload: () => Promise<EquivalentGroup[]>;
}) {
  const [name, setName] = useState(initial?.name ?? "");
  const [members, setMembers] = useState<string[]>(initial?.members.map((member) => member.card_id) ?? []);
  const [revision, setRevision] = useState(initial?.revision ?? 0);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);

  const cardById = new Map(cards.map((card) => [card.id, card]));
  const savedNames = new Map((initial?.members ?? []).map((member) => [member.card_id, member.name ?? member.card_id]));
  const label = (id: string) => cardById.get(id)?.name ?? savedNames.get(id) ?? id;
  const elsewhere = new Set(groups.filter((group) => group.id !== initial?.id).flatMap((group) => group.members.map((member) => member.card_id)));
  const available = cards
    .filter((card) => card.instrument_type !== "index" && card.status !== "archived" && !members.includes(card.id) && !elsewhere.has(card.id))
    .map((card) => ({ value: card.id, label: card.name || card.id, detail: [card.canonical_symbol, card.isin, marketLabel(card)].filter(Boolean).join(" · ") }));

  function move(index: number, direction: number) {
    const next = [...members];
    [next[index], next[index + direction]] = [next[index + direction], next[index]];
    setMembers(next);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (saving) return;
    if (!name.trim()) { setError("Inserisci il nome del gruppo."); return; }
    if (members.length < 2) { setError("Un gruppo unisce almeno due strumenti."); return; }
    setSaving(true);
    setError("");
    try {
      const values = { name: name.trim(), card_ids: members };
      onSaved(initial ? await updateEquivalentGroup(initial.id, values, revision) : await createEquivalentGroup(values));
    } catch (currentError) {
      setError(errorMessage(currentError));
      setConflict(currentError instanceof ApiError && currentError.status === 409
        && (currentError.detail as { code?: string } | undefined)?.code === "equivalent_revision");
      setSaving(false);
    }
  }

  async function reload() {
    try {
      const fresh = (await onReload()).find((group) => group.id === initial?.id);
      if (!fresh) { onClose(); return; }
      setName(fresh.name);
      setMembers(fresh.members.map((member) => member.card_id));
      setRevision(fresh.revision);
      setConflict(false);
      setError("");
    } catch (currentError) {
      setError(errorMessage(currentError));
    }
  }

  return <SidePanel title={initial ? `Modifica ${initial.name}` : "Nuovo gruppo di equivalenti"} onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit} aria-label={initial ? `Modifica ${initial.name}` : "Nuovo gruppo di strumenti equivalenti"}>
      <label className="field-stack compact-field">
        <span>Nome del gruppo</span>
        <input value={name} maxLength={120} placeholder="Es. MSCI World" onChange={(event) => setName(event.target.value)} />
      </label>
      <div className="field-stack compact-field">
        <span>Strumenti, in ordine di preferenza</span>
        {members.length ? <ol className="eq-order-list" aria-label="Strumenti del gruppo">
          {members.map((id, index) => {
            const card = cardById.get(id);
            return <li key={id}>
              <span className="eq-order">{index + 1}</span>
              <span>{card?.canonical_symbol ? <b>{card.canonical_symbol} </b> : null}{label(id)}
                {card ? <span className="muted small"> · {marketLabel(card)}</span> : null}</span>
              <span className="eq-order-actions">
                <button type="button" className="icon-button" aria-label={`Sposta su ${label(id)}`} disabled={index === 0} onClick={() => move(index, -1)}><Icon name="up" /></button>
                <button type="button" className="icon-button" aria-label={`Sposta giù ${label(id)}`} disabled={index === members.length - 1} onClick={() => move(index, 1)}><Icon name="down" /></button>
                <button type="button" className="icon-button" aria-label={`Togli ${label(id)}`} onClick={() => setMembers(members.filter((member) => member !== id))}><Icon name="close" /></button>
              </span>
            </li>;
          })}
        </ol> : <p className="small muted">Aggiungi almeno due strumenti.</p>}
      </div>
      <SearchableSelect label="Aggiungi strumento" value="" options={available} disabled={!cards.length}
        placeholder={cards.length ? "Cerca nome, ticker o ISIN" : "Caricamento strumenti…"} onChange={(id) => { if (id) setMembers([...members, id]); }} />
      <p className="small muted">Non compaiono gli strumenti già in un altro gruppo; uno strumento a leva non può farne parte.
        L'ordine conta solo all'ultimo: per comprare si propone l'ultimo acquistato, e il primo dell'elenco se non hai mai comprato nessuno di loro.</p>
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      <div className="panel-form-actions">
        <button className="button button-primary" type="submit" disabled={saving || conflict}>{saving ? "Salvataggio…" : "Salva gruppo"}</button>
        {conflict ? <button className="button" type="button" onClick={() => void reload()}>Scarta bozza e ricarica valori salvati</button> : null}
        <button className="button button-quiet" type="button" disabled={saving} onClick={onClose}>Annulla</button>
      </div>
    </form>
  </SidePanel>;
}
