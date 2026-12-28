import { useId, type ReactNode } from "react";

/** Conserva ciò che si digita; la conversione avviene nel modello del modulo. */
export default function DecimalField({ label, name, value, onChange, error, children, hint }: {
  label: string; name: string; value: string; onChange: (value: string) => void;
  error?: string; children?: ReactNode; hint?: ReactNode;
}) {
  const id = useId();
  return (
    <div className="field-stack compact-field">
      <label htmlFor={id}>{label}</label>
      <div className="money-input">
        <input id={id} name={name} type="text" inputMode="decimal" autoComplete="off"
          value={value} onChange={event => onChange(event.target.value)}
          aria-invalid={!!error} aria-describedby={error || hint ? `${id}-help` : undefined} />
        {children}
      </div>
      {error || hint ? <small id={`${id}-help`} className={error ? "field-error" : undefined}>{error || hint}</small> : null}
    </div>
  );
}
