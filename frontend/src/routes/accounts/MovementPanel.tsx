import { FormEvent, useState } from "react";

import { createMovement, updateMovement } from "../../api/accounts";
import SegmentedControl from "../../components/SegmentedControl";
import TextField from "../../components/TextField";
import SidePanel from "../../components/ui/SidePanel";
import { GuideHelp } from "../../guide/GuideHelp";
import { useHistory } from "../../history/HistoryProvider";
import { todayIsoDate } from "../../lib/dates";
import { errorMessage, formatCurrency } from "../../lib/format";
import type { AccountSummary, Movement, MovementCategory } from "../../types/wealth";
import { KIND_LABELS } from "./model";

export interface MovementDraft {
  /** Il movimento che si sta correggendo; null per uno nuovo. */
  editingId: string | null;
  direction: "out" | "in";
  amount: string;
  tax: string;
  date: string;
  category: string;
  description: string;
}

export const emptyMovementDraft = (): MovementDraft => ({
  editingId: null, direction: "out", amount: "", tax: "0", date: todayIsoDate(), category: "altre spese", description: ""
});

export function draftFromMovement(movement: Movement): MovementDraft {
  return {
    editingId: movement.id,
    direction: movement.amount < 0 ? "out" : "in",
    amount: String(Math.abs(movement.amount)),
    tax: String(movement.tax),
    date: movement.movement_date,
    category: movement.category ?? "",
    description: movement.description ?? ""
  };
}

export function isDraftDirty(draft: MovementDraft): boolean {
  const empty = emptyMovementDraft();
  return Boolean(draft.editingId || draft.amount || draft.description || draft.tax !== "0"
    || draft.direction !== empty.direction || draft.category !== empty.category);
}

/**
 * Nuovo movimento o correzione di uno a mano: verso, importo, data, categoria
 * (che sceglie da sola il verso), descrizione e, piegata, la ritenuta già
 * trattenuta. Sotto, il saldo dopo. "Registra e continua" lascia il pannello
 * aperto per il movimento successivo.
 */
export default function MovementPanel({ account, categories, draft, onDraft, onClose, onSaved }: {
  account: AccountSummary;
  categories: MovementCategory[];
  draft: MovementDraft;
  onDraft: (draft: MovementDraft) => void;
  onClose: () => void;
  onSaved: (message: string, keepOpen: boolean) => void | Promise<void>;
}) {
  const history = useHistory();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const patch = (changes: Partial<MovementDraft>) => onDraft({ ...draft, ...changes });
  const kindOf = (value: string) => categories.find((item) => item.value === value)?.kind ?? "neutral";
  const value = Number(draft.amount);
  const signed = Number.isFinite(value) && value > 0 ? (draft.direction === "out" ? -value : value) : 0;

  async function submit(event: FormEvent, keepOpen = false) {
    event.preventDefault();
    if (!Number.isFinite(value) || value <= 0) { setError("Inserisci un importo positivo: il segno lo decide Uscita/Entrata."); return; }
    setSaving(true);
    setError("");
    try {
      const payload = {
        movement_date: draft.date,
        amount: signed,
        category: draft.category || null,
        description: draft.description.trim() || null,
        tax: Number(draft.tax) || 0
      };
      if (draft.editingId) await updateMovement(account.id, draft.editingId, payload);
      else await createMovement(account.id, payload);
      await onSaved(draft.editingId ? "Movimento aggiornato." : "Movimento registrato.", keepOpen && !draft.editingId);
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setSaving(false);
    }
  }

  const blocked = saving || history.busy || history.stale;
  return <SidePanel title={draft.editingId ? "Modifica movimento" : "Nuovo movimento"} onClose={onClose} closeLabel="Chiudi il modulo (la bozza resta)" focusField>
    <form className="panel-form" onSubmit={(event) => void submit(event)}>
      <SegmentedControl ariaLabel="Verso" value={draft.direction} onChange={(next) => patch({ direction: next as "out" | "in" })}
        options={[{ value: "out", label: "Uscita" }, { value: "in", label: "Entrata" }]} />
      <div className="form-grid">
        <TextField label="Importo" value={draft.amount} type="number" step="0.01" onChange={(amount) => patch({ amount })} />
        <TextField label="Data" value={draft.date} type="date" onChange={(date) => patch({ date })} />
      </div>
      <label className="field-stack compact-field">
        <span>Categoria</span>
        {/* Raggruppate per verso: si vede a colpo d'occhio che "investimento" non è
            né entrata né uscita. Il giroconto non si sceglie qui: crea da solo i due
            movimenti dal suo pannello. */}
        <select value={draft.category} onChange={(event) => {
          const next = event.target.value;
          const kind = kindOf(next);
          // La categoria conosce già il proprio verso: allineare il selettore evita di
          // registrare uno stipendio come uscita per distrazione.
          patch({ category: next, ...(kind === "income" ? { direction: "in" as const } : kind === "expense" ? { direction: "out" as const } : {}) });
        }}>
          {(["income", "expense", "neutral"] as const).map((kind) => {
            const group = categories.filter((item) => item.kind === kind && item.value !== "giroconto");
            return group.length ? <optgroup key={kind} label={KIND_LABELS[kind]}>
              {group.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
            </optgroup> : null;
          })}
        </select>
        <small>La categoria sceglie da sola Entrata o Uscita</small>
      </label>
      <TextField label="Descrizione" value={draft.description} onChange={(description) => patch({ description })} placeholder="Facoltativa" />
      <details className="fold" open={Number(draft.tax) > 0 || undefined}>
        <summary><h3>Imposta già trattenuta</h3></summary>
        <div className="fold-body">
          <TextField label="Ritenuta" value={draft.tax} type="number" step="0.01" onChange={(tax) => patch({ tax })} />
          <p className="small muted">Per interessi o dividendi già netti: l'importo resta il netto che entra nel conto, la ritenuta dice quanto era il lordo. <GuideHelp topic="movimenti" /></p>
        </div>
      </details>
      <div className="recap">
        <div><span className="muted">Saldo oggi</span><span className="figure">{formatCurrency(account.balance, account.currency)}</span></div>
        {!draft.editingId ? <div><b>Saldo dopo</b><b className="figure">{formatCurrency(account.balance + signed, account.currency)}</b></div> : null}
      </div>
      {error ? <div className="error-banner">{error}</div> : null}
      <div className="panel-form-actions">
        <button className="button button-primary" type="submit" disabled={blocked}>{draft.editingId ? "Salva movimento" : "Registra movimento"}</button>
        {!draft.editingId ? <button className="button" type="button" disabled={blocked} onClick={(event) => void submit(event, true)}>Registra e continua</button> : null}
        {isDraftDirty(draft) ? <button className="button button-quiet" type="button" disabled={saving}
          onClick={() => { onDraft(emptyMovementDraft()); onClose(); }}>Annulla compilazione</button>
          : <button className="button button-quiet" type="button" onClick={onClose}>Chiudi</button>}
      </div>
    </form>
  </SidePanel>;
}
