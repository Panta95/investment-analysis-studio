import { useId, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { useHistory, useHistoryDraft } from "../history/HistoryProvider";
import { errorMessage } from "../lib/format";
import Icon from "./ui/Icon";

export interface NameAndDescription {
  name: string;
  description: string | null;
}

export default function EditDetailsButton({ name, description, subject, disabled = false, icon = false, onSave }: {
  name: string;
  description?: string | null;
  subject: "conto" | "portafoglio";
  disabled?: boolean;
  /** Un'icona nella testata al posto del pulsante con la scritta. */
  icon?: boolean;
  onSave: (details: NameAndDescription) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState(name);
  const [descriptionValue, setDescriptionValue] = useState(description ?? "");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const id = useId();
  const history = useHistory();
  const blocked = disabled || saving || history.busy || history.stale;
  // La pagina rilegge i dati salvati; la bozza dei dettagli resta disponibile
  // anche quando la cronologia richiede di riallineare una modifica esterna.
  useHistoryDraft(`details-${subject}`, open && (value !== name || descriptionValue !== (description ?? "")), async () => {});

  useLayoutEffect(() => {
    if (!open) return;
    const dialog = dialogRef.current;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    dialog?.showModal();
    inputRef.current?.select();
    return () => {
      dialog?.close();
      document.body.style.overflow = previousOverflow;
      buttonRef.current?.focus({ preventScroll: true });
    };
  }, [open]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (blocked || savingRef.current) return;
    const next = value.trim();
    if (!next) {
      setError("Inserisci un nome.");
      inputRef.current?.focus();
      return;
    }
    const nextDescription = descriptionValue.trim() || null;
    if (next === name && nextDescription === (description ?? null)) { setOpen(false); return; }
    savingRef.current = true;
    setSaving(true);
    setError("");
    try {
      await onSave({ name: next, description: nextDescription });
      setOpen(false);
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  return <>
    <button ref={buttonRef} className={icon ? "icon-button" : "secondary-button compact-action"} type="button"
      aria-label={icon ? "Modifica nome e descrizione" : undefined} title={icon ? "Modifica nome e descrizione" : undefined}
      disabled={blocked} onClick={() => { setValue(name); setDescriptionValue(description ?? ""); setError(""); setOpen(true); }}>
      {icon ? <Icon name="edit" /> : "Modifica dettagli"}
    </button>
    {open && <dialog ref={dialogRef} className="confirm-dialog edit-details-dialog" aria-labelledby={`${id}-title`}
      onCancel={event => { event.preventDefault(); if (!savingRef.current) setOpen(false); }}>
      <strong id={`${id}-title`}>Modifica dettagli del {subject}</strong>
      <form onSubmit={submit}>
        <label className="field-stack compact-field">
          <span>Nome del {subject}</span>
          <input ref={inputRef} value={value} maxLength={160} disabled={saving}
            aria-invalid={error ? true : undefined} aria-describedby={error ? `${id}-error` : undefined}
            onChange={event => { setValue(event.target.value); setError(""); }} />
        </label>
        <label className="field-stack compact-field">
          <span id={`${id}-description-label`}>Descrizione (facoltativa)</span>
          <textarea value={descriptionValue} rows={4} maxLength={2000} disabled={saving}
            aria-labelledby={`${id}-description-label`}
            onChange={event => setDescriptionValue(event.target.value)} />
        </label>
        {error && <p id={`${id}-error`} className="field-error" role="alert">{error}</p>}
        <div className="confirm-actions">
          <button className="secondary-button" type="button" disabled={saving} onClick={() => setOpen(false)}>Annulla</button>
          <button className="cta-button inline-cta" type="submit" disabled={blocked}>
            {saving ? "Salvataggio…" : "Salva modifiche"}
          </button>
        </div>
      </form>
    </dialog>}
  </>;
}
